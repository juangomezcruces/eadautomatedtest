"""Who held each office, from Wikidata (free, no key): head of state (P35) and head of government (P6)."""

from __future__ import annotations

import datetime as dt
import json
import unicodedata
from pathlib import Path

import requests

from .web import USER_AGENT

SPARQL = "https://query.wikidata.org/sparql"

# Master-sheet country names that differ from Wikidata's English labels and aliases.
NAME_FIXES = {"Russian Federation": "Russia", "Trinidad & Tobago": "Trinidad and Tobago", "Czech Republic": "Czech Republic"}

_QUERY = """
SELECT ?name ?c ?iso ?prop ?personLabel ?start ?end WHERE {
  VALUES ?name { %s }
  { ?c rdfs:label ?name } UNION { ?c skos:altLabel ?name }
  ?c wdt:P297 ?iso .
  VALUES (?prop ?ps) { (p:P35 ps:P35) (p:P6 ps:P6) }
  ?c ?prop ?st .
  ?st ?ps ?person .
  OPTIONAL { ?st pq:P580 ?start }
  OPTIONAL { ?st pq:P582 ?end }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "en". }
}
"""


def _iso_date(value: str | None) -> str | None:
    return value[:10] if value else None


def fetch_leaders(countries: list[str], *, timeout: float = 60) -> dict[str, dict]:
    """{country: {"iso2": "CL", "head_of_state": [{name, start, end}], "head_of_government": [...]}}"""
    names = {c: NAME_FIXES.get(c, c) for c in countries}
    values = " ".join('"%s"@en' % n.replace('"', "") for n in sorted(set(names.values())))
    r = requests.get(SPARQL, params={"query": _QUERY % values, "format": "json"},
                     headers={"User-Agent": USER_AGENT, "Accept": "application/sparql-results+json"}, timeout=timeout)
    r.raise_for_status()
    by_name: dict[str, dict] = {}
    for b in r.json()["results"]["bindings"]:
        name = b["name"]["value"]
        entry = by_name.setdefault(name, {"iso2": b["iso"]["value"], "head_of_state": [], "head_of_government": []})
        office = "head_of_state" if b["prop"]["value"].endswith("P35") else "head_of_government"
        term = {"name": b["personLabel"]["value"], "start": _iso_date(b.get("start", {}).get("value")),
                "end": _iso_date(b.get("end", {}).get("value"))}
        if term not in entry[office]:
            entry[office].append(term)
    return {c: by_name[n] for c, n in names.items() if n in by_name}


def load_or_fetch(countries: list[str], cache: Path, *, max_age_days: float = 7) -> dict[str, dict]:
    cache = Path(cache)
    data: dict[str, dict] = {}
    if cache.exists():
        data = json.loads(cache.read_text(encoding="utf-8"))
        fresh = (dt.datetime.now().timestamp() - cache.stat().st_mtime) < max_age_days * 86400
        if fresh and all(c in data for c in countries):
            return data
    try:
        data.update(fetch_leaders(countries))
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


def name_tokens(name: str) -> list[str]:
    """Tokens that identify a leader in a headline: every name part after the first, four letters or more."""
    parts = [p for p in fold(name).replace("-", " ").split() if p.isalpha()]
    return [p for p in parts[1:] if len(p) >= 4 and p not in _PARTICLES]
