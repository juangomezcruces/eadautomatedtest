"""The free collector: rules, not AI. For each due series of a brief it

1. reads the sitemaps (or, without one, the RSS feed) of the sites where the series was found
   before: the pollster's own site (any poll-like page) and news sites (articles whose address or
   headline names the pollster),
2. opens the pages published since `search_from`,
3. reads approve / disapprove values that sit next to rating keywords and the leader's
   name or office, in the page or in the PDF reports a pollster's page links to, in Latin
   scripts and in Korean, Japanese, Chinese, Cyrillic and Arabic, and
4. writes result.json in the same format as the agents, every value marked for review.

It costs nothing to run and respects robots.txt. It finds releases whose numbers are
written in the text of those sites; it does not search the open web or read charts and
scanned documents. Pages that look relevant but yield no values are listed as leads. The Claude Code skill in .claude/skills/eap-collect
picks up from its output to verify values and fill gaps.
"""

from __future__ import annotations

import csv
import datetime as dt
import email.utils
import html
import itertools
import json
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

from . import config, extract, leaders
from .normalize import domain_of, registrable_domain, slug
from .schema import CountryResult
from .web import Fetcher

POLL_SLUG = re.compile(r"encuesta|sondeo|poll|survey|barometr|pesquisa|sondage|umfrage|sondaggio|aprob|approv|aprov"
                       r"|estudio|studie|pulso|monitor|tracking|opinion|ranking|evaluaci|popular|satisf|imagen"
                       # romanized and native: Russian, Ukrainian, Japanese, Korean
                       r"|opros|reyting|reiting|rejting|doveri|odobren|sociolog|sotsiolog|opytuvan|yoron|seron|shijiritsu"
                       r"|naikaku|yeoron|gallupdb|dailyopinion|daily-opinion|опрос|рейтинг|доверие|одобрени|опитуван"
                       r"|довір|соціолог|世論|支持率|여론|지지율", re.I)
LISTING = re.compile(r"/(?:tag|tags|category|categoria|categories|author|autor|page|pagina|archivos?|tipo_de_estudio|topics?)/"
                     r"|/(?:estudios|encuestas|noticias|contenido|publicaciones|news|blog|search|buscar)/?$|[?&](?:s|page|p)=", re.I)
SKIP_SITEMAP = re.compile(r"image|tag|author|categor|attachment|product|media|video|user|page-sitemap|taxonom", re.I)
NOTE = ("Read automatically by `eap-agents collect` (rules, no AI) from {where}. Fieldwork dates were not read: "
        "the date is the page's publication date. Check the values against the source before use.")


@dataclass
class CollectOptions:
    max_pages_per_series: int = 0  # 0: enough for the releases expected since search_from, from 6 up to 40
    max_sitemaps_per_site: int = 6
    max_sites_per_series: int = 3
    max_value_jump: float = 30.0  # ignore readings this far from the last marginal: probably another number
    search_names: dict[tuple[str, str], list[str]] = field(default_factory=dict)


@dataclass
class Candidate:
    date: dt.date
    positive: float
    negative: float | None
    neutral: float | None
    quote: str
    source_url: str
    source_name: str
    own_source: bool
    keywords: dict
    sample: int | None = None
    leader: str = ""


# --------------------------------------------------------------------------- names


def load_search_names(path: str | Path | None) -> dict[tuple[str, str], list[str]]:
    """Optional CSV (country_key, series, search_names separated by '|') with other names a pollster goes by."""
    if not path or not Path(path).exists():
        return {}
    out: dict[tuple[str, str], list[str]] = {}
    with open(path, encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            names = [n.strip() for n in (row.get("search_names") or "").split("|") if n.strip()]
            if names and row.get("series"):
                out[((row.get("country_key") or "*").strip(), row["series"].strip())] = names
    return out


def pollster_names(series: dict, overrides: dict[tuple[str, str], list[str]] | None = None) -> list[str]:
    overrides = overrides or {}
    key = (series["country_key"], series["series"])
    if key in overrides or ("*", series["series"]) in overrides:
        return overrides.get(key) or overrides[("*", series["series"])]
    names: list[str] = []
    main = re.split(r"\(|/| - | – |,", series.get("pollster") or "")[0].strip()
    if main:
        names.append(main)
    base = re.sub(r"\d+$", "", re.split(r"[_\s]", series["series"])[0]).strip()
    if len(base) >= 3 and leaders.fold(base) not in leaders.fold(" ".join(names)):
        names.append(base)
    return names


_GENERIC = {"instituto", "encuesta", "encuestas", "consultora", "consultores", "research", "group", "grupo", "centro",
            "estudios", "opinion", "publica", "publico", "the", "and", "poll", "polls", "data", "analytics", "global",
            "approval", "aprobacion", "gestion", "imagen", "evaluacion", "conduciendo", "nacional", "politica"}


def name_tokens(names: list[str]) -> list[str]:
    """Distinctive words of a pollster's names ("cadem", "atlasintel", "cep"), for matching domains and URLs."""
    out = []
    for n in names:
        for t in re.findall(r"[a-z0-9]{3,}", leaders.fold(n)):
            if t not in _GENERIC and t not in out:
                out.append(t)
    return out


def url_patterns(names: list[str], series_code: str) -> list[re.Pattern]:
    """Patterns for a news article's address that names the pollster: the whole name ("morning-consult",
    "cadem-plaza-publica") or the series code's base ("cadem"), never a single common word ("plaza")."""
    phrases = []
    for n in names:
        toks = [t for t in re.findall(r"[a-z0-9]{2,}", leaders.fold(n)) if t not in _GENERIC]
        if toks:
            phrases.append(r"[-_\s]?(?:and[-_\s]|y[-_\s]|e[-_\s])?".join(map(re.escape, toks)))
    code = re.sub(r"\s*\d+$", "", series_code.split("_")[0]).strip()
    if re.fullmatch(r"[A-Za-z0-9]{4,}", code):  # "CADEM", "ATLASINTEL"; not "Black & White"
        phrases.append(re.escape(leaders.fold(code)))
    return [re.compile(rf"(?<![a-z0-9]){p}(?![a-z0-9])") for p in dict.fromkeys(phrases)]


def headline_patterns(names: list[str]) -> list[re.Pattern]:
    """A pollster's names as they appear in a headline, in any script ("Cadem", "読売", "한국갤럽", "ВЦИОМ")."""
    out = []
    for n in names:
        f = extract.fold_same_length(n.strip())
        if len(f) < 2 or f in _GENERIC:
            continue
        sc = extract.script_of(f)
        out.append(re.compile(re.escape(f) if sc in ("cjk", "arabic", "hebrew") else rf"\b{re.escape(f)}\b"))
    return out


def office_leaders(info: dict, office: str, since: dt.date, until: dt.date) -> list[str]:
    hos = leaders.in_window(info.get("head_of_state", []), since, until)
    hog = leaders.in_window(info.get("head_of_government", []), since, until)
    if office == "president":
        return hos
    if office in ("prime_minister", "government"):
        return hog
    return list(dict.fromkeys(hos + hog))


def _leader_in(text: str, people: list[str], aliases: dict[str, list[str]] | None = None) -> str:
    for p in people:
        if extract.mentions(text, [t for n in (aliases or {}).get(p, [p]) for t in leaders.name_tokens(n)]):
            return p
    return people[0] if len(people) == 1 else ""


# --------------------------------------------------------------------------- sitemaps


def _date(text: str | None) -> dt.date | None:
    m = re.match(r"\s*(\d{4}-\d{2}-\d{2})", text or "")
    try:
        return dt.date.fromisoformat(m.group(1)) if m else None
    except ValueError:
        return None


_URL_BLOCK = re.compile(r"<url>(.*?)</url>", re.S)
_TAG = {k: re.compile(rf"<{k}>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</{k}>", re.S)
        for k in ("loc", "lastmod", "news:publication_date", "news:title")}


def sitemap_entries(fetcher: Fetcher, root: str, since: dt.date,
                    max_files: int = 6) -> list[tuple[str, dt.date | None, str]]:
    """(url, date, headline) of pages listed in a site's sitemaps, reading only sitemap files changed since
    `since`. News sitemaps give each article's headline, which picks articles whose address is a number."""
    fetcher.allowed(root + "/")  # reads robots.txt, which may name the sitemaps
    rp = getattr(fetcher, "_robots", {}).get(root)
    maps = list(rp.site_maps() or []) if rp is not None and hasattr(rp, "site_maps") else []
    queue = maps or [root + "/sitemap_index.xml", root + "/sitemap.xml", root + "/wp-sitemap.xml"]
    entries: list[tuple[str, dt.date | None, str]] = []
    seen: set[str] = set()
    while queue and len(seen) < max_files:
        url = queue.pop(0)
        if url in seen:
            continue
        seen.add(url)
        page = fetcher.get(url)
        if not page.ok or not page.raw:
            continue
        children = re.findall(r"<sitemap>\s*<loc>\s*([^<\s]+)\s*</loc>(?:\s*<lastmod>\s*([^<\s]+))?", page.raw)
        fresh_children = [(loc, _date(lm)) for loc, lm in children if not SKIP_SITEMAP.search(loc)]
        fresh_children = [(loc, d) for loc, d in fresh_children if d is None or d >= since]
        fresh_children.sort(key=lambda x: x[1] or dt.date.min, reverse=True)  # newest files first
        queue = [loc.replace("&amp;", "&") for loc, _ in fresh_children] + queue
        for block in _URL_BLOCK.findall(page.raw):
            got = {k: (m.group(1).strip() if (m := rx.search(block)) else "") for k, rx in _TAG.items()}
            if got["loc"]:
                date = _date(got["lastmod"]) or _date(got["news:publication_date"])
                entries.append((html.unescape(got["loc"]), date, html.unescape(got["news:title"])))
    return entries


_ITEM = re.compile(r"<(item|entry)\b.*?</\1>", re.S)


def feed_entries(fetcher: Fetcher, root: str) -> list[tuple[str, dt.date | None, str]]:
    """(url, date, title) of the latest items of the RSS or Atom feeds a site's home page declares: for
    sites without a sitemap. A feed lists only the latest releases, so it helps runs made every month."""
    home = fetcher.get(root + "/")
    entries: list[tuple[str, dt.date | None, str]] = []
    site = registrable_domain(domain_of(root) or "")
    queue = [(urljoin(root + "/", f), True) for f in home.feeds[:2]] if home.ok else []
    while queue:
        feed_url, declared = queue.pop(0)
        feed = fetcher.get(feed_url)
        if declared and feed.ok and not _ITEM.search(feed.raw or ""):
            # a page that lists the site's feeds ("RSS-каналы"): read the general one and the politics one
            subs = [u for u in dict.fromkeys(urljoin(feed_url, l) for l in feed.links)
                    if re.search(r"rss|feed|atom", u, re.I) and u != feed_url
                    and registrable_domain(domain_of(u) or "") == site]
            subs.sort(key=lambda u: not re.search(r"[/=](?:all|politi\w*)(?:$|[/?&])", u, re.I))
            queue += [(u, False) for u in subs[:2]]
            continue
        for m in _ITEM.finditer(feed.raw or ""):
            block = m.group(0)
            link = re.search(r"<link>\s*(?:<!\[CDATA\[)?\s*([^<\s\]]+)", block) or \
                re.search(r"<link[^>]+href=[\"']([^\"']+)", block)
            if not link:
                continue
            title = re.search(r"<title[^>]*>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</title>", block, re.S)
            date = None
            if pub := re.search(r"<pubDate>\s*([^<]+)", block):
                try:
                    date = email.utils.parsedate_to_datetime(pub.group(1).strip()).date()
                except (TypeError, ValueError):
                    pass
            date = date or _date((re.search(r"<(?:published|updated|dc:date)>\s*([^<]+)", block) or [None, ""])[1])
            entries.append((html.unescape(link.group(1)), date, html.unescape(title.group(1)) if title else ""))
    return entries


def _date_in_url(url: str) -> dt.date | None:
    m = re.search(r"/(20\d{2})[/-](\d{1,2})[/-](\d{1,2})(?:/|-|$)", url)
    try:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None
    except ValueError:
        return None


# --------------------------------------------------------------------------- one series


FILE_HOST = re.compile(r"^(?:cdn\d*|static\d*|media[\w-]*|files?|assets|img|images|uploads|storage|docs)\.")


def _site_plan(series: dict, tokens: list[str], opts: CollectOptions) -> list[tuple[str, bool]]:
    """Sites to read for a series: (domain, is the pollster's own site). Own sites first."""
    sites: list[tuple[str, bool]] = []
    for d in series.get("known_source_domains") or []:
        reg = registrable_domain(d)
        if FILE_HOST.match(d):  # a file server has no sitemap; its site does
            d = "www." + reg if not reg.startswith("www.") else reg
        if d in config.INTERNAL_HOSTS or reg in config.SHARED_HOSTING or reg in {"scribd.com", "twitter.com", "x.com",
                                                                                  "facebook.com", "instagram.com",
                                                                                  "youtube.com", "wikipedia.org"}:
            continue
        own = any(t in leaders.fold(reg) for t in tokens)
        if (d, own) not in sites:
            sites.append((d, own))
    sites.sort(key=lambda s: not s[1])
    return sites[: opts.max_sites_per_series]


def _candidates_from_page(page, url, date, own, site, people, aliases, tokens_leader, tokens_others, families,
                          office, out, pollster=(), other_pollsters=()) -> bool:
    """At most one reading per page: a release page leads with the current numbers, and the numbers
    further down are earlier weeks, other groups or comparisons. The first reading that has disapproval
    wins, else the first reading; the title is read when the text gives nothing."""
    lines = _own_lines(page, url)
    if "pdf" in (page.content_type or "").lower():
        # A PDF breaks its sentences across lines: read whole sentences, then runs of three lines (tables).
        flowed = re.sub(r"(?<=[^\W\d_])-\n(?=[^\W\d_])", "", page.text).replace("\n", " ")
        chunks = [x for x in re.split(r"(?<=[.!?。])\s+", flowed) if x.strip()] + [page.title]
        windows = [" ; ".join(lines[i:i + 3]) for i in range(len(lines) - 1)]
    else:
        # Paragraphs first; then three consecutive short lines read together, for tables and pages that
        # put each figure on its own line ("Aprobación: 30%" / "Desaprobación: 64%"). Longer lines are
        # paragraphs of their own: a name in the paragraph before is not the subject of this one.
        chunks = lines + [page.title]
        windows = [" ; ".join(lines[i:i + 3]) for i in range(len(lines))
                   if all(len(x) < 80 for x in lines[i:i + 3]) and len(lines[i:i + 3]) > 1]
    # A page that names three or more of the country's other pollsters is a round-up (a poll average, a
    # weekly summary): there, only figures in a passage that names this pollster are its own.
    page_folded = extract.fold_same_length(page.text)
    roundup = pollster and sum(1 for g in other_pollsters if any(p.search(page_folded) for p in g)) >= 3
    other_pollsters = [p for g in other_pollsters for p in g]
    readings, rejected = [], set()
    for para, window in [(c, False) for c in chunks] + [(w, True) for w in windows]:
        if len(para) < 12:
            continue
        folded = extract.fold_same_length(para)
        ours = any(p.search(folded) for p in pollster)
        if not ours and (roundup or any(p.search(folded) for p in other_pollsters)):
            continue  # another pollster's figures, quoted ("за даними КМІС", "según Criteria")
        for r in extract.read_values(para, families):
            # a figure turned down in its sentence or paragraph stays turned down in a run of lines
            if window and r.positive in rejected:
                continue
            if extract.about_leader(para, r, tokens_leader, others=tokens_others, office=office):
                readings.append(r)
            elif r.negative is not None:
                rejected.add(r.positive)
        if any(r.negative is not None for r in readings):
            break
    if not readings:
        return False
    r = next((x for x in readings if x.negative is not None), readings[0])
    out.append(Candidate(date, r.positive, r.negative, r.neutral, r.quote, url, site, own, r.keywords,
                         extract.sample_size(page.text), _leader_in(r.quote + " " + page.title, people, aliases)))
    return True


MAX_FOLLOWED = 4  # links followed from the pages of one site
MAX_PDFS = 4  # PDF reports opened for one series


def _rating_links(page, base_url: str, families: set[str]) -> list[str]:
    """Links on the same site whose text names a rating and a percentage or a poll."""
    site = registrable_domain(domain_of(base_url) or "")
    out = []
    for href, text in page.link_texts:
        url = urljoin(base_url, href).split("#")[0]
        if not url.startswith("http") or registrable_domain(domain_of(url) or "") != site or url == base_url \
                or LISTING.search(urlsplit(url).path + ("?" + urlsplit(url).query if urlsplit(url).query else "")):
            continue  # another site, this page, or a search or listing page
        folded = extract.fold_same_length(text)
        if extract.names_rating(text, families) and (extract.has_percentage(text) or POLL_SLUG.search(folded)) \
                and url not in out:
            out.append(url)
    return out


def _own_lines(page, url: str) -> list[str]:
    """The page's lines without those that are only a link to another page (related articles, most-read
    lists): their figures belong to the page they link to."""
    here = url.split("#")[0].rstrip("/")
    linked = {" ".join(t.split()) for href, t in page.link_texts
              if len(t) >= 12 and urljoin(url, href).split("#")[0].rstrip("/") != here}
    return [l for l in page.text.split("\n") if " ".join(l.split()) not in linked]


BOILERPLATE_PDF = re.compile(r"t[ée]rminos|condiciones|privacidad|privacy|cookies|aviso[-_ ]legal|terms|policy|politica"
                             r"|catalog|brochure|folleto|presentaci[oó]n[-_ ]corporativa", re.I)


def _pdf_links(page, base_url: str, since: dt.date | None = None, limit: int = 2) -> list[str]:
    """PDF reports a pollster's page links to on its own site (or its file server): not the site's legal
    pages, and not files uploaded before the search window (`/uploads/2024/01/`)."""
    site = registrable_domain(domain_of(base_url) or "")
    out = []
    for href in page.pdf_links:
        url = urljoin(base_url, href)
        if not url.startswith("http") or registrable_domain(domain_of(url) or "") != site or url in out:
            continue
        if BOILERPLATE_PDF.search(unquote(url).rsplit("/", 1)[-1]):
            continue
        m = re.search(r"/(20\d{2})/(\d{2})/", url)
        if since and m and (int(m.group(1)), int(m.group(2))) < (since.year, since.month):
            continue
        out.append(url)
    return out[:limit]


def collect_series(fetcher: Fetcher, series: dict, *, people: list[str], as_of: dt.date,
                   opts: CollectOptions, others: list[str] = (), aliases: dict[str, list[str]] | None = None,
                   other_pollsters: list[str | list[str]] = ()) -> tuple[list[dict], dict, list[dict]]:
    """`people` and `others` are English names; `aliases` gives each person's names in other scripts;
    `other_pollsters` are the country's other pollsters, each a name or a list of its names: a page may
    quote their figures."""
    since = dt.date.fromisoformat(series["search_from"])
    until = as_of
    office = series.get("office")
    families = extract.families_for(series.get("question_type"), series.get("question_wording"))
    names = pollster_names(series, opts.search_names)
    tokens = name_tokens(names)
    in_url = url_patterns(names, series["series"])
    in_headline = headline_patterns(names)
    own_names = {extract.fold_same_length(n) for n in names}
    # one group of name patterns per other pollster (a plain string is a pollster with one name)
    groups: dict[frozenset, list] = {}
    for g in other_pollsters:
        g = [g] if isinstance(g, str) else list(g)
        key = frozenset(extract.fold_same_length(n) for n in g)
        if not key & own_names and headline_patterns(g):
            groups[key] = headline_patterns(g)
    others_named = list(groups.values())
    aliases = aliases or {}
    tokens_leader = list(dict.fromkeys(t for p in people for n in aliases.get(p, [p]) for t in leaders.name_tokens(n)))
    tokens_others = [t for p in others for n in aliases.get(p, [p]) for t in leaders.name_tokens(n) if t not in tokens_leader]
    known = set(series.get("known_source_urls") or [])
    known_prefixes = {urlsplit(u).path.strip("/").split("/")[0] for u in known}
    leads: list[dict] = []
    checked: list[str] = []
    errors: list[str] = []  # the site refused or failed
    no_sitemap: list[str] = []
    cands: list[Candidate] = []
    pages_left = opts.max_pages_per_series or pages_for(series, as_of)
    pdfs_read = 0

    for site, own in _site_plan(series, tokens, opts):
        root = f"https://{site}"
        if not fetcher.allowed(root + "/"):
            errors.append(f"{site}: robots.txt does not allow reading it")
            continue
        entries = sitemap_entries(fetcher, root, since, opts.max_sitemaps_per_site)
        checked.append(root + " (sitemap)")
        if not entries:
            entries = feed_entries(fetcher, root)
            if entries:
                checked.append(root + " (feed)")
        if not entries:
            no_sitemap.append(site)
            continue
        picked = []
        for url, lastmod, headline in entries:
            if url in known or LISTING.search(urlsplit(url).path + ("?" + urlsplit(url).query if urlsplit(url).query else "")):
                continue  # a listing page: its date is not the release's
            path = leaders.fold(unquote(urlsplit(url).path))
            date = lastmod or _date_in_url(url)
            if date is not None and not (since <= date <= until):
                continue
            years = [int(y) for y in re.findall(r"(?<!\d)((?:19|20)\d{2})(?!\d)", path)]
            if years and max(years) < since.year:
                continue  # "...-sentyabr-2012": an old page, whatever its `lastmod` says
            headline_f = extract.fold_same_length(headline)
            if own:  # a poll-like address or headline, or a page in a section used before
                strong = bool(POLL_SLUG.search(headline_f))  # a news sitemap's headline says it is a poll
                ok = strong or POLL_SLUG.search(path) or path.strip("/").split("/")[0] in known_prefixes
            else:  # a news site: the address or the headline must name the pollster
                strong = ok = any(p.search(path) for p in in_url) or any(p.search(headline_f) for p in in_url + in_headline)
            if ok and (date is not None or POLL_SLUG.search(path)):
                picked.append((url, date, strong))
        # newest first, alternating pages whose headline says they are a poll and the rest, so that a
        # paper's politics news does not crowd out its poll articles
        picked.sort(key=lambda x: x[1] or dt.date.min, reverse=True)
        strong_first = [p for p in picked if p[2]], [p for p in picked if not p[2]]
        picked = [p for pair in itertools.zip_longest(*strong_first) for p in pair if p]
        queue, seen, followed = [(u, d) for u, d, _ in picked], set(), 0
        while queue and pages_left > 0:
            url, lastmod = queue.pop(0)
            if url in seen:
                continue
            seen.add(url)
            page = fetcher.get(url)
            checked.append(url)
            pages_left -= 1
            if own and page.ok and followed < MAX_FOLLOWED:
                # a news sitemap lists only the last days: a poll page's links to other poll articles
                # ("高市内閣の支持率ほぼ横ばい５８％") reach the releases it no longer lists
                new = [l for l in _rating_links(page, url, families) if l not in seen][:MAX_FOLLOWED - followed]
                queue[:0] = [(l, None) for l in new]  # read next
                followed += len(new)
            if not page.ok:
                errors.append(f"{url}: {page.error}")
                continue
            date = _date(page.published) or lastmod or _date_in_url(url)
            if date is None or not (since <= date <= until):
                continue
            args = (people, aliases, tokens_leader, tokens_others, families, office, cands, in_url + in_headline,
                    others_named)
            found = _candidates_from_page(page, url, date, own, domain_of(url) or site, *args)
            # the numbers may be in the PDF report a release page links to, when the release's own title
            # or address (not the site's menus) names the rating, the leader or the office
            about = page.title + "\n" + unquote(urlsplit(url).path).replace("-", " ")
            if not found and own and (extract.names_rating(about, families) or extract.mentions(about, tokens_leader)
                                      or extract.mentions_office(about)):
                for pdf_url in _pdf_links(page, url, since):
                    if pages_left <= 0 or pdfs_read >= MAX_PDFS:
                        break
                    pdfs_read += 1
                    pdf = fetcher.get(pdf_url)
                    checked.append(pdf_url)
                    pages_left -= 1
                    if not pdf.ok:
                        errors.append(f"{pdf_url}: {pdf.error}")
                        continue
                    found = _candidates_from_page(replace(pdf, title=page.title), pdf_url, date, own,
                                                  domain_of(pdf_url) or site, *args)
                    if found:
                        break
            if not found and extract.mentions_rating(page.title + "\n" + "\n".join(_own_lines(page, url)), families,
                                                     tokens_leader):
                leads.append({"date": date.isoformat(), "title": page.title[:200], "url": url, "source": site})
        if pages_left <= 0:
            break

    recent = [m for m in series.get("recent_marginals") or [] if m.get("positive") is not None]
    last = recent[-1] if recent else None
    last_date = dt.date.fromisoformat(series["last_marginal_date"]) if series.get("last_marginal_date") else None
    needs_negative = bool(series.get("coding", {}).get("reports_negative"))
    kept = []
    for c in cands:
        if last and abs(c.positive - last["positive"]) > opts.max_value_jump:
            continue
        if needs_negative and c.negative is None:
            leads.append({"date": c.date.isoformat(), "title": c.quote[:200], "url": c.source_url, "source": c.source_name})
            continue  # the series reports disapproval: a lone number is probably something else
        if last and last_date and (c.date - last_date).days <= 30 and abs(c.positive - last["positive"]) <= 0.6 and (
                c.negative is None or last.get("negative") is None or abs(c.negative - last["negative"]) <= 0.6):
            continue  # the release the project already has
        kept.append(c)
    observations = [_observation(series, g) for g in _cluster(kept)]

    leads = list({l["url"]: l for l in leads}.values())
    if observations:
        status, note = "updated", f"{len(observations)} release(s) read automatically; verify before use."
    elif errors and not no_sitemap and len(errors) >= len(checked):
        status, note = "blocked", "Nothing could be read: " + "; ".join(errors[:4])
    else:
        status = "not_found"
        note = "No new values could be read automatically from the sites this series was found on."
        if leads:
            note += f" {len(leads)} page(s) to check by hand are listed in leads.csv."
    if no_sitemap:
        note += (" No sitemap or feed to read on " + ", ".join(no_sitemap[:4]) +
                 ": the rules cannot list those sites' new pages, so check them by hand or with the skill.")
    latest = max((dt.date.fromisoformat(o["publication_date"]) for o in observations), default=None)
    coverage = {"country_key": series["country_key"], "series": series["series"], "status": status,
                "latest_release_seen": latest.isoformat() if latest else None, "checked_urls": checked[:25],
                "notes": (note + (" Problems: " + "; ".join(errors[:3]) if errors and status != "blocked" else ""))[:1500]}
    return observations, coverage, leads


def pages_for(series: dict, as_of: dt.date) -> int:
    """Pages to open for a series: about two per release expected since search_from (a weekly series
    nine months behind needs ~80; capped at 40), at least 6."""
    window = (as_of - dt.date.fromisoformat(series["search_from"])).days
    interval = series.get("typical_interval_days") or 30
    return int(min(40, max(6, 2 * window / max(interval, 7))))


def _cluster(cands: list[Candidate]) -> list[list[Candidate]]:
    """One group per release: the same numbers within a week, or the same sentence within a month."""
    groups: list[list[Candidate]] = []
    for c in sorted(cands, key=lambda c: c.date):
        for g in groups:
            h = g[0]
            same_numbers = abs(c.positive - h.positive) <= 0.5 and (
                c.negative is None or h.negative is None or abs(c.negative - h.negative) <= 0.5)
            days = abs((c.date - h.date).days)
            if same_numbers and (days <= 7 or (days <= 31 and any(c.quote == x.quote for x in g))):
                g.append(c)
                break
        else:
            groups.append([c])
    return groups


def _observation(series: dict, group: list[Candidate]) -> dict:
    best = sorted(group, key=lambda c: (not c.own_source, c.negative is None, c.date))[0]
    negative = best.negative if best.negative is not None else next((c.negative for c in group if c.negative is not None), None)
    neutral = best.neutral if best.neutral is not None else next((c.neutral for c in group if c.neutral is not None), None)
    sources = sorted({c.source_name for c in group if c.source_name})
    confidence = "medium" if negative is not None and (len(sources) >= 2 or best.own_source) else "low"
    kw = best.keywords
    coding = "; ".join(f"'{v}' -> {k}" for k, v in kw.items())
    published = [f"{v} {getattr(best, k):g}%" for k, v in kw.items() if getattr(best, k) is not None]
    quotes = list(dict.fromkeys(c.quote for c in [best] + group))[:3]
    return {
        "country_key": series["country_key"], "series": series["series"], "pollster": series["pollster"],
        "leader": best.leader or next((c.leader for c in group if c.leader), ""),
        "question_wording": series.get("question_wording") or "",
        "fieldwork_start": None, "fieldwork_end": None, "fieldwork_month": None,
        "publication_date": min(c.date for c in group).isoformat(),
        "sample_size": best.sample or next((c.sample for c in group if c.sample), None),
        "positive": best.positive, "neutral": neutral, "negative": negative, "other": None,
        "categories_as_published": ", ".join(published),
        "coding_note": f"Automatic: {coding}. Check against the series' coding (sums of categories, middle category).",
        "source_url": best.source_url,
        "evidence_quote": " | ".join(quotes),
        "from_image": False,
        "confidence": confidence,
        "notes": NOTE.format(where=", ".join(sources) or "the web") + (f" Found on {len(sources)} sites." if len(sources) > 1 else ""),
        "_own": any(c.own_source for c in group),  # internal, removed before writing
    }


# --------------------------------------------------------------------------- one country


def _drop_cross_series(observations: list[dict], coverage: list[dict]) -> list[dict]:
    """A news article about one pollster often quotes another's numbers. When two series of a country get
    the same numbers within three weeks, keep them for the series whose own site published them."""
    drop = set()
    for i, a in enumerate(observations):
        for j, b in enumerate(observations):
            if i == j or a["series"] == b["series"] or a["_own"] == b["_own"]:
                continue
            days = abs((dt.date.fromisoformat(a["publication_date"]) - dt.date.fromisoformat(b["publication_date"])).days)
            if days <= 21 and a["positive"] == b["positive"] and a["negative"] == b["negative"]:
                drop.add(i if not a["_own"] else j)
    kept = []
    for i, o in enumerate(observations):
        if i in drop:
            cov = next(c for c in coverage if (c["country_key"], c["series"]) == (o["country_key"], o["series"]))
            cov["notes"] = (cov["notes"] + f" Dropped {o['positive']:g}/{o['negative']:g} from {o['source_url']}: "
                            "another series' pollster published these numbers.")[:1500]
            continue
        kept.append({k: v for k, v in o.items() if k != "_own"})
    for cov in coverage:  # a series left with nothing is no longer "updated"
        key = (cov["country_key"], cov["series"])
        if cov["status"] == "updated" and not any((o["country_key"], o["series"]) == key for o in kept):
            cov["status"], cov["latest_release_seen"] = "not_found", None
        elif cov["status"] == "updated":
            cov["latest_release_seen"] = max(o["publication_date"] for o in kept if (o["country_key"], o["series"]) == key)
    return kept



def collect_country(brief: dict, fetcher: Fetcher, leader_info: dict | None, opts: CollectOptions,
                    log=print) -> tuple[dict, list[dict]]:
    as_of = dt.date.fromisoformat(brief["as_of"])
    info = leader_info or {}
    observations, coverage, all_leads = [], [], []
    for s in brief["series"]:
        since = dt.date.fromisoformat(s["search_from"])
        people = office_leaders(info, s.get("office", "executive"), since, as_of)
        aliases = leaders.all_names(info)
        # leaders of the last 15 years: a figure about one of them is not about the current leader
        recent = since.replace(year=since.year - 15)
        everyone = [n for k in ("head_of_state", "head_of_government") for n in leaders.in_window(info.get(k, []), recent, as_of)]
        others = [n for n in dict.fromkeys(everyone) if n not in people]
        other_pollsters = [pollster_names(t, opts.search_names) for t in brief["series"] if t["series"] != s["series"]]
        obs, cov, leads = collect_series(fetcher, s, people=people, as_of=as_of, opts=opts, others=others,
                                         aliases=aliases, other_pollsters=other_pollsters)
        observations += obs
        coverage.append(cov)
        all_leads += [dict(l, country_key=s["country_key"], series=s["series"]) for l in leads]
        log(f"  {s['country_key']} / {s['series']}: {cov['status']}, {len(obs)} value(s), {len(leads)} lead(s)")
    before = len(observations)
    observations = _drop_cross_series(observations, coverage)
    if len(observations) < before:
        log(f"  dropped {before - len(observations)} value(s) that another series' pollster published")
    n_upd = sum(c["status"] == "updated" for c in coverage)
    result = {
        "country": brief["country"], "as_of": brief["as_of"], "observations": observations, "coverage": coverage,
        "new_series_candidates": [],
        "summary": (f"Automatic collection (rules, no AI): values read for {n_upd} of {len(coverage)} series, "
                    f"{len(observations)} release(s) in all, every one marked for review. "
                    f"{len(all_leads)} page(s) to check by hand are listed in leads.csv and result.md."),
    }
    CountryResult.model_validate(result)  # same format as the agents' result files
    return result, all_leads


def write_country(result: dict, leads: list[dict], brief: dict, out_dir: Path, requests_made: int) -> Path:
    dest = Path(out_dir) / slug(brief["country"])
    dest.mkdir(parents=True, exist_ok=True)
    text = json.dumps(result, ensure_ascii=False, indent=2)
    (dest / "result.json").write_text(text, encoding="utf-8")
    (dest / "result.rules.json").write_text(text, encoding="utf-8")
    lines = [f"# {brief['country']}: automatic collection, {brief['as_of']}", "", result["summary"], ""]
    for cov in result["coverage"]:
        key = (cov["country_key"], cov["series"])
        lines.append(f"## {cov['country_key']} / {cov['series']}: {cov['status']}")
        for o in [o for o in result["observations"] if (o["country_key"], o["series"]) == key]:
            neutral = f", neutral {o['neutral']:g}" if o["neutral"] is not None else ""
            negative = f"{o['negative']:g}" if o["negative"] is not None else "-"
            lines.append(f"- {o['publication_date']}: positive {o['positive']:g}, negative {negative}{neutral} "
                         f"({o['confidence']}) <{o['source_url']}>\n  > {o['evidence_quote'][:300]}")
        series_leads = [l for l in leads if (l["country_key"], l["series"]) == key]
        if series_leads:
            lines.append("- Pages to check by hand:")
            lines += [f"  - {l['date']} {l['title'][:120]} <{l['url']}>" for l in series_leads[:8]]
        if cov["status"] != "updated":
            lines.append(f"- {cov['notes']}")
        lines.append("")
    (dest / "result.md").write_text("\n".join(lines), encoding="utf-8")
    with open(dest / "leads.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["country_key", "series", "date", "title", "source", "url"])
        w.writeheader()
        w.writerows(leads)
    (dest / "session.json").write_text(json.dumps({
        "collector": "rules", "country": brief["country"], "status": "completed",
        "finished_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "requests": requests_made, "list_cost": "0 USD",
    }, indent=2), encoding="utf-8")
    return dest
