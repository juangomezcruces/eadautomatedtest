"""Parse the hand-entered values of the Master sheet.

Dates are mostly M/D/YYYY, but the sheet also holds M/D/YY, year-only and
month-only dates, spreadsheet serial numbers ("37422"), ranges
("5/19/2023 + 7/9/2023") and typos ("08//28/2025"). Numbers can carry "%",
decimal commas or thousands separators, and missing values are written as "",
"--", "—" or "N/A".
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from urllib.parse import urlparse

EXCEL_EPOCH = dt.date(1899, 12, 30)


@dataclass(frozen=True)
class ParsedDate:
    date: dt.date
    precision: str  # "day", "month" or "year"


def _mk(y: int, m: int, d: int) -> dt.date | None:
    try:
        return dt.date(y, m, d)
    except ValueError:
        return None


def _year(y: int) -> int:
    if y < 100:
        return 2000 + y if y < 50 else 1900 + y
    return y


def parse_date(raw: str) -> ParsedDate | None:
    """Parse a Master-sheet date. Month-only dates map to the 15th, the EAP convention."""
    s = (raw or "").strip().rstrip("*").strip()
    if not s:
        return None
    if "+" in s:  # a range written as "a + b": keep the last date
        parts = [parse_date(p) for p in s.split("+")]
        parts = [p for p in parts if p]
        return max(parts, key=lambda p: p.date) if parts else None
    s = re.sub(r"/{2,}", "/", s)

    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{2}|\d{4})", s)
    if m:
        mo, d, y = int(m.group(1)), int(m.group(2)), _year(int(m.group(3)))
        date = _mk(y, mo, d) or _mk(y, d, mo)  # tolerate the odd D/M/Y entry
        return ParsedDate(date, "day") if date else None
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})(?:[T ].*)?", s)
    if m:
        date = _mk(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        return ParsedDate(date, "day") if date else None
    m = re.fullmatch(r"(\d{4})-(\d{1,2})", s)
    if m:
        date = _mk(int(m.group(1)), int(m.group(2)), 15)
        return ParsedDate(date, "month") if date else None
    m = re.fullmatch(r"(\d{1,2})/(\d{4})", s)
    if m:
        date = _mk(int(m.group(2)), int(m.group(1)), 15)
        return ParsedDate(date, "month") if date else None
    m = re.fullmatch(r"(\d{4})", s)
    if m and 1900 <= int(s) <= 2100:
        return ParsedDate(dt.date(int(s), 7, 1), "year")
    m = re.fullmatch(r"(\d{5})(?:\.\d+)?", s)
    if m and 20000 <= int(m.group(1)) <= 80000:  # spreadsheet serial date
        return ParsedDate(EXCEL_EPOCH + dt.timedelta(days=int(m.group(1))), "day")
    return None


_MISSING = {"", "-", "--", "—", "–", "n/a", "na", "nan", "none", "null", "."}


def parse_percent(raw: str) -> float | None:
    """Parse a percentage cell ("45", "45.2", "45,2", "45.2%")."""
    s = (raw or "").strip().replace(" ", "").replace(" ", "")
    if s.lower() in _MISSING:
        return None
    s = s.rstrip("%")
    if re.fullmatch(r"-?\d+,\d{1,2}", s):  # decimal comma
        s = s.replace(",", ".")
    s = s.replace(",", "")
    try:
        return float(s)
    except ValueError:
        return None


def parse_count(raw: str) -> int | None:
    """Parse a sample size ("1200", "1,200", "1.213" = 1213)."""
    s = (raw or "").strip().replace(" ", "").replace(" ", "")
    if s.lower() in _MISSING or "/" in s:
        return None
    if re.fullmatch(r"\d{1,3}([.,]\d{3})+", s):
        s = re.sub(r"[.,]", "", s)
    try:
        value = float(s.replace(",", ""))
    except ValueError:
        return None
    return int(round(value)) if value > 0 else None


# Typos and alternate spellings of the country part of a Country key.
COUNTRY_ALIASES = {
    "El Savador": "El Salvador",
    "Portgual": "Portugal",
    "Nothern Cyprus": "Northern Cyprus",
    "Cote D'Ivoire": "Cote d'Ivoire",
    "Türkiye": "Turkey",
    "Czechia": "Czech Republic",
    "Taiwan, Province of China": "Taiwan",
}

# Suffixes the Master sheet uses to split semi-presidential systems by office.
_OFFICE_SUFFIX = re.compile(r"_(pm|pres|gov|government|exec)$", re.IGNORECASE)
_OFFICE_NAMES = {
    "pm": "prime_minister",
    "pres": "president",
    "gov": "government",
    "government": "government",
    "exec": "executive",
}


def clean_key(country_key: str) -> str:
    """Trim a Country key; keys like "Turkey_Pres " and "Turkey_Pres" are the same series."""
    return re.sub(r"\s+", " ", (country_key or "").strip())


def split_key(country_key: str) -> tuple[str, str]:
    """Split "France_Pres" into ("France", "president"); "Chile" -> ("Chile", "executive")."""
    key = clean_key(country_key)
    m = _OFFICE_SUFFIX.search(key)
    if m:
        base, office = key[: m.start()], _OFFICE_NAMES[m.group(1).lower()]
    else:
        base, office = key, "executive"
    base = COUNTRY_ALIASES.get(base.strip(), base.strip())
    return base, office


def domain_of(url: str) -> str | None:
    s = (url or "").strip()
    if not s.lower().startswith(("http://", "https://")):
        return None
    host = (urlparse(s).hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    return host or None


_SECOND_LEVEL = {"com", "co", "org", "net", "gov", "gob", "edu", "ac", "or", "ne", "go", "info", "nic", "mil", "int"}


def registrable_domain(host: str) -> str:
    """Approximate the registrable domain: news.bbc.co.uk -> bbc.co.uk, cdn.atlasintel.org -> atlasintel.org."""
    labels = host.lower().strip(".").split(".")
    if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in _SECOND_LEVEL:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def slug(text: str) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-").lower()
    return s or "x"
