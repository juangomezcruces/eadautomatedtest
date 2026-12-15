"""Load the EAP internal dataset.

Two Google Sheets make up the internal dataset, and the public interface at
executiveapproval.org reads both through a Netlify function:

* "EAD Data Collection Master": one row per survey marginal
  (Series, Date, Total Count, Positive, Neutral, Negative, _, _, Source, Country).
* "EAD Series and Question Wording": one row per (Country, Series) with the
  pollster's name, the question type and the question wording.

They can be read through that public endpoint, or from CSV exports of the two
sheets (File > Download > CSV in Google Sheets).
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from pathlib import Path

import requests

PUBLIC_ENDPOINT = "https://eap-test.netlify.app/.netlify/functions/getSheetData"
MASTER_SHEET_ID = "14XCgqDSZO2ndl8hXMIQx1v_xUU1oLdZva4Xoe3Blwxg"
REGISTRY_SHEET_ID = "1edCytqaKWUbRQnwMbUocTTZcC3DVGJ0jTFpEfu0qBys"

# Column order of the Master sheet. Columns G and H are unnamed in the sheet; a
# few rows use them for net approval and approval / (approval + disapproval).
MASTER_HEADER = ["Series", "Date", "Total Count", "     Positive", "Neutral", "Negative", "", "", "Source", "Country"]
REGISTRY_HEADER = ["Country", "Series", "Description", "Question Type", "Question Wording", "Method"]


@dataclass(frozen=True)
class MasterRow:
    """One survey marginal exactly as stored in the Master sheet (raw strings)."""

    row: int  # 1-based row number in the sheet (header is row 1)
    series: str
    date: str
    n: str
    positive: str
    neutral: str
    negative: str
    source: str
    country: str


@dataclass(frozen=True)
class RegistryRow:
    """One (Country, Series) entry of "EAD Series and Question Wording"."""

    country: str
    series: str
    description: str
    question_type: str
    question_wording: str
    method: str


def _cell(values: list[str], i: int) -> str:
    return values[i] if i < len(values) and values[i] is not None else ""


def master_rows_from_values(values: list[list[str]], first_row: int = 1) -> list[MasterRow]:
    """Convert sheet values (header included when first_row == 1) to MasterRow objects."""
    rows: list[MasterRow] = []
    for offset, v in enumerate(values):
        row_number = first_row + offset
        if row_number == 1:
            continue  # header
        v = [str(x) if x is not None else "" for x in v]
        if not any(x.strip() for x in v):
            continue
        rows.append(
            MasterRow(
                row=row_number,
                series=_cell(v, 0),
                date=_cell(v, 1),
                n=_cell(v, 2),
                positive=_cell(v, 3),
                neutral=_cell(v, 4),
                negative=_cell(v, 5),
                source=_cell(v, 8),
                country=_cell(v, 9),
            )
        )
    return rows


def registry_rows_from_values(values: list[list[str]], has_header: bool = True) -> list[RegistryRow]:
    rows: list[RegistryRow] = []
    for i, v in enumerate(values):
        if has_header and i == 0:
            continue
        v = [str(x) if x is not None else "" for x in v]
        if not _cell(v, 0).strip() or not _cell(v, 1).strip():
            continue
        rows.append(
            RegistryRow(
                country=_cell(v, 0),
                series=_cell(v, 1),
                description=_cell(v, 2),
                question_type=_cell(v, 3),
                question_wording=_cell(v, 4),
                method=_cell(v, 5),
            )
        )
    return rows


def fetch_range(sheet_id: str, a1_range: str, *, timeout: float = 120, http: requests.Session | None = None) -> list[list[str]] | None:
    """Fetch one range through the public endpoint. Returns None past the end of the sheet."""
    http = http or requests.Session()
    resp = http.get(PUBLIC_ENDPOINT, params={"spreadsheetId": sheet_id, "range": a1_range}, timeout=timeout)
    if resp.status_code != 200:
        if "exceeds grid limits" in resp.text:
            return None
        resp.raise_for_status()
    data = resp.json()
    if isinstance(data, dict) and "error" in data:
        if "exceeds grid limits" in str(data["error"]):
            return None
        raise RuntimeError(f"Sheet endpoint error for {a1_range}: {data['error']}")
    return data or []


def fetch_master(*, chunk: int = 20000, max_rows: int = 1_000_000) -> list[MasterRow]:
    """Download every row of the Master sheet in chunks.

    Note: the public visualization page stops at row 80,000; this loader keeps
    going until the end of the sheet.
    """
    http = requests.Session()
    rows: list[MasterRow] = []
    start = 1
    while start <= max_rows:
        end = start + chunk - 1
        values = fetch_range(MASTER_SHEET_ID, f"A{start}:J{end}", http=http)
        if not values:
            break
        rows.extend(master_rows_from_values(values, first_row=start))
        if len(values) < chunk:
            break
        start = end + 1
    return rows


def fetch_registry() -> list[RegistryRow]:
    values = fetch_range(REGISTRY_SHEET_ID, "A1:F5000") or []
    return registry_rows_from_values(values, has_header=True)


def _read_csv(path: Path) -> list[list[str]]:
    text = Path(path).read_text(encoding="utf-8-sig")
    return list(csv.reader(io.StringIO(text)))


def load_master_csv(path: str | Path) -> list[MasterRow]:
    """Read a CSV export of the Master sheet (header in the first line)."""
    return master_rows_from_values(_read_csv(Path(path)), first_row=1)


def load_registry_csv(path: str | Path) -> list[RegistryRow]:
    return registry_rows_from_values(_read_csv(Path(path)), has_header=True)


def write_master_csv(rows: list[MasterRow], path: str | Path) -> None:
    """Write rows so that line N of the file is row N of the sheet (blank rows are kept blank)."""
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(MASTER_HEADER)
        next_row = 2
        for r in sorted(rows, key=lambda r: r.row):
            while next_row < r.row:
                w.writerow([""] * len(MASTER_HEADER))
                next_row += 1
            w.writerow([r.series, r.date, r.n, r.positive, r.neutral, r.negative, "", "", r.source, r.country])
            next_row = r.row + 1


def write_registry_csv(rows: list[RegistryRow], path: str | Path) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(REGISTRY_HEADER)
        for r in rows:
            w.writerow([r.country, r.series, r.description, r.question_type, r.question_wording, r.method])
