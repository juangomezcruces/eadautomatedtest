"""eap-agents: plan, run and check automated collection for the Executive Approval Project.

    eap-agents snapshot --data data/                       # copy the Master and registry sheets to CSV
    eap-agents plan     --data data/ --out runs/2026-12    # which series are due; one brief per country
    eap-agents hosts    --data data/                       # network allowlist for the agents' environment
    eap-agents collect  --plan runs/2026-12                # free: rules, no AI (pollster and news sites)
    eap-agents validate --plan runs/2026-12 --data data/   # check results, write rows for the Master sheet

  Optional, paid (Claude Managed Agents):
    eap-agents run      --plan runs/2026-12 --dry-run      # what would run, with budgets
    eap-agents run      --plan runs/2026-12 --country Chile
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import sys
from pathlib import Path

from . import catalog as catalog_mod
from . import plan as plan_mod
from . import sources
from .environment import write_environment
from .normalize import slug
from .schema import write_schema

DEFAULT_ENV_FILE = Path("agents/eap-country-collector/environment.yaml")


def _load(data: Path):
    master_path, registry_path = data / "master.csv", data / "series.csv"
    for p in (master_path, registry_path):
        if not p.exists():
            sys.exit(f"{p} not found: run `eap-agents snapshot --data {data}` first")
    master = sources.load_master_csv(master_path)
    registry = sources.load_registry_csv(registry_path)
    return master, registry


def _date(text: str | None) -> dt.date:
    return dt.date.fromisoformat(text) if text else dt.date.today()


# --------------------------------------------------------------------------- commands


def cmd_snapshot(args) -> int:
    data = Path(args.data)
    data.mkdir(parents=True, exist_ok=True)
    print("Downloading the Master sheet in chunks...")
    master = sources.fetch_master(chunk=args.chunk)
    sources.write_master_csv(master, data / "master.csv")
    print(f"  {len(master)} rows -> {data / 'master.csv'}")
    registry = sources.fetch_registry()
    sources.write_registry_csv(registry, data / "series.csv")
    print(f"  {len(registry)} series -> {data / 'series.csv'}")
    (data / "snapshot.json").write_text(json.dumps({
        "taken_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "master_rows": len(master), "registry_rows": len(registry),
        "master_last_row": max((r.row for r in master), default=0),
    }, indent=2), encoding="utf-8")
    return 0


def cmd_catalog(args) -> int:
    master, registry = _load(Path(args.data))
    records = catalog_mod.build_catalog(master, registry)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    rows = [r.to_row() for r in records]
    with open(out, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    as_of = _date(args.as_of)
    modes: dict[str, int] = {}
    for r in records:
        if r.is_active(as_of, args.active_days):
            modes[r.collection_mode] = modes.get(r.collection_mode, 0) + 1
    print(f"{len(records)} series -> {out}")
    print(f"active in the last {args.active_days} days, by collection mode: {modes}")
    return 0


def cmd_plan(args) -> int:
    master, registry = _load(Path(args.data))
    records = catalog_mod.build_catalog(master, registry)
    opts = plan_mod.PlanOptions(
        as_of=_date(args.as_of), active_days=args.active_days, max_window_days=args.max_window_days,
        countries=tuple(args.country or ()), include_licensed=args.include_licensed,
        include_microdata=args.include_microdata,
    )
    briefs, decisions = plan_mod.build_briefs(records, opts)
    out = Path(args.out)
    plan_mod.write_plan(briefs, decisions, out)
    write_schema(out / "result.schema.json")
    n_series = sum(len(b["series"]) for b in briefs)
    print(f"{len(briefs)} countries, {n_series} series due as of {opts.as_of} -> {out / 'briefs'}")
    for b in sorted(briefs, key=lambda b: -len(b["series"]))[: args.show]:
        print(f"  {b['country']}: {len(b['series'])} series")
    print(f"Every decision, with its reason: {out / 'plan.csv'}")
    return 0


def cmd_hosts(args) -> int:
    master, registry = _load(Path(args.data))
    records = catalog_mod.build_catalog(master, registry)
    hosts = plan_mod.collect_hosts(records, _date(args.as_of), years=args.years, top=args.top,
                                   extra=tuple(args.extra or ()))
    path = write_environment(args.out, hosts, unrestricted=args.unrestricted)
    if args.unrestricted:
        print(f"Wrote {path} with UNRESTRICTED networking: the sandbox can reach any public host.")
    else:
        print(f"Wrote {path}: limited networking, {len(hosts)} allowed host entries.")
    print("Review it, then: ant apply --dry-run -v agents/eap-country-collector/agent.md agents/eap-country-collector/environment.yaml")
    return 0


def _brief_paths(plan_dir: Path, countries: list[str] | None) -> list[Path]:
    paths = sorted((plan_dir / "briefs").glob("*.json"))
    if countries:
        wanted = {slug(c) for c in countries}
        paths = [p for p in paths if p.stem in wanted]
        missing = wanted - {p.stem for p in paths}
        if missing:
            sys.exit(f"no brief for: {', '.join(sorted(missing))} (see {plan_dir / 'plan.csv'})")
    return paths


def cmd_run(args) -> int:
    try:
        from . import runner
    except ImportError:
        sys.exit("`eap-agents run` uses Claude Managed Agents (paid): pip install 'eap-agents[managed]'. "
                 "For the free path use `eap-agents collect` and the /eap-collect skill in Claude Code.")

    plan_dir = Path(args.plan)
    paths = _brief_paths(plan_dir, args.country)
    if not paths:
        sys.exit(f"no briefs in {plan_dir / 'briefs'}")
    opts = runner.RunOptions(
        budget_usd=args.budget_usd, budget_cap_usd=args.budget_cap_usd, max_iterations=args.max_iterations,
        deadline_minutes=args.deadline_minutes, async_tools=not args.no_async_tools, verbose=args.verbose,
    )
    total = 0
    print(f"{len(paths)} sessions, {args.parallel} at a time:")
    for p in paths:
        brief = json.loads(p.read_text(encoding="utf-8"))
        cents = opts.budget_cents(len(brief["series"]))
        total += cents
        print(f"  {brief['country']}: {len(brief['series'])} series, budget ${cents / 100:.2f}")
    print(f"Budget cap across all sessions: ${total / 100:.2f} (a ceiling at list prices, not an estimate)")
    if args.dry_run:
        return 0
    ids = runner.load_agent_ids(
        args.lock, agent_id=args.agent_id or os.environ.get("EAP_AGENT_ID"),
        environment_id=args.environment_id or os.environ.get("EAP_ENVIRONMENT_ID"), agent_version=args.agent_version,
    )
    out = plan_dir / "sessions"
    results = runner.run_briefs(paths, out, ids, opts, parallel=args.parallel)
    with open(plan_dir / "sessions.csv", "a", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        if fh.tell() == 0:
            w.writerow(["country", "session_id", "status", "stop_reason", "list_cost", "budget_cents", "grader",
                        "files", "errors", "trace_url", "started_at", "finished_at"])
        for r in results:
            w.writerow([r.country, r.session_id or "", r.status, r.stop_reason or "", r.list_cost or "",
                        r.budget_cents or "", r.outcome_results[-1]["result"] if r.outcome_results else "",
                        len(r.files), " | ".join(r.errors), r.trace_url or "", r.started_at or "", r.finished_at or ""])
    bad = [r for r in results if r.status not in ("completed", "deadline", "budget_reached")]
    print(f"Done: {len(results) - len(bad)} of {len(results)} sessions produced a result. Log: {plan_dir / 'sessions.csv'}")
    return 1 if bad else 0


def cmd_collect(args) -> int:
    from . import collect, leaders
    from .web import Fetcher

    plan_dir = Path(args.plan)
    paths = _brief_paths(plan_dir, args.country)
    if not paths:
        sys.exit(f"no briefs in {plan_dir / 'briefs'}")
    briefs = [json.loads(p.read_text(encoding="utf-8")) for p in paths]
    data = Path(args.data)
    info = leaders.load_or_fetch([b["country"] for b in briefs], data / "leaders.json")
    if not info:
        print("Could not reach Wikidata for leader names; continuing without them (fewer values will be read).")
    fetcher = Fetcher(delay=args.delay, cache_dir=data / "cache", respect_robots=True)
    opts = collect.CollectOptions(max_pages_per_series=args.max_pages, max_sites_per_series=args.max_sites,
                                  search_names=collect.load_search_names(args.search_names))
    out = plan_dir / "sessions"
    for b in briefs:
        if (out / slug(b["country"]) / "result.json").exists() and not args.overwrite:
            print(f"{b['country']}: result.json exists, skipped (--overwrite to redo)")
            continue
        print(f"{b['country']} ({len(b['series'])} series)")
        before = fetcher.requests_made
        result, leads = collect.collect_country(b, fetcher, info.get(b["country"]), opts)
        dest = collect.write_country(result, leads, b, out, fetcher.requests_made - before)
        print(f"  -> {dest / 'result.json'}")
    print(f"Done, {fetcher.requests_made} web requests. Next: eap-agents validate --plan {plan_dir} --data {data}")
    return 0


def cmd_validate(args) -> int:
    from .export import write_staging
    from .validate import validate_country

    plan_dir = Path(args.plan)
    master, _ = _load(Path(args.data))
    existing = catalog_mod.existing_marginals(master)
    reports, costs = [], {}
    for brief_path in _brief_paths(plan_dir, args.country):
        sess_dir = plan_dir / "sessions" / brief_path.stem
        result_path = sess_dir / "result.json"
        if not result_path.exists():
            continue
        brief = json.loads(brief_path.read_text(encoding="utf-8"))
        meta = json.loads((sess_dir / "session.json").read_text(encoding="utf-8")) if (sess_dir / "session.json").exists() else {}
        try:
            result = json.loads(result_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            print(f"{brief['country']}: result.json is not valid JSON ({exc}); skipped")
            continue
        rep = validate_country(result, brief, existing, date_rule=args.date_rule, session_id=meta.get("session_id"),
                               jump_threshold=args.jump_threshold)
        reports.append(rep)
        if meta.get("list_cost"):
            costs[rep.country] = meta["list_cost"]
    if not reports:
        sys.exit(f"no result.json files under {plan_dir / 'sessions'}: run `eap-agents run` first")
    paths = write_staging(reports, plan_dir / "staging", include_review=args.include_review, run_costs=costs)
    counts = {s: sum(c.status == s for r in reports for c in r.observations) for s in ("accept", "review", "reject")}
    print(f"{len(reports)} countries: {counts['accept']} accepted, {counts['review']} to review, {counts['reject']} rejected")
    for name, p in paths.items():
        print(f"  {name}: {p}")
    return 0


# --------------------------------------------------------------------------- parser


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="eap-agents", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("snapshot", help="copy the Master sheet and the series registry to CSV")
    s.add_argument("--data", default="data")
    s.add_argument("--chunk", type=int, default=20000)
    s.set_defaults(func=cmd_snapshot)

    s = sub.add_parser("catalog", help="one row per series with its history and collection mode")
    s.add_argument("--data", default="data")
    s.add_argument("--out", default="runs/catalog.csv")
    s.add_argument("--as-of")
    s.add_argument("--active-days", type=int, default=730)
    s.set_defaults(func=cmd_catalog)

    s = sub.add_parser("plan", help="decide which series are due and write one brief per country")
    s.add_argument("--data", default="data")
    s.add_argument("--out", required=True)
    s.add_argument("--as-of", help="YYYY-MM-DD; default today")
    s.add_argument("--country", action="append", help="limit to a country (repeatable)")
    s.add_argument("--active-days", type=int, default=730, help="skip series with no marginal in this many days")
    s.add_argument("--max-window-days", type=int, help="search at most this many days back")
    s.add_argument("--include-licensed", action="store_true", help="also plan licensed series (Gallup World Poll)")
    s.add_argument("--include-microdata", action="store_true", help="also plan series computed from microdata")
    s.add_argument("--show", type=int, default=10)
    s.set_defaults(func=cmd_plan)

    s = sub.add_parser("hosts", help="write the environment file with the network allowlist")
    s.add_argument("--data", default="data")
    s.add_argument("--out", default=str(DEFAULT_ENV_FILE))
    s.add_argument("--as-of")
    s.add_argument("--years", type=int, default=2, help="domains used by series in this many years")
    s.add_argument("--top", type=int, help="keep only the N most used domains")
    s.add_argument("--extra", action="append", help="another domain to allow (repeatable)")
    s.add_argument("--unrestricted", action="store_true",
                   help="unrestricted networking instead of the allowlist (the sandbox can reach any host)")
    s.set_defaults(func=cmd_hosts)

    s = sub.add_parser("collect", help="free collection with rules (no AI) from the sites each series was found on")
    s.add_argument("--plan", required=True)
    s.add_argument("--data", default="data", help="where leaders.json and the web cache are kept")
    s.add_argument("--country", action="append")
    s.add_argument("--delay", type=float, default=2.0, help="seconds between requests to the same host")
    s.add_argument("--max-pages", type=int, default=0,
                   help="pages to read per series (default: about two per release expected, 6 to 40)")
    s.add_argument("--max-sites", type=int, default=3, help="sites (pollster's own first) to read per series")
    s.add_argument("--search-names", default="search_names.csv",
                   help="CSV of other names a pollster goes by (country_key, series, search_names)")
    s.add_argument("--overwrite", action="store_true", help="redo countries that already have a result.json")
    s.set_defaults(func=cmd_collect)

    s = sub.add_parser("run", help="paid: run one Claude Managed Agents session per country brief")
    s.add_argument("--plan", required=True)
    s.add_argument("--country", action="append")
    s.add_argument("--parallel", type=int, default=3)
    s.add_argument("--budget-usd", type=float, help="flat budget per session (default: $2 + $0.75 per series)")
    s.add_argument("--budget-cap-usd", type=float, default=40.0)
    s.add_argument("--max-iterations", type=int, default=3, help="grader rounds per session")
    s.add_argument("--deadline-minutes", type=float, default=180.0)
    s.add_argument("--no-async-tools", action="store_true")
    s.add_argument("--lock", default="claude-lock.json")
    s.add_argument("--agent-id")
    s.add_argument("--agent-version", type=int)
    s.add_argument("--environment-id")
    s.add_argument("--dry-run", action="store_true", help="list sessions and budgets; call nothing")
    s.add_argument("--verbose", action="store_true")
    s.set_defaults(func=cmd_run)

    s = sub.add_parser("validate", help="check results and write staging CSVs for the Master sheet")
    s.add_argument("--plan", required=True)
    s.add_argument("--data", default="data")
    s.add_argument("--country", action="append")
    s.add_argument("--date-rule", choices=["end", "midpoint"], default="end",
                   help="which fieldwork day becomes the marginal's date")
    s.add_argument("--jump-threshold", type=float, default=15.0)
    s.add_argument("--include-review", action="store_true", help="also put rows flagged for review in master_rows.csv")
    s.set_defaults(func=cmd_validate)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
