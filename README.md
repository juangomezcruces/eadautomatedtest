# EAP approval agents

Tools that collect new approval and disapproval ratings of heads of state and government for the
Executive Approval Project (EAP), starting from the project's own data.

The project's internal dataset says which series exist (pollster + question), where each was found
before and how it is coded. This tool turns that into one brief per country listing the series that
are due for an update, collects the new releases, checks what comes back against the existing data, and
writes rows in the Master sheet's column order for a research assistant to review and paste.

There are two ways to do the collecting:

| | Free path (default) | Paid path (optional) |
|---|---|---|
| What runs | `eap-agents collect`: rules, no AI, on your computer; then the `/eap-collect` skill in Claude Code | `eap-agents run`: Claude Managed Agents, one session per country |
| Cost | Nothing. The skill uses your existing Claude plan (it counts against the plan's usage limits, no API bill) | API tokens plus session runtime: a hard budget of $2 + $0.75 per series, capped at $40 per country |
| What it finds | Releases published as text or text PDFs on the sites each series was found on before, in Latin, Cyrillic, Korean, Japanese, Chinese and Arabic script; values are checked by you or by the skill | Searches the open web, reads charts and PDFs, checks every number itself, graded against a rubric |
| Attention needed | You start the skill country by country and read its notes | Unattended once started |

```
 Master sheet + series registry          (Google Sheets, read through the public site's endpoint)
          │  eap-agents snapshot
          ▼
 data/master.csv, data/series.csv
          │  eap-agents plan                 which series are due, one brief per country
          ▼
 runs/<date>/briefs/<country>.json
          │
          ├── free ─────────────────────────────────────┐   ┌── paid, optional ───────────────────────┐
          │  eap-agents collect (rules, no AI)           │   │  eap-agents run                         │
          │    sitemaps of the pollster's site and of    │   │    Claude Managed Agents: a country     │
          │    news sites the series was found on        │   │    collector, Poll extractors per       │
          │    → result.json (all marked for review),    │   │    pollster, a grader                   │
          │      result.md, leads.csv                    │   │    → result.json, result.md             │
          │  /eap-collect <country> <plan> (Claude Code) │   └─────────────────────────────────────────┘
          │    verifies each value at its source, fills  │
          │    gaps from the leads and the web           │
          │    → result.json, result.md                  │
          └──────────────────────────────────────────────┘
          ▼
 runs/<date>/sessions/<country>/
          │  eap-agents validate             duplicates, dates, coding, evidence
          ▼
 runs/<date>/staging/master_rows.csv  review.csv  coverage.csv  new_series_candidates.csv  summary.md
```

## What gets collected

`eap-agents plan` reads every series in the Master sheet and decides, for each one:

| Decision | Rule (in `src/eap_agents/config.py` and `plan.py`) |
|---|---|
| excluded | country keys that are not a national executive: Elon Musk, US states, cities, party ratings, `Turkey_TRUST`, East/West Germany, `israel-bibi` (non-standard key, to confirm) |
| manual | Gallup World Poll (licensed, from Gallup Analytics); Afrobarometer, Latinobarómetro, LAPOP, ESS, CSES, WVS and other microdata programs (computed from released waves). `--include-licensed` / `--include-microdata` plan them anyway |
| dormant | no marginal in the last 730 days (`--active-days`) |
| not due | fewer than max(21 days, 60% of the series' usual interval) since its last marginal |
| due | everything else; collection searches from the day after the last marginal (`--max-window-days` caps that) |

Every decision and its reason is written to `runs/<date>/plan.csv`.

A brief (`briefs/<country>.json`) gives the collector, per due series: the pollster, question type and
wording from the registry, `search_from`, the last four marginals with their sources, how the series is
coded (whether it usually has disapproval and a middle category), the typical interval between releases
and the URLs and domains where it was found. It also lists the country's other known series, so they
are not reported as new. Sources stored as internal Drive files appear as `(internal file)`.

On the snapshot taken for this work (15 December 2026): 2,218 series, of which 711 had a marginal in the
last two years (422 collectable by agents, 236 licensed, 41 excluded, 12 microdata). The plan for that
date has 408 series due across 65 countries; the largest briefs are the United States (42), Brazil (31),
Argentina (30), Mexico (19), Colombia and France (18 each).

## Setup

```sh
git clone https://github.com/juangomezcruces/eadautomatedtest
cd eadautomatedtest
python -m venv .venv && . .venv/bin/activate
pip install -e .            # the free path needs nothing else (PDF reading included)
```

## Running a collection for free

```sh
eap-agents snapshot --data data/                                   # ~82,000 rows, a minute or two
eap-agents plan --data data/ --out runs/2026-12 --as-of 2026-12-15
eap-agents collect --plan runs/2026-12 --country Chile             # one country first; then drop --country
eap-agents validate --plan runs/2026-12 --data data/
```

**`eap-agents collect`** works through each due series of a brief:

1. It looks up who held each office during the search window on Wikidata, with their names in the
   scripts their country's press uses (이재명, 高市早苗 and 高市, Владимир Путин), cached in
   `data/leaders.json` for a week.
2. It reads the sitemaps of the sites the series was found on before (the brief's
   `known_source_domains`): the pollster's own site first, then up to two news sites. A site without a
   sitemap is read through the RSS or Atom feed its home page declares, if any (or, when that is a page
   listing feeds, its general and politics feeds). On the pollster's site it keeps pages whose address
   or headline looks like a poll release or that sit in a section the series used before; on a news site,
   only articles whose address or headline names the pollster (`cadem-aprobacion-de-kast-...`,
   "内閣支持率 NHK世論調査"). Headlines come from news sitemaps, which many papers publish;
   `search_names.csv` adds the names a pollster goes by in its own script (読売, 한국갤럽, Левада, КМІС).
   Addresses that name only years before the window (`...-sentyabr-2012`) are skipped, whatever date the
   sitemap gives them.

   Only pages published since the series' `search_from` are opened, newest first: about two per release
   expected in the window, from 6 to 40 per series (`--max-pages` sets a fixed number, `--max-sites` the
   number of sites). Where a news sitemap gives headlines, those that say "poll" alternate with the rest,
   so a day's political news does not crowd them out. A newspaper's news sitemap lists only its last two
   or three days, so on the pollster's own site it also follows up to four links whose text names a rating
   and a figure ("高市内閣の支持率ほぼ横ばい５８％"): that is how it reaches a monthly poll from a page
   listed this week.
3. In each page it reads a percentage next to a rating keyword of the series' question
   (aprobación/desaprobación, approve/disapprove, aprovação, satisfaits/mécontents, buena/mala,
   одобряют/не одобряют, довіряють, 긍정률/부정률, 支持する/支持しない, 滿意/不滿意, موافق, ...),
   only when the leader's name or office is named close by and no other office holder or party ("los
   ministros", "el Congreso", "自民党の支持率", "정당 지지도") is the subject. For a president's series the
   government's or prime minister's figures are refused, and the reverse. Changes ("+5 pts", "cae 7
   puntos", "3%p 하락", "вырос на 3%") are skipped, and so are a subgroup's figures ("entre quienes...",
   "серед тих, хто...", "支持層では"), a survey of young people only ("1.000 casos de 18 a 29 años"),
   and figures a page quotes from another of the country's pollsters ("según Criteria", "за даними
   КМІС"). On a page that names three or more of the other pollsters (a poll average, a weekly
   round-up), only a passage that names this pollster counts. When a release page on the pollster's own
   site gives no values and its title or address names the rating, the leader or the office, it opens up
   to two PDF reports the page links to (four per series; not the site's legal pages, nor files uploaded
   before the window) and reads them sentence by sentence across line breaks (text PDFs, the first 25
   pages; scanned PDFs have no text to read). Lines that are only a link to another page (related
   articles, most-read lists) are not read as the page's own.
4. It keeps a value only if it is within 30 points of the series' last marginal and, when the series
   usually reports disapproval, only if disapproval was read too. The same numbers on two sites within a
   week are one release.
5. It writes `result.json` (the same format the agents write), `result.rules.json` (a copy the skill
   keeps), `result.md` and `leads.csv`: pages that looked relevant but gave no value the rules trust.

Every value it writes has `confidence` low or medium and a note that it was read automatically, so
`eap-agents validate` puts all of them in `review.csv`, never directly in `master_rows.csv`.

As a test, on the 15 December 2026 plan for six countries (Bulgaria, Chile, Japan, Russia, South Korea and
Ukraine: 47 series due) it read 43 releases in 20 to 30 minutes (most of it spent waiting on Korean sites
that did not answer), and each one matched its source when checked by hand:

| Country | Values read | Where from |
|---|---|---|
| Chile | 28 | Activa's site (11), Cadem's site and BioBioChile (17) |
| Russia | 11 | Levada Center's monthly releases, November 2025 to November 2026 (in Russian) |
| Ukraine | 2 | Rating Group's October and November releases, trust in Zelensky |
| Bulgaria | 1 | Trend, the new government's first rating (in Bulgarian) |
| Japan | 1 | Yomiuri's November poll, cabinet support 58%, non-support 30%, reached through a link on a page its news sitemap listed |
| South Korea | 0 | the poll registry (nesdc.go.kr) and the pollsters' own sites have no sitemap or feed (Gallup Korea's did not answer the test machine), and the news sites it read had no recent headline naming the pollster |

Testing on real pages is how the rules above came about. Each of these was a wrong value in an earlier run,
now refused: the Bulgarian National Assembly's rating read as the government's, a Yomiuri figure for the
cabinet's own supporters (支持層), Razumkov's figure for "those who think respondents answer sincerely",
KIIS figures quoted on Razumkov's site, Zaluzhny's trust rating on a page that named Zelensky one paragraph
earlier, and the figures in Feedback Research's weekly poll average (Cadem's monthly mean, a survey of
young people) read as Feedback's own. The rest of the series are
`not_found` with the reason in `coverage` and leads for the skill: Japan's other papers (no sitemap, or a
news sitemap of the last few days with no poll in it), FOM and VTsIOM (FOM's figures are charts; VTsIOM's
site refuses this kind of request), and Chile's other pollsters (no sitemap, no page naming the pollster, or
figures only in charts).

It is polite to the sites it reads: it obeys robots.txt (which is why it does not use Google News, whose
robots.txt disallows its search), waits two seconds between requests to the same host (`--delay`), sends
a plain `eap-agents/0.1` user agent, and caches pages for 20 hours in `data/cache/`. A country with a dozen
series takes about ten minutes.

What it cannot do: search the open web or find a release on a site the series has not used before, read
values shown only in a chart or image or in a scanned PDF, read Hebrew, Thai or other scripts it has no
keywords for, or read fieldwork dates (it uses the publication date). A tracker page that a pollster
updates in place, with the figures drawn as charts (FOM's page on Putin, VTsIOM's trust ratings), gives it
nothing. The Arabic keywords have not been tried on real pages: no series due in the December plan
publishes in Arabic on a site with a sitemap. Sites without a sitemap or feed give it nothing to read
(South Korea's poll registry, nesdc.go.kr, is one); their series end up `not_found` with the reason in
`coverage`. For these, use the skill.

**The `/eap-collect` skill** (in `.claude/skills/eap-collect/`) is for Claude Code, which you can use on a
Claude plan you already have. Open Claude Code in this folder and type:

```
/eap-collect Chile runs/2026-12
```

It reads the brief and what `collect` found, opens each value's source to check the numbers, the question
and the fieldwork dates, then looks for the series the rules missed (the leads first, then the pollster's
site and the news), and writes `result.json`, runs the result checker and `eap-agents validate`. It needs
no API key and adds no bill, but it uses your plan's usage: a country with many series can take a good
part of a session's limit, so work through countries over several sessions, largest last. If the skill
runs without `collect` having run first, it starts from an empty result.

To schedule the free path, run `snapshot`, `plan` and `collect` monthly with cron on your computer, or
with a GitHub Actions workflow (free for public repositories, within Actions' monthly limits for private
ones) that uploads `runs/` as an artifact; the skill is then run by hand.

## Running the paid agents (optional)

This path runs the collection on **Claude Managed Agents** (beta): Anthropic runs the agent loop and a
sandbox per session, so there is no server to host. Sessions are billed for runtime on top of tokens,
and their history is kept until you delete it. You do not need any of this for the free path.

```sh
pip install -e '.[managed]'
ant auth login        # or set ANTHROPIC_API_KEY
```

If Claude Code warns that its own `/login` is expiring or has ended, run `/login` before going on;
otherwise Claude Code can switch to this sign-in and bill the conversation to the Console organization.

The agent definitions are files, synced with the `ant` CLI (version 2.18.0 or later):

```
agents/eap-country-collector/agent.md          coordinator (Claude Opus 5.5): frontmatter = config, body = system prompt
agents/eap-country-collector/environment.yaml  sandbox and network allowlist (generated)
agents/eap-poll-extractor/agent.md             worker (Claude Sonnet 5.5), referenced by the coordinator
```

```sh
ant apply --dry-run -v agents/eap-country-collector/agent.md agents/eap-country-collector/environment.yaml
ant apply agents/eap-country-collector/agent.md agents/eap-country-collector/environment.yaml
```

The first command shows what would be created; the second asks for confirmation before creating the two
agents and the environment, and writes their IDs to `claude-lock.json`. Commit that file, and run
`ant apply` again after editing an agent file (each edit makes a new agent version).

```sh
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

**Network access: limited (default) or unrestricted.** `environment.yaml` uses limited networking: the
sandbox and the agents' web search and fetch reach only the hosts listed, which `eap-agents hosts` builds
from the domains of the Master sheet's own source URLs over the last two years (about 450 domains, each
allowed with its subdomains; shared hosting such as S3 or Blogspot is allowed host by host). This keeps
the agents on the kinds of sites EAP data has come from, but a release published only on a site outside
the list is invisible to them. Regenerate the list when sources change:

```sh
eap-agents hosts --data data/ --as-of 2026-12-15        # --top N keeps the N most used domains
```

The alternative is unrestricted networking (`eap-agents hosts --unrestricted`): the agents can then read
any public site, but the whole sandbox gets full outbound access, not only the web tools. The sessions
hold no secrets and only public data, so the risk is mostly that a page the agent reads tries to steer
it; the prompts tell the agents to treat web content as data, and every number is checked afterwards.
This is your call; the default stays limited.

To schedule the paid path, run snapshot, plan, run and validate monthly from cron or a GitHub Actions
workflow with `ANTHROPIC_API_KEY` as a secret. Keep a person between `validate` and the Master sheet.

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
flags, evidence and coding note; `coverage.csv` says per series what was found or why not;
`new_series_candidates.csv` lists approval questions the project does not track yet.

The date for a marginal is the last day of fieldwork (`--date-rule end`); `--date-rule midpoint` uses the
middle of the fieldwork period. Releases known only by month get the 15th, as in the codebook. Values
from `eap-agents collect` have no fieldwork dates until the skill or a person adds them, so their date is
the publication date: check it in `review.csv`.

## Decisions to confirm with the project team

- **Date rule**: fieldwork end (default) or midpoint for the Master sheet's Date column.
- **Exclusions** in `config.py`, in particular `israel-bibi` and the `Turkey_TRUST` series.
- **Coding of multi-category questions**: collection follows each series' recent coding and reports
  every category; check `coding_note` in `review.csv` for the first runs.
- **The rubric** in `src/eap_agents/rubric.py` (paid path) is a starter: tune it after reading a few `result.md`.
- **Other names for pollsters**: `search_names.csv` lists names a pollster goes by that differ from the
  registry (AtlasIntel for "Instituto Atlas Político"); add rows when `collect` misses a pollster's articles.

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

## Development

```sh
pip install -e '.[dev]'
pytest
```

The tests use synthetic data, a fake web and a fake Managed Agents client; they make no network calls
(the Managed Agents tests are skipped when the `anthropic` package is not installed: `pip install -e '.[dev]'`).
`src/eap_agents/container_check.py` is uploaded into every session as `check_result.py` and must stay
standard-library only (a test enforces it).

To see why the rules found a value, missed one or read a wrong one, three tools in `tools/` work from a
plan and the page cache (pages already read come from `data/cache/`, so they are quick to rerun):

```sh
python tools/trace_series.py --plan runs/2026-12-15 --country Japan --series YOMIURI   # every page it opens
python tools/read_page.py --plan runs/2026-12-15 --country Chile --series CADEM --url https://...
                                       # each rating on one page, and whether the rules accept it
python tools/show_results.py runs/2026-12-15                                          # the values a run wrote
```

`examples/2026-12-15/` is the plan for 15 December 2026 (`plan.csv`, the 65 country briefs and the result
schema) with the output of the six-country test described above: each country's `result.json`,
`result.md` and `leads.csv`, and what `eap-agents validate` made of them (`staging/review.csv` lists the
43 values to check, with their quotes and sources). It is a plan folder like any other, so
`eap-agents collect --plan examples/2026-12-15 --data data --country ...` and the tools above run on it.
