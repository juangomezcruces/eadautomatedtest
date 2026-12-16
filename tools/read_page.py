"""Read one page as the free collector would for a series, and say what it reads there.

    python tools/read_page.py --plan runs/2026-12-15 --country Chile --series CADEM --url https://...

Useful to see why a page gave no value, or a wrong one: each line that has a rating is listed with the
figures read and whether the rules accept them as being about the leader.
"""

from __future__ import annotations

import datetime as dt

from _common import collect, leaders, parser, setup
from eap_agents import extract


def main() -> None:
    p = parser(__doc__.splitlines()[0])
    p.add_argument("--url", required=True)
    args = p.parse_args()
    brief, series, fetcher, info, opts = setup(args)
    as_of = dt.date.fromisoformat(brief["as_of"])
    since = dt.date.fromisoformat(series["search_from"])
    people = collect.office_leaders(info or {}, series.get("office", "executive"), since, as_of)
    aliases = leaders.all_names(info or {})
    tokens = list(dict.fromkeys(t for n in people for a in aliases.get(n, [n]) for t in leaders.name_tokens(a)))
    families = extract.families_for(series.get("question_type"), series.get("question_wording"))
    own_names = collect.pollster_names(series, opts.search_names)
    others = [collect.headline_patterns(collect.pollster_names(s, opts.search_names)) for s in brief["series"]
              if s["series"] != series["series"] and not set(collect.pollster_names(s, opts.search_names)) & set(own_names)]

    page = fetcher.get(args.url)
    print(f"{page.status} {page.error or ''} | {page.title[:80]} | published {page.published}")
    print(f"leaders: {people}  name tokens: {tokens}  rating families: {sorted(families)}")
    for line in collect._own_lines(page, args.url):
        for r in extract.read_values(line, families):
            ok = extract.about_leader(line, r, tokens, office=series.get("office"))
            print(f"  {'ACCEPT' if ok else 'refuse'} {r.positive}/{r.negative} | {line[:160]}")
    out = []
    collect._candidates_from_page(page, args.url, as_of, True, "", people, aliases, tokens, [], families,
                                  series.get("office"), out, pollster=collect.headline_patterns(own_names),
                                  other_pollsters=others)
    print("page result:", [(c.positive, c.negative, c.neutral) for c in out] or "nothing")


if __name__ == "__main__":
    main()
