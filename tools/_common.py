"""Shared set-up for the debugging tools: a plan's brief, the cached fetcher, leaders, options."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from eap_agents import collect, leaders
from eap_agents.normalize import slug
from eap_agents.web import Fetcher

ROOT = Path(__file__).resolve().parent.parent


def parser(description: str) -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=description)
    p.add_argument("--plan", required=True, help="plan folder made by `eap-agents plan`, e.g. runs/2026-12-15")
    p.add_argument("--data", default="data", help="data folder (page cache, leaders.json); default: data")
    p.add_argument("--search-names", default=str(ROOT / "search_names.csv"))
    p.add_argument("--country", required=True, help="country name as in the plan, e.g. Japan")
    p.add_argument("--series", required=True, help="series code, e.g. YOMIURI")
    return p


def setup(args):
    """(brief, series, fetcher, leader info, options) for one series of a plan."""
    brief = json.loads((Path(args.plan) / "briefs" / f"{slug(args.country)}.json").read_text(encoding="utf-8"))
    series = next((s for s in brief["series"] if s["series"] == args.series), None)
    if series is None:
        raise SystemExit(f"{args.series} is not due in {args.country}'s brief: "
                         + ", ".join(s["series"] for s in brief["series"]))
    fetcher = Fetcher(cache_dir=Path(args.data) / "cache")
    info = leaders.load_or_fetch([brief["country"]], Path(args.data) / "leaders.json").get(brief["country"])
    opts = collect.CollectOptions(search_names=collect.load_search_names(args.search_names))
    return brief, series, fetcher, info, opts
