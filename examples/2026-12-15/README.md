# Plan for 15 December 2026, with a six-country test run

The plan made by `eap-agents plan --data data/ --out examples/2026-12-15 --as-of 2026-12-15`, and the output of `eap-agents collect` (the free rules
collector, no AI) for Bulgaria, Chile, Japan, Russia, South Korea and Ukraine, followed by
`eap-agents validate`. 47 series were due; the collector read 43
values, every one marked for review, and each was checked by hand against its source.

- `plan.csv`: every known series with whether it is due and why (408 due across 65 countries).
- `briefs/<country>.json`: what each country's collector is asked for: the due series with their
  question, coding, recent values and past sources, and the series not requested with the reason.
  Licensed and microdata series appear only by name and date, never with values.
- `result.schema.json`: the format of `result.json`.
- `sessions/<country>/result.json`: the values and the coverage of every series, in the format the
  agents and the `/eap-collect` skill use.
- `sessions/<country>/result.md`: the same as a note for a research assistant.
- `sessions/<country>/leads.csv`: pages that looked relevant but gave no value the rules trust.
- `staging/review.csv`: the 43 values with their flags, quotes and sources; `coverage.csv`, the status
  of each series; `summary.md`, the counts per country.
- `collect.log`: what the collector printed.

The dataset snapshot the plan was made from is not included.
