"""The result file: the in-container checker, host-side validation and the staging export."""

import copy
import csv
import json

import pytest

from eap_agents import catalog, container_check, plan
from eap_agents.export import write_staging
from eap_agents.schema import result_json_schema
from eap_agents.sources import MASTER_HEADER
from eap_agents.validate import validate_country

from .conftest import AS_OF


@pytest.fixture
def chile_brief(records):
    briefs, _ = plan.build_briefs(records, plan.PlanOptions(as_of=AS_OF))
    return next(b for b in briefs if b["country"] == "Chile")


def _obs(**kw):
    obs = {
        "country_key": "Chile", "series": "CADEM", "pollster": "Cadem", "leader": "José Antonio Kast",
        "question_wording": "¿Usted aprueba o desaprueba la forma como José Antonio Kast está conduciendo su gobierno?",
        "fieldwork_start": "2026-11-04", "fieldwork_end": "2026-11-06", "publication_date": "2026-11-08",
        "sample_size": 702, "positive": 41, "neutral": None, "negative": 52, "other": 7,
        "categories_as_published": "Aprueba 41%, Desaprueba 52%, No sabe 7%",
        "coding_note": "Aprueba -> positive, Desaprueba -> negative.",
        "source_url": "https://www.cadem.cl/encuestas/plaza-publica-150/",
        "evidence_quote": "la aprobación del Presidente llega a 41% y la desaprobación a 52%",
        "from_image": False, "confidence": "high", "notes": "",
    }
    obs.update(kw)
    return obs


@pytest.fixture
def good_result():
    return {
        "country": "Chile", "as_of": AS_OF.isoformat(),
        "observations": [_obs(), _obs(fieldwork_start="2026-11-25", fieldwork_end="2026-11-27", publication_date=None,
                                     positive=39, negative=54, source_url="https://www.cadem.cl/encuestas/plaza-publica-153/",
                                     evidence_quote="aprobación 39%, desaprobación 54%")],
        "coverage": [{"country_key": "Chile", "series": "CADEM", "status": "updated", "latest_release_seen": "2026-11-27",
                      "checked_urls": ["https://www.cadem.cl/encuestas/"], "notes": ""}],
        "new_series_candidates": [],
        "summary": "Two new Cadem releases.",
    }


# --------------------------------------------------------------------------- in-container checker


def test_checker_accepts_good_result(good_result, chile_brief):
    schema = result_json_schema()
    assert container_check.schema_errors(good_result, schema, schema) == []
    errors, warnings = container_check.brief_checks(good_result, chile_brief)
    assert errors == [] and warnings == []


def test_checker_finds_problems(good_result, chile_brief):
    bad = copy.deepcopy(good_result)
    bad["observations"][0]["confidence"] = "certain"
    bad["observations"][0]["extra"] = 1
    bad["observations"][1]["fieldwork_end"] = "2026-13-01"
    bad["observations"].append(_obs(series="NEW", fieldwork_end="2027-01-10"))
    bad["coverage"] = []
    schema = result_json_schema()
    errs = container_check.schema_errors(bad, schema, schema)
    assert any("confidence" in e for e in errs)
    assert any("unknown field 'extra'" in e for e in errs)
    assert any("2026-13-01" in e for e in errs)
    errors, _ = container_check.brief_checks(bad, chile_brief)
    assert any("no entry for series 'CADEM'" in e for e in errors)
    assert any("not in the brief" in e for e in errors)


def test_checker_cli(tmp_path, good_result, chile_brief, capsys):
    paths = {}
    for name, obj in (("result", good_result), ("brief", chile_brief), ("schema", result_json_schema())):
        paths[name] = tmp_path / f"{name}.json"
        paths[name].write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    assert container_check.main(["x", str(paths["result"]), str(paths["brief"]), str(paths["schema"])]) == 0
    assert "0 errors" in capsys.readouterr().out
    paths["result"].write_text("{not json", encoding="utf-8")
    assert container_check.main(["x", str(paths["result"]), str(paths["brief"])]) == 1


def test_checker_uses_only_the_standard_library():
    import ast
    import sys

    tree = ast.parse(open(container_check.__file__, encoding="utf-8").read())
    modules = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    modules |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert modules - {"__future__"} <= set(sys.stdlib_module_names)


# --------------------------------------------------------------------------- host-side validation


def test_validation_statuses(good_result, chile_brief, master):
    existing = catalog.existing_marginals(master)
    result = copy.deepcopy(good_result)
    result["observations"] += [
        _obs(fieldwork_end="2026-12-20", fieldwork_start="2026-12-18"),  # after as_of
        _obs(fieldwork_start="2026-10-14", fieldwork_end="2026-10-15", positive=31, negative=59,  # already in Master (row of 10/15)
             evidence_quote="aprobación 31%, desaprobación 59%"),
        _obs(fieldwork_start="2026-12-01", fieldwork_end="2026-12-03", positive=40, negative=None,
             evidence_quote="Aprueba: 40", from_image=True, confidence="medium"),
        {"country_key": "Chile", "series": "CADEM"},  # schema failure
    ]
    rep = validate_country(result, chile_brief, existing, session_id="sesn_test")
    status = [c.status for c in rep.observations]
    assert status[:2] == ["accept", "accept"]
    assert status[2] == "reject" and any(f.startswith("future_date") for f in rep.observations[2].flags)
    assert status[3] == "reject" and any(f.startswith("duplicate_of_master_row") for f in rep.observations[3].flags)
    assert status[4] == "review"
    flags = " ".join(rep.observations[4].flags)
    assert "missing_negative" in flags and "read_from_image" in flags and "medium_confidence" in flags
    assert status[5] == "reject" and rep.observations[5].flags[0].startswith("schema")
    assert rep.problems == []


def test_validation_flags_missing_coverage(good_result, chile_brief, master):
    result = dict(good_result, coverage=[])
    rep = validate_country(result, chile_brief, catalog.existing_marginals(master))
    assert any("no coverage entry" in p for p in rep.problems)


def test_staging_export(tmp_path, good_result, chile_brief, master):
    rep = validate_country(good_result, chile_brief, catalog.existing_marginals(master), session_id="sesn_test")
    paths = write_staging([rep], tmp_path, run_costs={"Chile": "3.10 USD"})
    with open(paths["master_rows"], encoding="utf-8") as fh:
        rows = list(csv.reader(fh))
    assert rows[0] == MASTER_HEADER
    assert rows[1] == ["CADEM", "11/6/2026", "702", "41", "", "52", "", "",
                       "https://www.cadem.cl/encuestas/plaza-publica-150/", "Chile"]
    assert len(rows) == 3
    assert "3.10 USD" in paths["summary"].read_text(encoding="utf-8")
    with open(paths["review"], encoding="utf-8") as fh:
        review = list(csv.reader(fh))
    assert all(len(r) == len(review[0]) for r in review)
