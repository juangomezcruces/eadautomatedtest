# Test run: six countries, 15 December 2026 plan

Output of `eap-agents collect` (the free rules collector, no AI) for Bulgaria, Chile, Japan, Russia,
South Korea and Ukraine, followed by `eap-agents validate`. 47 series were due; the collector read 43
values, every one marked for review, and each was checked by hand against its source.

- `sessions/<country>/result.json`: the values and the coverage of every series, in the format the
  agents and the `/eap-collect` skill use.
- `sessions/<country>/result.md`: the same as a note for a research assistant.
- `sessions/<country>/leads.csv`: pages that looked relevant but gave no value the rules trust.
- `staging/review.csv`: the 43 values with their flags, quotes and sources; `coverage.csv`, the status
  of each series; `summary.md`, the counts per country.
- `collect.log`: what the collector printed.

The plan, the briefs and the dataset snapshot the run started from are not included.
