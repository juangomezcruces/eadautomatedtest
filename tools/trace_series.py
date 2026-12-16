"""Run the free collector on one series and print every page it opens, with what it found.

    python tools/trace_series.py --plan runs/2026-12-15 --country Japan --series YOMIURI

Pages come from the cache in `--data` when they are there (20 hours), so a second trace is quick.
"""

from __future__ import annotations

from _common import collect, parser, setup


def main() -> None:
    args = parser(__doc__.splitlines()[0]).parse_args()
    brief, series, fetcher, info, opts = setup(args)
    get = fetcher.get

    def logged(url):
        page = get(url)
        print(f"GET {page.status} {url[:140]} | {(page.title or page.error or '')[:60]}")
        return page

    fetcher.get = logged
    result, leads = collect.collect_country(dict(brief, series=[series]), fetcher, info, opts)
    for o in result["observations"]:
        print(f"VALUE {o['publication_date']} {o['positive']}/{o['negative']} {o['source_url']}")
        print(f"      {o['evidence_quote'][:200]}")
    for lead in leads:
        print(f"LEAD  {lead['date']} {lead['url']} | {lead['title'][:80]}")
    for c in result["coverage"]:
        print(f"{c['status']}: {c.get('notes') or ''}")


if __name__ == "__main__":
    main()
