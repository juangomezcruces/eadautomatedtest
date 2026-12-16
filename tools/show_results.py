"""Print the values a collection run wrote, country by country, with the quote each was read from.

    python tools/show_results.py runs/2026-12-15
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def main() -> None:
    plan = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
    for path in sorted(plan.glob("sessions/*/result.json")):
        result = json.loads(path.read_text(encoding="utf-8"))
        print(f"== {result['country']}: {result.get('summary', '')}")
        for o in result["observations"]:
            print(f"  {o['series']:<18} {o['publication_date']} {o['positive']}/{o['negative']}  {o['source_url']}")
            print(f"      {(o.get('evidence_quote') or '')[:180]}")


if __name__ == "__main__":
    main()
