import datetime as dt
import json

from eap_agents import plan
from eap_agents.environment import render_environment

from .conftest import AS_OF


def test_decisions(by_key):
    opts = plan.PlanOptions(as_of=AS_OF)
    d = {k: plan.decide(r, opts) for k, r in by_key.items()}
    assert d[("Chile", "CADEM")].due
    assert d[("Chile", "CADEM")].search_from == dt.date(2026, 10, 16)
    assert d[("France_PM", "IFOP")].due
    assert not d[("France_Pres", "IFOP")].due and d[("France_Pres", "IFOP")].in_scope
    assert d[("France_Pres", "IFOP")].reason.startswith("not due")
    assert d[("Chile", "ACTIVA")].reason.startswith("dormant")
    assert d[("Chile", "GWP")].reason.startswith("manual")
    assert d[("Elon Musk", "X")].reason.startswith("excluded")
    assert plan.decide(by_key[("Chile", "GWP")], plan.PlanOptions(as_of=AS_OF, include_licensed=True)).due


def test_max_window_caps_search(by_key):
    opts = plan.PlanOptions(as_of=AS_OF, max_window_days=30)
    assert plan.decide(by_key[("Chile", "CADEM")], opts).search_from == AS_OF - dt.timedelta(days=30)


def test_briefs(records, tmp_path):
    briefs, decisions = plan.build_briefs(records, plan.PlanOptions(as_of=AS_OF))
    by_country = {b["country"]: b for b in briefs}
    assert set(by_country) == {"Chile", "France"}
    france = by_country["France"]
    assert [s["country_key"] for s in france["series"]] == ["France_PM"]
    assert france["offices"]["France_Pres"].startswith("President")
    assert [k["country_key"] for k in france["known_series_not_requested"]] == ["France_Pres"]
    chile = by_country["Chile"]
    s = chile["series"][0]
    assert s["coding"]["reports_negative"] is True
    assert len(s["recent_marginals"]) == 4
    paths = plan.write_plan(briefs, decisions, tmp_path)
    assert sorted(p.name for p in paths) == ["chile.json", "france.json"]
    assert json.loads(paths[0].read_text(encoding="utf-8"))["as_of"] == AS_OF.isoformat()
    assert (tmp_path / "plan.csv").read_text(encoding="utf-8").count("\n") == len(decisions) + 1


def test_hosts(records):
    hosts = plan.collect_hosts(records, AS_OF, extra=("es.wikipedia.org",))
    assert "cadem.cl" in hosts and "*.cadem.cl" in hosts
    assert "ifop.com" in hosts and "*.ifop.com" in hosts
    assert "wikipedia.org" in hosts
    assert not any("google" in h for h in hosts)  # internal files are never allowlisted
    assert not any("example.com" in h for h in hosts)  # excluded series contribute nothing
    assert plan.collect_hosts(records, AS_OF, top=1) in (["*.cadem.cl", "cadem.cl"], ["*.ifop.com", "ifop.com"])


def test_shared_hosting_is_never_wildcarded():
    assert plan._allow_unit("bucket.s3.amazonaws.com") == "bucket.s3.amazonaws.com"
    assert plan._allow_unit("www.cadem.cl") == "cadem.cl"


def test_environment_yaml():
    text = render_environment(["*.cadem.cl", "cadem.cl"], generated_on=AS_OF)
    assert "type: limited" in text and '- "*.cadem.cl"' in text
    assert "type: unrestricted" in render_environment([], unrestricted=True)
