"""The free collector: rules, not AI. For each due series of a brief it

1. reads the sitemaps of the sites where the series was found before: the pollster's own
   site (any poll-like page) and news sites (articles whose address names the pollster),
2. opens the pages published since `search_from`,
3. reads approve / disapprove values that sit next to rating keywords and the leader's
   name or office, and
4. writes result.json in the same format as the agents, every value marked for review.

It costs nothing to run and respects robots.txt. It finds releases whose numbers are
written in the text of those sites; it does not search the open web, read charts, read
PDFs without the pdf extra, or read pages in non-Latin scripts. Pages that look relevant
but yield no values are listed as leads. The Claude Code skill in .claude/skills/eap-collect
picks up from its output to verify values and fill gaps.
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from . import config, extract, leaders
from .normalize import domain_of, registrable_domain, slug
from .schema import CountryResult
from .web import Fetcher

POLL_SLUG = re.compile(r"encuesta|sondeo|poll|survey|barometr|pesquisa|sondage|umfrage|sondaggio|aprob|approv|aprov"
                       r"|estudio|studie|pulso|monitor|tracking|opinion|ranking|evaluaci|popular|satisf|imagen", re.I)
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
            phrases.append(r"[-_]?(?:and[-_]|y[-_]|e[-_])?".join(map(re.escape, toks)))
    code = re.sub(r"\s*\d+$", "", series_code.split("_")[0]).strip()
    if re.fullmatch(r"[A-Za-z0-9]{4,}", code):  # "CADEM", "ATLASINTEL"; not "Black & White"
        phrases.append(re.escape(leaders.fold(code)))
    return [re.compile(rf"(?<![a-z0-9]){p}(?![a-z0-9])") for p in dict.fromkeys(phrases)]


def office_leaders(info: dict, office: str, since: dt.date, until: dt.date) -> list[str]:
    hos = leaders.in_window(info.get("head_of_state", []), since, until)
    hog = leaders.in_window(info.get("head_of_government", []), since, until)
    if office == "president":
        return hos
    if office in ("prime_minister", "government"):
        return hog
    return list(dict.fromkeys(hos + hog))


def _leader_in(text: str, people: list[str]) -> str:
    for p in people:
        if extract.mentions(text, leaders.name_tokens(p)):
            return p
    return people[0] if len(people) == 1 else ""


# --------------------------------------------------------------------------- sitemaps


def _date(text: str | None) -> dt.date | None:
    m = re.match(r"\s*(\d{4}-\d{2}-\d{2})", text or "")
    try:
        return dt.date.fromisoformat(m.group(1)) if m else None
    except ValueError:
        return None


def sitemap_entries(fetcher: Fetcher, root: str, since: dt.date, max_files: int = 6) -> list[tuple[str, dt.date | None]]:
    """(url, lastmod) of pages listed in a site's sitemaps, reading only sitemap files changed since `since`."""
    fetcher.allowed(root + "/")  # reads robots.txt, which may name the sitemaps
    rp = getattr(fetcher, "_robots", {}).get(root)
    maps = list(rp.site_maps() or []) if rp is not None and hasattr(rp, "site_maps") else []
    queue = maps or [root + "/sitemap_index.xml", root + "/sitemap.xml", root + "/wp-sitemap.xml"]
    entries: list[tuple[str, dt.date | None]] = []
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
        for loc, lastmod in re.findall(r"<url>\s*<loc>\s*([^<\s]+)\s*</loc>(?:\s*<lastmod>\s*([^<\s]+))?", page.raw):
            entries.append((loc.replace("&amp;", "&"), _date(lastmod)))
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


def _candidates_from_page(page, url, date, own, site, people, tokens_leader, tokens_others, families, out, leads):
    """At most one reading per page: a release page leads with the current numbers, and the numbers
    further down are earlier weeks, other groups or comparisons. The first reading that has disapproval
    wins, else the first reading; the title is read when the text gives nothing."""
    readings = []
    for para in page.text.split("\n") + [page.title]:
        if len(para) < 12:
            continue
        readings += [r for r in extract.read_values(para, families)
                     if extract.about_leader(para, r, tokens_leader, others=tokens_others)]
        if any(r.negative is not None for r in readings):
            break
    if not readings:
        if extract.mentions_rating(page.title + "\n" + page.text, families, tokens_leader):
            leads.append({"date": date.isoformat(), "title": page.title[:200], "url": url, "source": site})
        return
    r = next((x for x in readings if x.negative is not None), readings[0])
    out.append(Candidate(date, r.positive, r.negative, r.neutral, r.quote, url, site, own, r.keywords,
                         extract.sample_size(page.text), _leader_in(r.quote + " " + page.title, people)))


def collect_series(fetcher: Fetcher, series: dict, *, people: list[str], as_of: dt.date,
                   opts: CollectOptions, others: list[str] = ()) -> tuple[list[dict], dict, list[dict]]:
    since = dt.date.fromisoformat(series["search_from"])
    until = as_of
    families = extract.families_for(series.get("question_type"))
    names = pollster_names(series, opts.search_names)
    tokens = name_tokens(names)
    in_url = url_patterns(names, series["series"])
    tokens_leader = [t for p in people for t in leaders.name_tokens(p)]
    tokens_others = [t for p in others for t in leaders.name_tokens(p) if t not in tokens_leader]
    known = set(series.get("known_source_urls") or [])
    known_prefixes = {urlsplit(u).path.strip("/").split("/")[0] for u in known}
    leads: list[dict] = []
    checked: list[str] = []
    errors: list[str] = []  # the site refused or failed
    no_sitemap: list[str] = []
    cands: list[Candidate] = []
    pages_left = opts.max_pages_per_series or pages_for(series, as_of)

    for site, own in _site_plan(series, tokens, opts):
        root = f"https://{site}"
        if not fetcher.allowed(root + "/"):
            errors.append(f"{site}: robots.txt does not allow reading it")
            continue
        entries = sitemap_entries(fetcher, root, since, opts.max_sitemaps_per_site)
        checked.append(root + " (sitemap)")
        if not entries:
            no_sitemap.append(site)
            continue
        picked = []
        for url, lastmod in entries:
            if url in known or LISTING.search(urlsplit(url).path + ("?" + urlsplit(url).query if urlsplit(url).query else "")):
                continue  # a listing page: its date is not the release's
            path = leaders.fold(urlsplit(url).path)
            date = lastmod or _date_in_url(url)
            if date is not None and not (since <= date <= until):
                continue
            if own:
                ok = POLL_SLUG.search(path) or path.strip("/").split("/")[0] in known_prefixes
            else:  # a news site: the address must name the pollster
                ok = any(p.search(path) for p in in_url)
            if ok and (date is not None or POLL_SLUG.search(path)):
                picked.append((url, date))
        picked.sort(key=lambda x: x[1] or dt.date.min, reverse=True)
        for url, lastmod in picked[:pages_left]:
            page = fetcher.get(url)
            checked.append(url)
            pages_left -= 1
            if not page.ok:
                errors.append(f"{url}: {page.error}")
                continue
            date = _date(page.published) or lastmod or _date_in_url(url)
            if date is None or not (since <= date <= until):
                continue
            _candidates_from_page(page, url, date, own, domain_of(url) or site, people, tokens_leader,
                                  tokens_others, families, cands, leads)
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
        note += (" No sitemap to read on " + ", ".join(no_sitemap[:4]) +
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
        # leaders of the last 15 years: a figure about one of them is not about the current leader
        recent = since.replace(year=since.year - 15)
        everyone = [n for k in ("head_of_state", "head_of_government") for n in leaders.in_window(info.get(k, []), recent, as_of)]
        others = [n for n in dict.fromkeys(everyone) if n not in people]
        obs, cov, leads = collect_series(fetcher, s, people=people, as_of=as_of, opts=opts, others=others)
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
