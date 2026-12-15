#!/usr/bin/env python3
"""Check a country result file inside the agent's container.

This file is uploaded into every session as /mnt/session/uploads/check_result.py,
so it must run on a bare Python 3 with the standard library only. The agent runs

    python3 /mnt/session/uploads/check_result.py \
        /mnt/session/outputs/result.json \
        /mnt/session/uploads/brief.json \
        /mnt/session/uploads/result.schema.json

and fixes every ERROR before it finishes. WARN lines are for the agent to look
at; they do not make the check fail. The pipeline validates the file again on
the host with the full rules (eap_agents.validate).
"""

from __future__ import annotations

import datetime as dt
import json
import re
import sys

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_NUMBER = re.compile(r"(?<![\d.,])(\d{1,3}(?:[.,]\d{1,2})?)(?![\d])")


def _type_ok(value, expected: str) -> bool:
    if expected == "null":
        return value is None
    if expected == "string":
        return isinstance(value, str)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "array":
        return isinstance(value, list)
    if expected == "object":
        return isinstance(value, dict)
    return True


def schema_errors(value, schema: dict, root: dict, path: str = "$") -> list[str]:
    """Validate against the subset of JSON Schema that pydantic emits for result.schema.json."""
    if "$ref" in schema:
        name = schema["$ref"].split("/")[-1]
        return schema_errors(value, root.get("$defs", {})[name], root, path)
    if "anyOf" in schema:
        options = [schema_errors(value, s, root, path) for s in schema["anyOf"]]
        if any(not o for o in options):
            return []
        return [min(options, key=len)[0]] if options else []
    errs: list[str] = []
    expected = schema.get("type")
    if expected and not _type_ok(value, expected):
        return [f"{path}: expected {expected}, got {type(value).__name__}"]
    if "enum" in schema and value not in schema["enum"]:
        errs.append(f"{path}: {value!r} is not one of {schema['enum']}")
    if "const" in schema and value != schema["const"]:
        errs.append(f"{path}: must be {schema['const']!r}")
    if isinstance(value, str):
        if schema.get("format") == "date":
            if not _DATE.match(value):
                errs.append(f"{path}: {value!r} is not a YYYY-MM-DD date")
            else:
                try:
                    dt.date.fromisoformat(value)
                except ValueError:
                    errs.append(f"{path}: {value!r} is not a real date")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errs.append(f"{path}: {value!r} does not match {schema['pattern']}")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errs.append(f"{path}: {value} is below {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errs.append(f"{path}: {value} is above {schema['maximum']}")
    if isinstance(value, list) and "items" in schema:
        for i, item in enumerate(value):
            errs.extend(schema_errors(item, schema["items"], root, f"{path}[{i}]"))
    if isinstance(value, dict):
        props = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                errs.append(f"{path}: missing required field {key!r}")
        if schema.get("additionalProperties") is False:
            for key in value:
                if key not in props:
                    errs.append(f"{path}: unknown field {key!r}")
        for key, sub in props.items():
            if key in value:
                errs.extend(schema_errors(value[key], sub, root, f"{path}.{key}"))
    return errs


def _date(text):
    try:
        return dt.date.fromisoformat(text) if text else None
    except (TypeError, ValueError):
        return None


def _numbers(text: str) -> list[float]:
    return [float(n.replace(",", ".")) for n in _NUMBER.findall(text or "")]


def brief_checks(result: dict, brief: dict) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    requested = {(s["country_key"], s["series"]): s for s in brief.get("series", [])}
    as_of = _date(brief.get("as_of"))
    if result.get("country") != brief.get("country"):
        errors.append(f"country is {result.get('country')!r}, the brief says {brief.get('country')!r}")
    if result.get("as_of") != brief.get("as_of"):
        errors.append(f"as_of is {result.get('as_of')!r}, the brief says {brief.get('as_of')!r}")

    covered = {(c.get("country_key"), c.get("series")) for c in result.get("coverage", []) if isinstance(c, dict)}
    for key in requested:
        if key not in covered:
            errors.append(f"coverage: no entry for series {key[1]!r} ({key[0]})")
    for key in covered - set(requested):
        errors.append(f"coverage: series {key[1]!r} ({key[0]}) is not in the brief")

    seen: dict[tuple, int] = {}
    for i, obs in enumerate(result.get("observations", [])):
        if not isinstance(obs, dict):
            continue
        where = f"observations[{i}] ({obs.get('series')}, {obs.get('fieldwork_end') or obs.get('fieldwork_month') or obs.get('publication_date')})"
        key = (obs.get("country_key"), obs.get("series"))
        spec = requested.get(key)
        if spec is None:
            errors.append(f"{where}: series is not in the brief; put other questions in new_series_candidates")
            continue
        start, end = _date(obs.get("fieldwork_start")), _date(obs.get("fieldwork_end"))
        if not (end or start or obs.get("fieldwork_month") or obs.get("publication_date")):
            errors.append(f"{where}: no date at all; give fieldwork dates, fieldwork_month or publication_date")
        if start and end and start > end:
            errors.append(f"{where}: fieldwork_start is after fieldwork_end")
        last = end or start or _date(obs.get("publication_date"))
        if last and as_of and last > as_of:
            errors.append(f"{where}: date {last} is after as_of {as_of}")
        since = _date(spec.get("search_from"))
        if last and since and last < since:
            warnings.append(f"{where}: date {last} is before search_from {since}; keep it only if it is missing from recent_marginals and say so in notes")
        total = sum(v for v in (obs.get("positive"), obs.get("neutral"), obs.get("negative")) if isinstance(v, (int, float)))
        if total > 102:
            errors.append(f"{where}: positive + neutral + negative = {total:g}, over 100")
        coding = spec.get("coding", {})
        if coding.get("reports_negative") and obs.get("negative") is None:
            warnings.append(f"{where}: this series usually has a negative value; give it if published")
        quote_numbers = _numbers(obs.get("evidence_quote", ""))
        for field in ("positive", "negative"):
            v = obs.get(field)
            if isinstance(v, (int, float)) and quote_numbers and not any(abs(v - n) <= 0.51 for n in quote_numbers):
                warnings.append(f"{where}: {field}={v:g} does not appear in evidence_quote; if it is a sum of categories, quote every category")
        if not str(obs.get("source_url", "")).startswith(("http://", "https://")):
            errors.append(f"{where}: source_url must be an http(s) URL")
        dup = (key, str(last), obs.get("positive"))
        if dup in seen:
            errors.append(f"{where}: same series, date and value as observations[{seen[dup]}]")
        seen[dup] = i
    return errors, warnings


def main(argv: list[str]) -> int:
    if len(argv) not in (3, 4):
        print(__doc__)
        return 2
    try:
        with open(argv[1], encoding="utf-8") as fh:
            result = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"ERROR cannot read {argv[1]} as JSON: {exc}")
        return 1
    with open(argv[2], encoding="utf-8") as fh:
        brief = json.load(fh)
    errors: list[str] = []
    warnings: list[str] = []
    if len(argv) == 4:
        with open(argv[3], encoding="utf-8") as fh:
            schema = json.load(fh)
        errors.extend(schema_errors(result, schema, schema))
    if isinstance(result, dict):
        e, w = brief_checks(result, brief)
        errors.extend(e)
        warnings.extend(w)
    for line in errors:
        print(f"ERROR {line}")
    for line in warnings:
        print(f"WARN  {line}")
    n_obs = len(result.get("observations", [])) if isinstance(result, dict) else 0
    print(f"{len(errors)} errors, {len(warnings)} warnings, {n_obs} observations")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
