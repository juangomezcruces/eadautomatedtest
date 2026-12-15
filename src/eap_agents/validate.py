"""Check what the agents return before anything reaches the Master sheet.

Every observation gets a status:

* ``reject``: cannot go in (bad numbers or dates, a duplicate of a Master row,
  a series the brief does not know).
* ``review``: plausible but needs a person (a large change from the previous
  marginal, the numbers not found in the quoted evidence, an older release
  missing from the sheet, low confidence, ...).
* ``accept``: passed every check.

No check calls a model.
"""

from __future__ import annotations

import datetime as dt
import itertools
import re
from dataclasses import dataclass, field

from pydantic import ValidationError

from . import config
from .catalog import Marginal
from .normalize import domain_of
from .schema import Candidate, Coverage, Observation

DATE_RULES = ("end", "midpoint")


def eap_date(obs: Observation, rule: str = "end") -> dt.date | None:
    """The date the Master sheet records for a marginal.

    rule="end": last day of fieldwork (default); rule="midpoint": middle of
    fieldwork. With only the month of fieldwork known, the 15th of that month
    (the convention already used in the sheet); with no fieldwork date at all,
    the publication date.
    """
    start, end = obs.fieldwork_start, obs.fieldwork_end
    if rule == "midpoint" and start and end and end >= start:
        return start + (end - start) / 2
    if end:
        return end
    if start:
        return start
    if obs.fieldwork_month:
        y, m = map(int, obs.fieldwork_month.split("-"))
        return dt.date(y, m, 15)
    return obs.publication_date


_NUM = re.compile(r"(?<![\d.,])\d{1,3}(?:[.,]\d{1,2})?(?![\d])")


def _numbers_in(text: str) -> list[float]:
    out = []
    for tok in _NUM.findall(text or ""):
        try:
            out.append(float(tok.replace(",", ".")))
        except ValueError:
            pass
    return out


def value_in_evidence(value: float, evidence: str, tol: float = 0.11) -> bool:
    """True if `value` appears in the quote, alone or as a sum of two or three quoted numbers."""
    nums = _numbers_in(evidence)
    if any(abs(n - value) <= tol for n in nums):
        return True
    small = [n for n in nums if n <= 100][:40]
    for k in (2, 3):
        for combo in itertools.combinations(small, k):
            if abs(sum(combo) - value) <= tol * k:
                return True
    return False


@dataclass
class CheckedObservation:
    country: str
    raw: dict
    obs: Observation | None
    date: dt.date | None
    status: str = "accept"
    flags: list[str] = field(default_factory=list)  # reasons for reject/review
    info: list[str] = field(default_factory=list)  # notes that do not block acceptance
    session_id: str | None = None

    def reject(self, why: str) -> None:
        self.status = "reject"
        self.flags.append(why)

    def review(self, why: str) -> None:
        if self.status != "reject":
            self.status = "review"
        self.flags.append(why)


@dataclass
class CountryReport:
    country: str
    session_id: str | None
    observations: list[CheckedObservation]
    coverage: list[Coverage]
    candidates: list[tuple[Candidate, str]]  # (candidate, note)
    problems: list[str]
    summary: str = ""


def _brief_index(brief: dict) -> tuple[dict[tuple[str, str], dict], set[tuple[str, str]]]:
    requested = {(s["country_key"], s["series"]): s for s in brief.get("series", [])}
    known = {(s["country_key"], s["series"]) for s in brief.get("known_series_not_requested", [])}
    return requested, known


def validate_country(
    result: dict,
    brief: dict,
    existing: dict[tuple[str, str], list[Marginal]],
    *,
    date_rule: str = "end",
    session_id: str | None = None,
    jump_threshold: float = 15.0,
) -> CountryReport:
    country = brief.get("country") or result.get("country", "?")
    as_of = dt.date.fromisoformat(brief["as_of"])
    requested, known = _brief_index(brief)
    problems: list[str] = []
    if result.get("country") and result["country"] != country:
        problems.append(f"result.json is for {result['country']!r}, brief is for {country!r}")

    checked: list[CheckedObservation] = []
    seen: dict[tuple, CheckedObservation] = {}
    for raw in result.get("observations") or []:
        try:
            obs = Observation.model_validate(raw)
        except ValidationError as e:
            c = CheckedObservation(country, raw if isinstance(raw, dict) else {"raw": raw}, None, None, session_id=session_id)
            c.reject("schema: " + "; ".join(f"{'.'.join(map(str, err['loc']))}: {err['msg']}" for err in e.errors()[:3]))
            checked.append(c)
            continue
        c = CheckedObservation(country, raw, obs, eap_date(obs, date_rule), session_id=session_id)
        checked.append(c)
        key = (obs.country_key, obs.series)

        if key not in requested and key not in known:
            c.reject("unknown_series: not in the brief (report it as a new series candidate)")
        if c.date is None:
            c.reject("no_date: no fieldwork or publication date")
        elif c.date > as_of + dt.timedelta(days=1):
            c.reject(f"future_date: {c.date.isoformat()} is after as_of {as_of.isoformat()}")
        if obs.fieldwork_start and obs.fieldwork_end and obs.fieldwork_end < obs.fieldwork_start:
            c.reject("fieldwork_dates_reversed")
        total = obs.positive + (obs.neutral or 0) + (obs.negative or 0) + (obs.other or 0)
        if total > 102.0:
            c.reject(f"categories_sum_to_{total:.1f}")
        if obs.positive == 0:
            c.review("zero_positive")

        history = sorted(existing.get(key, []), key=lambda m: m.date)
        if c.date is not None:
            for m in history:
                if abs((m.date - c.date).days) <= 10 and m.positive is not None and abs(m.positive - obs.positive) <= 0.6:
                    c.reject(f"duplicate_of_master_row_{m.row}")
                    break
            else:
                same_day = [m for m in history if abs((m.date - c.date).days) <= 3 and m.positive is not None]
                if same_day:
                    c.review(f"conflicts_with_master_row_{same_day[0].row} (positive {same_day[0].positive})")
            if history and c.date <= history[-1].date:
                c.review(f"backfill: older than the latest marginal ({history[-1].date.isoformat()})")
            prev = [m for m in history if m.date < c.date and m.positive is not None]
            if prev and (c.date - prev[-1].date).days <= 180 and abs(prev[-1].positive - obs.positive) > jump_threshold:
                c.review(f"large_change: positive {prev[-1].positive} -> {obs.positive} since {prev[-1].date.isoformat()}")

            dup_key = (key, c.date, round(obs.positive, 1))
            if dup_key in seen and c.status != "reject":
                c.reject("duplicate_in_run")
            else:
                for (k2, d2, _), other in seen.items():
                    if k2 == key and d2 == c.date and other is not c:
                        c.review("two_values_same_date_in_run")
                        break
                seen[dup_key] = c

        brief_series = requested.get(key)
        if brief_series:
            coding = brief_series.get("coding", {})
            if coding.get("reports_negative") and obs.negative is None:
                c.review("missing_negative: the series usually reports disapproval")
            if coding.get("reports_neutral") and obs.neutral is None:
                c.info.append("missing_neutral: the series usually reports a middle category")
            if not coding.get("reports_neutral") and obs.neutral is not None:
                c.info.append("neutral_not_in_history")
            known_domains = set(brief_series.get("known_source_domains") or [])
            dom = domain_of(obs.source_url)
            if dom and known_domains and dom not in known_domains:
                c.info.append(f"new_source_domain: {dom}")

        if not value_in_evidence(obs.positive, obs.evidence_quote):
            c.review("evidence_lacks_positive_value")
        if obs.negative is not None and not value_in_evidence(obs.negative, obs.evidence_quote):
            c.review("evidence_lacks_negative_value")
        dom = domain_of(obs.source_url)
        if dom is None:
            c.review("source_not_a_url")
        elif dom in config.INTERNAL_HOSTS:
            c.review(f"source_is_internal_host: {dom}")
        if obs.from_image:
            c.review("read_from_image")
        if obs.confidence != "high":
            c.review(f"{obs.confidence}_confidence")
        if obs.sample_size is not None and obs.sample_size < 100:
            c.review(f"small_sample: {obs.sample_size}")

    coverage: list[Coverage] = []
    for raw in result.get("coverage") or []:
        try:
            coverage.append(Coverage.model_validate(raw))
        except ValidationError as e:
            problems.append(f"invalid coverage entry {raw!r:.120}: {e.errors()[0]['msg']}")
    covered = {(cv.country_key, cv.series) for cv in coverage}
    for key in requested:
        if key not in covered:
            problems.append(f"no coverage entry for {key[0]} / {key[1]}")

    known_pollsters = {s["pollster"].casefold() for s in brief.get("series", [])} | {
        s["pollster"].casefold() for s in brief.get("known_series_not_requested", [])
    }
    candidates: list[tuple[Candidate, str]] = []
    for raw in result.get("new_series_candidates") or []:
        try:
            cand = Candidate.model_validate(raw)
        except ValidationError as e:
            problems.append(f"invalid candidate {raw!r:.120}: {e.errors()[0]['msg']}")
            continue
        note = "pollster already has a series in the sheet" if cand.pollster.casefold() in known_pollsters else ""
        candidates.append((cand, note))

    return CountryReport(
        country=country,
        session_id=session_id,
        observations=checked,
        coverage=coverage,
        candidates=candidates,
        problems=problems,
        summary=str(result.get("summary") or ""),
    )
