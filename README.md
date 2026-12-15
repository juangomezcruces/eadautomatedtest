# EAP approval agents

Agents that collect new approval and disapproval ratings of heads of state and government for the
Executive Approval Project (EAP), starting from the project's own data.

The project's internal dataset says which series exist (pollster + question), where each was found
before and how it is coded. This tool turns that into one brief per country listing the series that
are due for an update, runs one agent session per country to find the new releases on the web, checks
what comes back against the existing data, and writes rows in the Master sheet's column order for a
research assistant to review and paste.

```
 Master sheet + series registry          (Google Sheets, read through the public site's endpoint)
          │  eap-agents snapshot
          ▼
 data/master.csv, data/series.csv
          │  eap-agents plan                 which series are due, one brief per country
          ▼
 runs/<date>/briefs/<country>.json
          │  eap-agents run                  one Claude Managed Agents session per country
          ▼
 ┌──────────────────────────── session ────────────────────────────┐
 │ EAP country collector (Claude Opus 5.5)                          │
 │   reads the brief, finds releases, checks every number           │
 │   > 6 series: a workflow run, one Poll extractor per pollster    │
 │              (Claude Sonnet 5.5), then verifies their extracts   │
 │   writes result.json + result.md, runs check_result.py           │
 │ grader: scores result.json against the rubric, up to 3 rounds   │
 └──────────────────────────────────────────────────────────────────┘
          │  downloads result.json, result.md, events.jsonl
          ▼
 runs/<date>/sessions/<country>/
          │  eap-agents validate             duplicates, dates, coding, evidence
          ▼
 runs/<date>/staging/master_rows.csv  review.csv  coverage.csv  new_series_candidates.csv  summary.md
```

The agents run on **Claude Managed Agents** (beta): Anthropic runs the agent loop and a sandbox per
session, so there is no server to host. Sessions are billed for runtime on top of tokens, and their
history is kept until you delete it.

## What gets collected

`eap-agents plan` reads every series in the Master sheet and decides, for each one:

| Decision | Rule (in `src/eap_agents/config.py` and `plan.py`) |
|---|---|
| excluded | country keys that are not a national executive: Elon Musk, US states, cities, party ratings, `Turkey_TRUST`, East/West Germany, `israel-bibi` (non-standard key, to confirm) |
| manual | Gallup World Poll (licensed, from Gallup Analytics); Afrobarometer, Latinobarómetro, LAPOP, ESS, CSES, WVS and other microdata programs (computed from released waves). `--include-licensed` / `--include-microdata` plan them anyway |
| dormant | no marginal in the last 730 days (`--active-days`) |
| not due | fewer than max(21 days, 60% of the series' usual interval) since its last marginal |
| due | everything else; the agent searches from the day after the last marginal (`--max-window-days` caps that) |

Every decision and its reason is written to `runs/<date>/plan.csv`.

A brief (`briefs/<country>.json`) gives the agent, per due series: the pollster, question type and
wording from the registry, `search_from`, the last four marginals with their sources, how the series is
coded (whether it usually has disapproval and a middle category), the typical interval between releases
and the URLs and domains where it was found. It also lists the country's other known series, so the
agent does not report them as new. Sources stored as internal Drive files appear as `(internal file)`.

On the snapshot taken for this work (15 December 2026): 2,218 series, of which 711 had a marginal in the
last two years (422 collectable by agents, 236 licensed, 41 excluded, 12 microdata). The plan for that
date has 408 series due across 65 countries; the largest briefs are the United States (42), Brazil (31),
Argentina (30), Mexico (19), Colombia and France (18 each).

## Setup

```sh
cd eap-approval-agents
python -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
ant auth login        # or set ANTHROPIC_API_KEY
```

If Claude Code warns that its own `/login` is expiring or has ended, run `/login` before going on;
otherwise Claude Code can switch to this sign-in and bill the conversation to the Console organization.

The agent definitions are files, synced with the `ant` CLI (version 2.18.0 or later):

```
agents/eap-country-collector/agent.md          coordinator: frontmatter = config, body = system prompt
agents/eap-country-collector/environment.yaml  sandbox and network allowlist (generated)
agents/eap-poll-extractor/agent.md             worker, referenced by the coordinator
```

```sh
ant apply --dry-run -v agents/eap-country-collector/agent.md agents/eap-country-collector/environment.yaml
ant apply agents/eap-country-collector/agent.md agents/eap-country-collector/environment.yaml
```

The first command shows what would be created; the second asks for confirmation before creating the two
agents and the environment, and writes their IDs to `claude-lock.json`. Commit that file, and run
`ant apply` again after editing an agent file (each edit makes a new agent version).

### Network access: limited (default) or unrestricted

`environment.yaml` uses **limited** networking: the sandbox and the agents' web search and fetch reach
only the hosts listed, which `eap-agents hosts` builds from the domains of the Master sheet's own source
URLs over the last two years (about 450 domains, each allowed with its subdomains; shared hosting such as
S3 or Blogspot is allowed host by host). This keeps the agents on the kinds of sites EAP data has come
from, but a release published only on a site outside the list is invisible to them: search results from
it are dropped and fetching it fails. Regenerate the list when sources change:

```sh
eap-agents hosts --data data/ --as-of 2026-12-15        # --top N keeps the N most used domains
```

The alternative is **unrestricted** networking (`eap-agents hosts --unrestricted`): the agents can then
read any public site, which helps find releases reported in outlets the project has not used before,
but the whole sandbox gets full outbound access, not only the web tools. The sessions hold no secrets and
only public data, so the risk is mostly that a page the agent reads tries to steer it; the prompts tell
the agents to treat web content as data, and every number is checked afterwards. This is your call;
the default stays limited.

## Running a collection

```sh
eap-agents snapshot --data data/                                   # ~82,000 rows, a minute or two
eap-agents plan --data data/ --out runs/2026-12 --as-of 2026-12-15
eap-agents run --plan runs/2026-12 --dry-run                       # sessions and budgets, no API calls
eap-agents run --plan runs/2026-12 --country Chile --country Peru  # try a few countries first
eap-agents run --plan runs/2026-12 --parallel 3                    # the rest
eap-agents validate --plan runs/2026-12 --data data/
```

Each session prints a link to its trace in the Claude Console. `runs/<date>/sessions/<country>/` holds
`result.json`, `result.md` (the agent's notes for the reviewer), `events.jsonl` (every event) and
`session.json` (status, grader verdicts, cost). `runs/<date>/sessions.csv` logs every session.

**Cost.** Every session has a hard budget at list prices: $2 plus $0.75 per series, capped at $40
(`--budget-usd` sets a flat amount). For the 15 December plan that is a ceiling of $436 for all 65
countries; real spend is usually lower. A session that reaches its budget stops and still returns what it
has written. The coordinator gets 180 minutes (`--deadline-minutes`), then is asked to write up what it
has, and is interrupted 20 minutes later. Start with a few countries and read their `result.md` and costs
before running everything.

**Dynamic workflows are on.** When a brief has more than six series, the coordinator starts a workflow
run: one Poll extractor per pollster works in parallel in the background, and the coordinator then
checks every extracted number against its source before merging. Every agent in a run uses tokens, which
is why each session has a budget. To turn workflows off, set `workflows: {type: disabled}` under
`multiagent` in `agents/eap-country-collector/agent.md` and run `ant apply` again; the coordinator will
then delegate to extractors one by one, or do the work itself.

**Unattended approvals.** The agents' tools run under the `auto` permission policy: the server runs calls
it judges safe and denies risky ones. A call it cannot judge waits for the client, and `eap-agents run`
answers it with a fixed rule: reading, searching and fetching are allowed, writing only under
`/mnt/session/outputs/` and `/workspace/`, and the only shell command allowed is the result checker.

## Reviewing the output

`eap-agents validate` checks every observation against the brief and the full Master history, and sorts
it into `accept`, `review` or `reject`:

- **reject**: not a series of the brief, no date, dated after the run date, fieldwork dates reversed,
  categories adding to more than 100, the same value already in the Master sheet within 10 days, or a
  duplicate within the run.
- **review**: a different value already in the Master sheet for the same days, older than the latest
  marginal (backfill), a change of more than 15 points within six months, disapproval missing where the
  series usually has it, numbers not found in the quoted evidence, numbers read from an image, medium or
  low confidence, a sample under 100, an internal or non-URL source.
- **info** (does not block): a middle category the series does not usually have, a new source domain.

`staging/master_rows.csv` has the accepted rows in the Master sheet's column order (Series, Date
M/D/YYYY, Total Count, Positive, Neutral, Negative, two blank columns, Source, Country), ready to paste
below the last row. `--include-review` adds the review rows. `review.csv` has every observation with its
flags, evidence and coding note; `coverage.csv` says per series what the agent found or why not;
`new_series_candidates.csv` lists approval questions the project does not track yet.

The agent's date for a marginal is the last day of fieldwork (`--date-rule end`); `--date-rule midpoint`
uses the middle of the fieldwork period. Releases known only by month get the 15th, as in the codebook.

## Decisions to confirm with the project team

- **Date rule**: fieldwork end (default) or midpoint for the Master sheet's Date column.
- **Exclusions** in `config.py`, in particular `israel-bibi` and the `Turkey_TRUST` series.
- **Coding of multi-category questions**: the agent follows each series' recent coding and reports
  every category; check `coding_note` in `review.csv` for the first runs.
- **The rubric** in `src/eap_agents/rubric.py` is a starter: tune it after reading a few `result.md`.

## Findings about the data

- The public visualization at executiveapproval.org fetches the Master sheet's range A2:J80000 only. The
  sheet has about 82,000 rows, so the last ~2,000 marginals (the most recent ones) are not shown on the
  public site. Raising that range limit in the site's code would fix it.
- 20 Master rows have dates that cannot be parsed (for example `n/a`); `eap-agents catalog` counts them
  per series in its `unparsed_rows` column.
- About 700 of the Master sheet's series have no entry in "EAD Series and Question Wording"; for those
  the brief has no question wording and uses the series code as the pollster name.
- `src/eap_agents/sources.py` names the two Google Sheets by ID, as the public site's code does; anyone
  with those IDs can read the sheets through the site's endpoint. This repository is public.

## Running it on a schedule

The briefs change every month as series get new data, so schedule the whole pipeline (snapshot, plan,
run, validate) rather than a fixed agent prompt: a monthly cron job or GitHub Actions workflow with
`ANTHROPIC_API_KEY` as a secret that runs the commands above and uploads `runs/` as an artifact. Keep a
person between `validate` and the Master sheet.

## Development

```sh
pytest
```

The tests use synthetic data and a fake Managed Agents client; they make no network calls.
`src/eap_agents/container_check.py` is uploaded into every session as `check_result.py` and must stay
standard-library only (a test enforces it).
