"""Build the source catalog: one record per (Country key, Series) in the Master sheet.

Each record says who publishes the series, how the question is worded, when the
last marginal was recorded, how often the series usually updates, where past
marginals were found, and whether the agents should collect it.
"""

from __future__ import annotations

import datetime as dt
import statistics
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field

from . import config
from .normalize import clean_key, domain_of, parse_count, parse_date, parse_percent, split_key
from .sources import MasterRow, RegistryRow


@dataclass
class Marginal:
    """One parsed row of the Master sheet."""

    row: int
    date: dt.date
    date_precision: str
    n: int | None
    positive: float | None
    neutral: float | None
    negative: float | None
    source: str

    def to_brief(self) -> dict:
        # Links to the team's own Drive files are not useful to the agent and
        # should not leave the project, so they are replaced by a placeholder.
        dom = domain_of(self.source)
        source = self.source if dom and dom not in config.INTERNAL_HOSTS else ("(internal file)" if dom else self.source)
        return {
            "date": self.date.isoformat(),
            "date_precision": self.date_precision,
            "sample_size": self.n,
            "positive": self.positive,
            "neutral": self.neutral,
            "negative": self.negative,
            "source": source,
        }


@dataclass
class SeriesRecord:
    country_key: str
    country: str
    office: str
    series: str
    pollster: str
    question_type: str
    question_wording: str
    method: str
    in_registry: bool
    n_obs: int
    first_date: dt.date | None
    last_date: dt.date | None
    median_interval_days: float | None
    share_with_negative: float
    share_with_neutral: float
    recent: list[Marginal] = field(default_factory=list)
    source_urls: list[str] = field(default_factory=list)
    source_domains: list[str] = field(default_factory=list)
    unparsed_rows: int = 0
    collection_mode: str = "agent"  # agent | licensed | microdata | excluded
    mode_reason: str = ""

    @property
    def key(self) -> tuple[str, str]:
        return (self.country_key, self.series)

    def is_active(self, as_of: dt.date, active_days: int) -> bool:
        return self.last_date is not None and (as_of - self.last_date).days <= active_days

    def to_row(self) -> dict:
        d = asdict(self)
        d.pop("recent")
        d["first_date"] = self.first_date.isoformat() if self.first_date else ""
        d["last_date"] = self.last_date.isoformat() if self.last_date else ""
        d["source_urls"] = " | ".join(self.source_urls)
        d["source_domains"] = " | ".join(self.source_domains)
        return d


def _registry_index(registry: list[RegistryRow]) -> dict[tuple[str, str], RegistryRow]:
    index: dict[tuple[str, str], RegistryRow] = {}
    for r in registry:
        k = (clean_key(r.country).casefold(), r.series.strip().casefold())
        if k in index:
            # Duplicate entries: keep the first, append extra wordings to it.
            first = index[k]
            if r.question_wording.strip() and r.question_wording.strip() not in first.question_wording:
                index[k] = RegistryRow(
                    first.country,
                    first.series,
                    first.description,
                    first.question_type,
                    f"{first.question_wording} || {r.question_wording.strip()}".strip(" |"),
                    first.method,
                )
            continue
        index[k] = r
    return index


def _classify(country_key: str, series: str, pollster: str) -> tuple[str, str]:
    if country_key in config.NON_EXECUTIVE_KEYS:
        return "excluded", config.NON_EXECUTIVE_KEYS[country_key]
    text = f"{series} {pollster}"
    if config.LICENSED.search(series) or config.LICENSED.search(pollster):
        return "licensed", "licensed data (Gallup World Poll); collect from Gallup Analytics"
    if config.MICRODATA.search(series) or config.MICRODATA.search(pollster) or config.MICRODATA.search(text):
        return "microdata", "cross-national survey wave; compute marginals from the released microdata"
    return "agent", ""


def build_catalog(master: list[MasterRow], registry: list[RegistryRow], *, recent_n: int = 4) -> list[SeriesRecord]:
    reg = _registry_index(registry)
    grouped: dict[tuple[str, str], list[MasterRow]] = defaultdict(list)
    for r in master:
        key = clean_key(r.country)
        series = r.series.strip()
        if not key or not series:
            continue
        grouped[(key, series)].append(r)

    records: list[SeriesRecord] = []
    for (key, series), rows in grouped.items():
        country, office = split_key(key)
        entry = reg.get((key.casefold(), series.casefold()))
        pollster = (entry.description.strip() if entry else "") or series
        marginals: list[Marginal] = []
        unparsed = 0
        for r in rows:
            pdate = parse_date(r.date)
            if pdate is None:
                unparsed += 1
                continue
            marginals.append(
                Marginal(
                    row=r.row,
                    date=pdate.date,
                    date_precision=pdate.precision,
                    n=parse_count(r.n),
                    positive=parse_percent(r.positive),
                    neutral=parse_percent(r.neutral),
                    negative=parse_percent(r.negative),
                    source=r.source.strip(),
                )
            )
        marginals.sort(key=lambda m: (m.date, m.row))
        dates = sorted({m.date for m in marginals})
        gaps = [(b - a).days for a, b in zip(dates, dates[1:]) if (b - a).days > 0]
        recent_gaps = gaps[-12:]
        # Coding shares over the last 12 marginals: how the series is coded now, not decades ago.
        with_pos = [m for m in marginals if m.positive is not None][-12:]
        share_neg = sum(m.negative is not None for m in with_pos) / len(with_pos) if with_pos else 0.0
        share_neu = sum(m.neutral is not None for m in with_pos) / len(with_pos) if with_pos else 0.0

        # Most recent distinct sources first.
        urls: list[str] = []
        for m in reversed(marginals):
            src = m.source
            if src and src not in urls and domain_of(src) and domain_of(src) not in config.INTERNAL_HOSTS:
                urls.append(src)
            if len(urls) >= 5:
                break
        domains = Counter(
            d for m in marginals[-60:] if (d := domain_of(m.source)) and d not in config.INTERNAL_HOSTS
        )
        mode, reason = _classify(key, series, pollster)
        records.append(
            SeriesRecord(
                country_key=key,
                country=country,
                office=office,
                series=series,
                pollster=pollster,
                question_type=(entry.question_type.strip() if entry else ""),
                question_wording=(entry.question_wording.strip() if entry else ""),
                method=(entry.method.strip() if entry else ""),
                in_registry=entry is not None,
                n_obs=len(marginals),
                first_date=dates[0] if dates else None,
                last_date=dates[-1] if dates else None,
                median_interval_days=float(statistics.median(recent_gaps)) if recent_gaps else None,
                share_with_negative=round(share_neg, 3),
                share_with_neutral=round(share_neu, 3),
                recent=marginals[-recent_n:],
                source_urls=urls,
                source_domains=[d for d, _ in domains.most_common(5)],
                unparsed_rows=unparsed,
                collection_mode=mode,
                mode_reason=reason,
            )
        )
    records.sort(key=lambda s: (s.country, s.country_key, s.series))
    return records


def existing_marginals(master: list[MasterRow]) -> dict[tuple[str, str], list[Marginal]]:
    """All parsed marginals per (Country key, Series), for duplicate checks."""
    out: dict[tuple[str, str], list[Marginal]] = defaultdict(list)
    for r in master:
        pdate = parse_date(r.date)
        if pdate is None or not r.series.strip():
            continue
        out[(clean_key(r.country), r.series.strip())].append(
            Marginal(r.row, pdate.date, pdate.precision, parse_count(r.n), parse_percent(r.positive),
                     parse_percent(r.neutral), parse_percent(r.negative), r.source.strip())
        )
    return out
