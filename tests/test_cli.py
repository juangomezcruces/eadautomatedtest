import json

from eap_agents.cli import main

from .conftest import AS_OF


def test_plan_hosts_dry_run_and_validate(data_dir, tmp_path, capsys):
    plan_dir = tmp_path / "run"
    assert main(["plan", "--data", str(data_dir), "--out", str(plan_dir), "--as-of", AS_OF.isoformat()]) == 0
    assert (plan_dir / "briefs" / "chile.json").exists() and (plan_dir / "result.schema.json").exists()

    env = tmp_path / "environment.yaml"
    assert main(["hosts", "--data", str(data_dir), "--out", str(env), "--as-of", AS_OF.isoformat()]) == 0
    assert '"cadem.cl"' in env.read_text(encoding="utf-8")

    assert main(["run", "--plan", str(plan_dir), "--dry-run", "--country", "Chile"]) == 0
    assert "Chile: 1 series, budget $2.75" in capsys.readouterr().out

    sess = plan_dir / "sessions" / "chile"
    sess.mkdir(parents=True)
    (sess / "session.json").write_text(json.dumps({"session_id": "sesn_1", "list_cost": "1.00 USD"}), encoding="utf-8")
    (sess / "result.json").write_text(json.dumps({
        "country": "Chile", "as_of": AS_OF.isoformat(), "observations": [], "summary": "Nothing new.",
        "coverage": [{"country_key": "Chile", "series": "CADEM", "status": "no_new_release",
                      "checked_urls": ["https://www.cadem.cl/encuestas/"], "notes": "latest is October"}],
    }), encoding="utf-8")
    assert main(["validate", "--plan", str(plan_dir), "--data", str(data_dir)]) == 0
    coverage = (plan_dir / "staging" / "coverage.csv").read_text(encoding="utf-8")
    assert "no_new_release" in coverage
