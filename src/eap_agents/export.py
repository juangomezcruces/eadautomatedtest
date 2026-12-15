"""Write the staging files a person reviews before pasting rows into the Master sheet."""

from __future__ import annotations

import csv
from pathlib import Path

from .sources import MASTER_HEADER
from .validate import CountryReport


def _num(v: float | int | None) -> str:
    if v is None:
        return ""
    if isinstance(v, int):
        return str(v)
    return f"{v:.2f}".rstrip("0").rstrip(".")


def _mdy(d) -> str:
    return f"{d.month}/{d.day}/{d.year}" if d else ""


def write_staging(reports: list[CountryReport], out_dir: Path, *, include_review: bool = False, run_costs: dict[str, str] | None = None) -> dict[str, Path]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "master_rows": out_dir / "master_rows.csv",
        "review": out_dir / "review.csv",
        "coverage": out_dir / "coverage.csv",
        "candidates": out_dir / "new_series_candidates.csv",
        "summary": out_dir / "summary.md",
    }
    statuses = {"accept", "review"} if include_review else {"accept"}

    with open(paths["master_rows"], "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(MASTER_HEADER)
        rows = [c for rep in reports for c in rep.observations if c.status in statuses and c.obs is not None]
        rows.sort(key=lambda c: (c.obs.country_key, c.obs.series, c.date))
        for c in rows:
            o = c.obs
            w.writerow([o.series, _mdy(c.date), _num(o.sample_size), _num(o.positive), _num(o.neutral),
                        _num(o.negative), "", "", o.source_url, o.country_key])

    with open(paths["review"], "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["status", "flags", "info", "country", "country_key", "series", "pollster", "leader", "eap_date",
                    "fieldwork_start", "fieldwork_end", "fieldwork_month", "publication_date", "sample_size",
                    "positive", "neutral", "negative", "other", "categories_as_published", "coding_note",
                    "question_wording", "source_url", "evidence_quote", "from_image", "confidence", "notes", "session_id"])
        order = {"reject": 0, "review": 1, "accept": 2}
        for rep in reports:
            for c in sorted(rep.observations, key=lambda c: order[c.status]):
                o = c.obs
                if o is None:
                    # unparseable record: its raw text goes in the notes column
                    w.writerow([c.status, " | ".join(c.flags), "", rep.country] + [""] * 21 + [str(c.raw)[:500], c.session_id or ""])
                    continue
                w.writerow([
                    c.status, " | ".join(c.flags), " | ".join(c.info), rep.country, o.country_key, o.series, o.pollster,
                    o.leader, c.date.isoformat() if c.date else "",
                    o.fieldwork_start or "", o.fieldwork_end or "", o.fieldwork_month or "", o.publication_date or "",
                    _num(o.sample_size), _num(o.positive), _num(o.neutral), _num(o.negative), _num(o.other),
                    o.categories_as_published, o.coding_note, o.question_wording, o.source_url, o.evidence_quote,
                    o.from_image, o.confidence, o.notes, c.session_id or "",
                ])

    with open(paths["coverage"], "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["country", "country_key", "series", "status", "latest_release_seen", "checked_urls", "notes"])
        for rep in reports:
            for cv in rep.coverage:
                w.writerow([rep.country, cv.country_key, cv.series, cv.status, cv.latest_release_seen or "",
                            " | ".join(cv.checked_urls), cv.notes])

    with open(paths["candidates"], "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["country", "country_key", "pollster", "question_type", "question_wording", "example_url",
                    "latest_values", "frequency", "notes", "check"])
        for rep in reports:
            for cand, note in rep.candidates:
                w.writerow([rep.country, cand.country_key, cand.pollster, cand.question_type, cand.question_wording,
                            cand.example_url, cand.latest_values, cand.frequency, cand.notes, note])

    lines = ["# EAP collection run", "", "| Country | Accepted | Review | Rejected | Series covered | Candidates | Cost (list) | Problems |",
             "|---|---:|---:|---:|---:|---:|---:|---|"]
    totals = {"accept": 0, "review": 0, "reject": 0}
    for rep in reports:
        counts = {s: sum(c.status == s for c in rep.observations) for s in totals}
        for s in totals:
            totals[s] += counts[s]
        cost = (run_costs or {}).get(rep.country, "")
        lines.append(f"| {rep.country} | {counts['accept']} | {counts['review']} | {counts['reject']} | {len(rep.coverage)} | "
                     f"{len(rep.candidates)} | {cost} | {'; '.join(rep.problems)[:300]} |")
    lines += ["", f"Total: {totals['accept']} accepted, {totals['review']} to review, {totals['reject']} rejected.", ""]
    lines.append(f"`master_rows.csv` holds the {'accepted and review' if include_review else 'accepted'} rows in the Master sheet's column order.")
    lines.append("Check `review.csv` (flags column) before pasting anything marked review.")
    for rep in reports:
        if rep.summary:
            lines += ["", f"## {rep.country}", "", rep.summary]
    paths["summary"].write_text("\n".join(lines) + "\n", encoding="utf-8")
    return paths
