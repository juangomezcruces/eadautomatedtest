"""Who held each office, from Wikidata (free, no key): head of state (P35) and head of government (P6),
with each person's name in English and in the scripts the press of their country uses (이재명, 石破茂,
Владимир Путин, ...)."""

from __future__ import annotations

import datetime as dt
import json
import re
import unicodedata
from pathlib import Path

import requests

from .extract import fold_same_length, script_of
from .web import USER_AGENT

SPARQL = "https://query.wikidata.org/sparql"

# Master-sheet country names that differ from Wikidata's English labels and aliases.
NAME_FIXES = {"Russian Federation": "Russia", "Trinidad & Tobago": "Trinidad and Tobago", "Czech Republic": "Czech Republic"}

# Names kept besides English: those in the languages of the country's press that are written in another
# script (ISO 3166 alpha-2 -> Wikidata label languages).
COUNTRY_LANGUAGES = {
    "KR": ("ko",), "JP": ("ja",), "HK": ("zh-hant", "zh"), "TW": ("zh-hant", "zh"), "CN": ("zh",), "MO": ("zh-hant",),
    "RU": ("ru",), "UA": ("uk", "ru"), "BY": ("be", "ru"), "KZ": ("ru", "kk"), "KG": ("ru", "ky"), "BG": ("bg",),
    "RS": ("sr",), "MK": ("mk",), "ME": ("sr",), "BA": ("sr",), "IL": ("he",), "IR": ("fa",), "GR": ("el",),
    "CY": ("el",), "AM": ("hy",), "GE": ("ka",), "TH": ("th",), "MN": ("mn",),
    **{iso: ("ar",) for iso in ("IQ", "JO", "EG", "SA", "AE", "QA", "KW", "BH", "OM", "YE", "SY", "LB", "PS", "LY",
                                "TN", "DZ", "MA", "SD")},
}
NATIVE_LANGUAGES = tuple(sorted({lang for langs in COUNTRY_LANGUAGES.values() for lang in langs}))
CACHE_VERSION = 4

_QUERY = """
SELECT ?name ?c ?iso ?prop ?person ?personLabel ?start ?end ?native ?lang ?family WHERE {
  VALUES ?name { %s }
  { ?c rdfs:label ?name } UNION { ?c skos:altLabel ?name }
  ?c wdt:P297 ?iso .
  VALUES (?prop ?ps) { (p:P35 ps:P35) (p:P6 ps:P6) }
  ?c ?prop ?st .
  ?st ?ps ?person .
  OPTIONAL { ?st pq:P580 ?start }
  OPTIONAL { ?st pq:P582 ?end }
  FILTER(!BOUND(?end) || ?end >= "2000-01-01T00:00:00Z"^^xsd:dateTime)
  OPTIONAL {
    ?person rdfs:label ?native . BIND(LANG(?native) AS ?lang) FILTER(?lang IN (%s))
    OPTIONAL { ?person wdt:P734 ?f . ?f rdfs:label ?family . FILTER(LANG(?family) = ?lang) }
  }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "en". }
}
"""


def _iso_date(value: str | None) -> str | None:
    return value[:10] if value else None


def fetch_leaders(countries: list[str], *, timeout: float = 60, batch: int = 10) -> dict[str, dict]:
    """{country: {"iso2": "CL", "head_of_state": [{name, start, end, names}], "head_of_government": [...]}},
    asking Wikidata about `batch` countries at a time."""
    out: dict[str, dict] = {}
    failed = 0
    for i in range(0, len(countries), batch):
        for attempt in range(2):  # Wikidata's query service is sometimes slow: one retry, then move on
            try:
                out.update(_fetch_batch(countries[i:i + batch], timeout * (attempt + 1)))
                break
            except (requests.RequestException, ValueError, KeyError):
                failed += attempt
    if failed and not out:
        raise requests.ConnectionError("Wikidata did not answer")
    return out


def _fetch_batch(countries: list[str], timeout: float) -> dict[str, dict]:
    names = {c: NAME_FIXES.get(c, c) for c in countries}
    values = " ".join('"%s"@en' % n.replace('"', "") for n in sorted(set(names.values())))
    langs = ", ".join(f'"{lang}"' for lang in NATIVE_LANGUAGES)
    r = requests.get(SPARQL, params={"query": _QUERY % (values, langs), "format": "json"},
                     headers={"User-Agent": USER_AGENT, "Accept": "application/sparql-results+json"}, timeout=timeout)
    r.raise_for_status()
    by_name: dict[str, dict] = {}
    terms: dict[tuple, dict] = {}
    for b in r.json()["results"]["bindings"]:
        name = b["name"]["value"]
        entry = by_name.setdefault(name, {"iso2": b["iso"]["value"], "head_of_state": [], "head_of_government": []})
        office = "head_of_state" if b["prop"]["value"].endswith("P35") else "head_of_government"
        start, end = _iso_date(b.get("start", {}).get("value")), _iso_date(b.get("end", {}).get("value"))
        key = (name, office, b["person"]["value"], start, end)
        if key not in terms:
            terms[key] = {"name": b["personLabel"]["value"], "start": start, "end": end, "names": []}
            entry[office].append(terms[key])
        lang = b.get("lang", {}).get("value")
        if lang not in COUNTRY_LANGUAGES.get(b["iso"]["value"], ()):
            continue
        # the name, and the family name alone, which the Japanese press uses ("高市内閣"); only a family
        # name the full name starts with (Wikidata also lists earlier family names)
        native, family = b.get("native", {}).get("value"), b.get("family", {}).get("value")
        for n in (native, family if family and native and native.startswith(family) else None):
            if n and n not in terms[key]["names"] and n != terms[key]["name"]:
                terms[key]["names"].append(n)
    return {c: by_name[n] for c, n in names.items() if n in by_name}


def load_or_fetch(countries: list[str], cache: Path, *, max_age_days: float = 7) -> dict[str, dict]:
    cache = Path(cache)
    data: dict[str, dict] = {}
    fresh = False
    if cache.exists():
        data = json.loads(cache.read_text(encoding="utf-8"))
        fresh = (dt.datetime.now().timestamp() - cache.stat().st_mtime) < max_age_days * 86400
        if data.get("_version") != CACHE_VERSION:
            data, fresh = {}, False  # written by an earlier version: no names in other scripts
        if fresh and all(c in data for c in countries):
            return data
    try:
        data.update(fetch_leaders([c for c in countries if c not in data or not fresh]))
        data["_version"] = CACHE_VERSION
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    except (requests.RequestException, ValueError, KeyError):
        pass  # leaders are a help, not a requirement
    return data


def in_window(terms: list[dict], start: dt.date, end: dt.date) -> list[str]:
    """Names of everyone whose term overlaps [start, end]."""
    out = []
    for t in terms:
        s = dt.date.fromisoformat(t["start"]) if t.get("start") else dt.date.min
        e = dt.date.fromisoformat(t["end"]) if t.get("end") else dt.date.max
        if s <= end and e >= start and t["name"] not in out:
            out.append(t["name"])
    return out


def fold(text: str) -> str:
    """Lowercase without accents, for matching names and keywords."""
    return "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(c))


_PARTICLES = {"da", "de", "del", "der", "di", "do", "dos", "la", "las", "le", "los", "van", "von", "y", "e", "bin", "al"}
_PATRONYMIC = re.compile(r"(?:ович|евич|ьич|овна|евна|ична|инична)$")  # "владимирович": shared by many


def name_tokens(name: str) -> list[str]:
    """Tokens that identify a leader in a text: every name part after the first, four letters or more
    ("Luiz Inácio Lula da Silva" -> inacio, lula, silva; "Владимир Владимирович Путин" -> путин). A name
    in Korean, Japanese or Chinese is matched whole ("이재명", "石破茂")."""
    folded = fold_same_length(name)
    if script_of(folded) == "cjk":
        compact = re.sub(r"[\s・·]", "", folded)
        return [compact] if len(compact) >= 2 else []
    parts = [p for p in folded.replace("-", " ").split() if p.isalpha()]
    return [p for p in parts[1:] if len(p) >= 4 and p not in _PARTICLES and not _PATRONYMIC.search(p)]


def all_names(info: dict) -> dict[str, list[str]]:
    """English name -> every name Wikidata gives for that person (English first)."""
    out: dict[str, list[str]] = {}
    for office in ("head_of_state", "head_of_government"):
        for t in info.get(office, []):
            names = out.setdefault(t["name"], [t["name"]])
            names += [n for n in t.get("names", []) if n not in names]
    return out
