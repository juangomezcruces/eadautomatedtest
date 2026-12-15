"""Decide which series are due for an update and write one brief per country."""

from __future__ import annotations

import datetime as dt
import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from . import config
from .catalog import SeriesRecord
from .normalize import domain_of, registrable_domain, slug

BRIEF_VERSION = 1

OFFICE_LABELS = {
    "president": "President (head of state)",
    "prime_minister": "Prime Minister (head of government)",
    "government": "The national government / cabinet",
    "executive": "The chief executive (the president in presidential systems, the prime minister in parliamentary ones)",
}


@dataclass
class PlanOptions:
    as_of: dt.date
    active_days: int = config.DEFAULT_ACTIVE_DAYS
    min_days_since_last: int = config.DEFAULT_MIN_DAYS_SINCE_LAST
    interval_share: float = config.DEFAULT_INTERVAL_SHARE
    max_window_days: int | None = None  # cap how far back a backlog is searched
    countries: tuple[str, ...] = ()  # base country names; empty = all
    include_microdata: bool = False
    include_licensed: bool = False


@dataclass
class SeriesDecision:
    record: SeriesRecord
    in_scope: bool
    due: bool
    reason: str
    search_from: dt.date | None


def decide(record: SeriesRecord, opts: PlanOptions) -> SeriesDecision:
    mode = record.collection_mode
    if mode == "excluded":
        return SeriesDecision(record, False, False, f"excluded: {record.mode_reason}", None)
    if mode == "licensed" and not opts.include_licensed:
        return SeriesDecision(record, False, False, f"manual: {record.mode_reason}", None)
    if mode == "microdata" and not opts.include_microdata:
        return SeriesDecision(record, False, False, f"manual: {record.mode_reason}", None)
    if record.last_date is None:
        return SeriesDecision(record, False, False, "no parseable dates", None)
    if not record.is_active(opts.as_of, opts.active_days):
        return SeriesDecision(record, False, False, f"dormant: last marginal {record.last_date.isoformat()}", None)
    days = (opts.as_of - record.last_date).days
    wait = opts.min_days_since_last
    if record.median_interval_days:
        wait = max(wait, int(round(opts.interval_share * record.median_interval_days)))
    search_from = record.last_date + dt.timedelta(days=1)
    if opts.max_window_days is not None:
        search_from = max(search_from, opts.as_of - dt.timedelta(days=opts.max_window_days))
    if days < wait:
        return SeriesDecision(record, True, False, f"not due: {days} days since last, next expected after {wait}", search_from)
    return SeriesDecision(record, True, True, f"due: {days} days since last marginal", search_from)


def _series_brief(d: SeriesDecision) -> dict:
    r = d.record
    return {
        "country_key": r.country_key,
        "series": r.series,
        "pollster": r.pollster,
        "office": r.office,
        "question_type": r.question_type or None,
        "question_wording": r.question_wording or None,
        "method": r.method or None,
        "search_from": d.search_from.isoformat() if d.search_from else None,
        "last_marginal_date": r.last_date.isoformat() if r.last_date else None,
        "typical_interval_days": r.median_interval_days,
        "coding": {
            "reports_negative": r.share_with_negative >= 0.5,
            "reports_neutral": r.share_with_neutral >= 0.5,
            "share_with_negative": r.share_with_negative,
            "share_with_neutral": r.share_with_neutral,
        },
        "recent_marginals": [m.to_brief() for m in r.recent],
        "known_source_urls": r.source_urls,
        "known_source_domains": r.source_domains,
    }


def build_briefs(records: list[SeriesRecord], opts: PlanOptions) -> tuple[list[dict], list[SeriesDecision]]:
    decisions = [decide(r, opts) for r in records]
    wanted = {c.casefold() for c in opts.countries}
    by_country: dict[str, list[SeriesDecision]] = defaultdict(list)
    for d in decisions:
        by_country[d.record.country].append(d)

    briefs: list[dict] = []
    for country in sorted(by_country):
        if wanted and country.casefold() not in wanted:
            continue
        ds = by_country[country]
        due = [d for d in ds if d.due]
        if not due:
            continue
        offices = {d.record.country_key: d.record.office for d in ds if d.in_scope}
        briefs.append(
            {
                "brief_version": BRIEF_VERSION,
                "country": country,
                "as_of": opts.as_of.isoformat(),
                "offices": {k: OFFICE_LABELS[v] for k, v in sorted(offices.items())},
                "series": [_series_brief(d) for d in sorted(due, key=lambda d: (d.record.country_key, d.record.series))],
                "known_series_not_requested": [
                    {
                        "country_key": d.record.country_key,
                        "series": d.record.series,
                        "pollster": d.record.pollster,
                        "last_marginal_date": d.record.last_date.isoformat() if d.record.last_date else None,
                        "why_not_requested": d.reason,
                    }
                    for d in sorted(ds, key=lambda d: (d.record.country_key, d.record.series))
                    if not d.due and d.record.collection_mode != "excluded"
                ],
            }
        )
    return briefs, decisions


def write_plan(briefs: list[dict], decisions: list[SeriesDecision], out_dir: Path) -> list[Path]:
    out_dir = Path(out_dir)
    (out_dir / "briefs").mkdir(parents=True, exist_ok=True)
    paths = []
    for b in briefs:
        p = out_dir / "briefs" / f"{slug(b['country'])}.json"
        p.write_text(json.dumps(b, ensure_ascii=False, indent=2), encoding="utf-8")
        paths.append(p)
    import csv

    with open(out_dir / "plan.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["country", "country_key", "series", "pollster", "mode", "in_scope", "due", "reason", "last_marginal_date", "search_from"])
        for d in sorted(decisions, key=lambda d: (d.record.country, d.record.country_key, d.record.series)):
            r = d.record
            w.writerow([r.country, r.country_key, r.series, r.pollster, r.collection_mode, d.in_scope, d.due, d.reason,
                        r.last_date.isoformat() if r.last_date else "", d.search_from.isoformat() if d.search_from else ""])
    return paths


def collect_hosts(
    records: list[SeriesRecord],
    as_of: dt.date,
    *,
    years: int = 2,
    top: int | None = None,
    extra: tuple[str, ...] = (),
) -> list[str]:
    """Hosts where marginals of in-scope series were found in the last `years` years.

    Used as the environment's `allowed_hosts` under limited networking: the web
    tools and the sandbox can then reach the places EAP data has come from.
    Domains are collapsed to their registrable domain and ranked by how many
    series used them; `top` keeps only the most used ones. Each domain is
    listed twice, bare and as `*.domain`, because `*.x` does not match `x`.
    """
    cutoff = as_of - dt.timedelta(days=365 * years)
    uses: Counter[str] = Counter()
    for r in records:
        if r.collection_mode != "agent":
            continue
        seen: set[str] = set()
        for m in r.recent:
            if m.date >= cutoff and (d := domain_of(m.source)):
                seen.add(d)
        if r.last_date and r.last_date >= cutoff:
            seen.update(r.source_domains)
        uses.update({_allow_unit(d) for d in seen if d not in config.INTERNAL_HOSTS and d not in config.SHARED_ENDPOINTS})
    ranked = [d for d, _ in sorted(uses.items(), key=lambda kv: (-kv[1], kv[0])) if d not in config.INTERNAL_HOSTS]
    if top is not None:
        ranked = ranked[:top]
    keep = set(ranked) | {_allow_unit(e) for e in extra}
    hosts: set[str] = set()
    for d in keep:
        hosts.add(d)
        if registrable_domain(d) not in config.SHARED_HOSTING:
            hosts.add(f"*.{d}")
    return sorted(hosts, key=lambda h: (h.lstrip("*."), h))


def _allow_unit(host: str) -> str:
    """The registrable domain, except on shared hosting where only the exact host is allowed."""
    reg = registrable_domain(host)
    return host if reg in config.SHARED_HOSTING else reg
