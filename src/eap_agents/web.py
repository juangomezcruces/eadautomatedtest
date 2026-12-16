"""A polite HTTP fetcher for the free collector: robots.txt, per-host delay, size limits, disk cache.

Everything it returns is untrusted web content; callers only extract numbers and
short quotes from it.
"""

from __future__ import annotations

import hashlib
import html
import io
import json
import logging
import re
import threading
import time
import urllib.robotparser
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

import requests

USER_AGENT = "eap-agents/0.1 (academic survey-data collection; respects robots.txt)"
MAX_BYTES = 8 * 1024 * 1024


@dataclass
class Page:
    url: str
    status: int
    content_type: str = ""
    text: str = ""  # readable text (HTML stripped, PDF extracted)
    raw: str = ""  # decoded body for XML/RSS; empty for PDFs
    published: str | None = None  # ISO date from page metadata, when present
    error: str | None = None
    title: str = ""
    links: list[str] = field(default_factory=list)
    pdf_links: list[str] = field(default_factory=list)  # links to a PDF, by address or by link text
    link_texts: list[list[str]] = field(default_factory=list)  # [href, text] of links that have text
    feeds: list[str] = field(default_factory=list)  # RSS/Atom feeds the page declares

    @property
    def ok(self) -> bool:
        return self.error is None and 200 <= self.status < 300


class _TextExtractor(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "head", "nav", "footer", "form"}
    BLOCK = {"p", "div", "br", "li", "tr", "td", "th", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "table"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.open_skips: dict[str, int] = {}
        self.meta: dict[str, str] = {}
        self.links: list[str] = []
        self.pdf_links: list[str] = []
        self.link_texts: list[list[str]] = []
        self.feeds: list[str] = []
        self._a_href: str | None = None
        self._a_text: list[str] = []
        self.title = ""
        self._in_title = False
        self.ld_json: list[str] = []
        self._in_ld = False

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "meta":
            key = (a.get("property") or a.get("name") or a.get("itemprop") or "").lower()
            if key and a.get("content"):
                self.meta.setdefault(key, a["content"])
        elif tag == "a" and a.get("href"):
            self.links.append(a["href"])
            self._a_href, self._a_text = a["href"], []
        elif tag == "time" and a.get("datetime"):
            self.meta.setdefault("time", a["datetime"])
        elif tag == "title":
            self._in_title = True
        elif tag == "link" and "alternate" in a.get("rel", "").lower() and re.search(r"(rss|atom)\+xml", a.get("type", "")) \
                and a.get("href"):
            self.feeds.append(a["href"])
        elif tag == "script" and "ld+json" in a.get("type", ""):
            self._in_ld = True
        if tag == "body":
            self.open_skips.clear()  # whatever was left open in the head (a stray <head>, a bad script tag) ends here
        elif tag in self.SKIP:
            self.open_skips[tag] = self.open_skips.get(tag, 0) + 1
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_startendtag(self, tag, attrs):  # <br/>, <meta ... />: never opens a skipped section
        if tag in self.SKIP:
            return
        self.handle_starttag(tag, attrs)

    @property
    def skip(self) -> bool:
        return any(self.open_skips.values())

    def _close_link(self):
        href, text = self._a_href, " ".join(" ".join(self._a_text).split())
        if text and not self.skip:
            self.link_texts.append([href, text[:300]])
        if href and (re.search(r"\.pdf(?:$|[?#])", href, re.I) or re.search(r"\.pdf\b|\bpdf\b", text, re.I)):
            self.pdf_links.append(href)
        self._a_href, self._a_text = None, []

    def handle_endtag(self, tag):
        if tag == "a" and self._a_href:
            self._close_link()
        if self.open_skips.get(tag):
            self.open_skips[tag] -= 1
        if tag == "title":
            self._in_title = False
        if tag == "script":
            self._in_ld = False
        if tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self._a_href is not None:
            self._a_text.append(data)
        if self._in_title:
            self.title += data
        if self._in_ld:
            self.ld_json.append(data)
        if not self.skip:
            self.parts.append(data)


_META_CHARSET = re.compile(rb"""<meta[^>]+charset=["']?([\w-]+)""", re.I)


def decode_body(data: bytes, content_type: str = "") -> str:
    """The charset the server names, else the page's meta tag, else UTF-8, else Windows-1252. (requests
    assumes ISO-8859-1 when the header names none, which garbles UTF-8 pages: "caÃ­da".)"""
    m = re.search(r"charset=([\w-]+)", content_type or "")
    named = m.group(1) if m else None
    if not named:
        mm = _META_CHARSET.search(data[:4096])
        named = mm.group(1).decode("ascii", "ignore") if mm else None
    for enc in [named, "utf-8"]:
        if enc:
            try:
                return data.decode(enc)
            except (LookupError, UnicodeDecodeError):
                pass
    return data.decode("cp1252", errors="replace")


_DATE_META = ("article:published_time", "datepublished", "og:published_time", "date", "dc.date",
              "article:modified_time", "og:updated_time", "time")
_ISO = re.compile(r"(\d{4}-\d{2}-\d{2})")


def html_to_page(url: str, status: int, body: str, content_type: str = "text/html") -> Page:
    parser = _TextExtractor()
    try:
        parser.feed(body)
    except Exception:  # malformed HTML: keep what was parsed
        pass
    text = re.sub(r"[ \t\r\f\v]+", " ", "".join(parser.parts))
    text = re.sub(r"\n\s*\n+", "\n", text).strip()
    published = None
    for key in _DATE_META:
        m = _ISO.search(parser.meta.get(key, ""))
        if m:
            published = m.group(1)
            break
    if published is None:
        m = re.search(r'"datePublished"\s*:\s*"(\d{4}-\d{2}-\d{2})', "".join(parser.ld_json))
        published = m.group(1) if m else None
    return Page(url, status, content_type, text=text, published=published, title=html.unescape(parser.title.strip()),
                links=parser.links, pdf_links=parser.pdf_links, link_texts=parser.link_texts, feeds=parser.feeds)


def pdf_to_text(data: bytes, max_pages: int = 25) -> str | None:
    """The text of a PDF's first pages (pypdf: free and pure Python). None for a PDF without a text layer
    (a scan) or one pypdf cannot open."""
    try:
        from pypdf import PdfReader
    except ImportError:  # installed with the package; only missing in a broken install
        return None
    logging.getLogger("pypdf").setLevel(logging.ERROR)  # malformed PDFs are common and noisy
    try:
        reader = PdfReader(io.BytesIO(data))
        text = "\n".join((p.extract_text() or "") for p in reader.pages[:max_pages])
    except Exception:
        return None
    return text if text.strip() else None


class Fetcher:
    def __init__(self, *, delay: float = 2.0, timeout: float = 30.0, cache_dir: str | Path | None = None,
                 cache_hours: float = 20.0, respect_robots: bool = True, session: requests.Session | None = None):
        self.delay = delay
        self.timeout = timeout
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.cache_seconds = cache_hours * 3600
        self.respect_robots = respect_robots
        self.http = session or requests.Session()
        self.http.headers["User-Agent"] = USER_AGENT
        self._last: dict[str, float] = {}
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self._lock = threading.Lock()
        self.requests_made = 0

    # -- politeness

    def _wait(self, host: str) -> None:
        with self._lock:
            now = time.monotonic()
            ready = self._last.get(host, 0) + self.delay
            self._last[host] = max(now, ready)
        if ready > now:
            time.sleep(ready - now)

    def allowed(self, url: str) -> bool:
        if not self.respect_robots:
            return True
        parts = urlsplit(url)
        base = f"{parts.scheme}://{parts.netloc}"
        if base not in self._robots:
            rp = urllib.robotparser.RobotFileParser()
            try:
                self._wait(parts.netloc)
                r = self.http.get(base + "/robots.txt", timeout=self.timeout)
                self.requests_made += 1
                if r.status_code >= 400:
                    rp = None  # no robots.txt: everything allowed
                else:
                    rp.parse(r.text.splitlines())
            except requests.RequestException:
                rp = None
            self._robots[base] = rp
        rp = self._robots[base]
        return True if rp is None else rp.can_fetch(USER_AGENT, url)

    # -- cache

    def _cache_path(self, url: str) -> Path | None:
        if not self.cache_dir:
            return None
        return self.cache_dir / (hashlib.sha1(url.encode("utf-8")).hexdigest() + ".json")

    def _from_cache(self, url: str) -> Page | None:
        p = self._cache_path(url)
        if p and p.exists() and time.time() - p.stat().st_mtime < self.cache_seconds:
            try:
                return Page(**json.loads(p.read_text(encoding="utf-8")))
            except (ValueError, TypeError):
                return None
        return None

    def _to_cache(self, page: Page) -> None:
        p = self._cache_path(page.url)
        if p and page.ok:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(page.__dict__, ensure_ascii=False), encoding="utf-8")

    # -- fetch

    def get(self, url: str) -> Page:
        cached = self._from_cache(url)
        if cached:
            return cached
        if not url.startswith(("http://", "https://")):
            return Page(url, 0, error="not an http(s) URL")
        if not self.allowed(url):
            return Page(url, 0, error="disallowed by robots.txt")
        host = urlsplit(url).netloc
        for attempt in range(3):
            self._wait(host)
            try:
                r = self.http.get(url, timeout=self.timeout, stream=True)
                self.requests_made += 1
                data = r.raw.read(MAX_BYTES + 1, decode_content=True)
            except requests.RequestException as exc:
                if attempt == 2:
                    return Page(url, 0, error=f"{type(exc).__name__}")
                time.sleep(3 * (attempt + 1))
                continue
            if r.status_code in (429, 503) and attempt < 2:
                time.sleep(min(60, float(r.headers.get("Retry-After", "10") or 10)))
                continue
            break
        ctype = r.headers.get("Content-Type", "").lower()
        if r.status_code >= 400:
            return Page(url, r.status_code, ctype, error=f"HTTP {r.status_code}")
        if len(data) > MAX_BYTES:
            return Page(url, r.status_code, ctype, error="too large")
        if "pdf" in ctype or url.lower().endswith(".pdf"):
            text = pdf_to_text(data)
            page = Page(url, r.status_code, ctype, text=text or "",
                        error=None if text is not None else "no text in the PDF (a scan, or unreadable)")
        else:
            body = decode_body(data, ctype)
            if "xml" in ctype or body.lstrip().startswith("<?xml") or "<rss" in body[:500]:
                page = Page(url, r.status_code, ctype, raw=body)
            else:
                page = html_to_page(url, r.status_code, body, ctype)
        self._to_cache(page)
        return page
