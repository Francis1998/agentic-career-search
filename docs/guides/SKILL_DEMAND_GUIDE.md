# Skill demand guide

Which skills do the jobs you collected ask for most, which of them are missing from your
resume, and what do those jobs pay?

- `GET /jobs/skills` counts the skills that your captured jobs mention.
- `POST /jobs/skills/gap` splits the same list into skills your resume has and skills it lacks.

Both only read the database. They use no LLM and no network, and the resume is never stored.

![Skill demand: a real terminal session](../../assets/demo/skill-demand.gif)

*A real session over 25 synthetic jobs. The full text is in
[SKILL_DEMAND_DEMO_TRANSCRIPT.txt](SKILL_DEMAND_DEMO_TRANSCRIPT.txt).*

> **Read this first.** Six source adapters keep a posting's description: `greenhouse`, `lever`,
> `ashby`, `recruitee`, `workable` and `jsonld`. The others store the title, company, location and
> link, so for their jobs the report reads titles only and undercounts most skills. The response
> tells you how many jobs that affects (`jobs_without_description`), and `described_only=true`
> leaves them out. If a career site publishes schema.org `JobPosting` data, register it with
> [`source_type: "jsonld"`](../SUPPORTED_SOURCES.md#descriptions) to get descriptions.

## Contents

- [Try it](#try-it)
- [Reading the example](#reading-the-example)
- [Compare with your resume](#compare-with-your-resume)
- [API reference](#api-reference)
- [How the numbers are made](#how-the-numbers-are-made)
- [How to read the interval](#how-to-read-the-interval)
- [Your jobs are not the job market](#your-jobs-are-not-the-job-market)
- [Limits](#limits)
- [Troubleshooting](#troubleshooting)
- [Compared with other projects](#compared-with-other-projects)
- [How the demo was recorded](#how-the-demo-was-recorded)

## Try it

You need Python 3.11+, [uv](https://docs.astral.sh/uv/), `curl` and `jq`. No API key.

```bash
git clone https://github.com/Francis1998/agentic-career-search.git && cd agentic-career-search
uv sync --extra dev --frozen
export DATABASE_URL=sqlite+aiosqlite:///./skill-demo.db
uv run python scripts/seed_skill_demo.py     # 25 synthetic jobs; refuses a database with jobs
ENABLE_WORKER=false uv run uvicorn autoapply_agent.main:app --port 8000 --log-level warning &
for _ in $(seq 50); do curl -sf localhost:8000/health/ready >/dev/null && break; sleep 0.2; done
```

Ask for the backend jobs of the last 30 days (720 hours) as a Markdown table:

```bash
curl -s 'localhost:8000/jobs/skills?q=backend&hours_old=720&limit=10&format=markdown'
```

| Skill | Jobs | Share | 95% interval | Median pay (USD/year) |
|---|---:|---:|---:|---:|
| backend development | 20 | 100.0% | 83.9-100.0% | 175,000 (n=15) |
| python | 10 | 50.0% | 29.9-70.1% | 172,500 (n=8) |
| aws | 9 | 45.0% | 25.8-65.8% | 185,000 (n=9) |
| postgresql | 8 | 40.0% | 21.9-61.3% | 180,000 (n=7) |
| docker | 7 | 35.0% | 18.1-56.7% | 162,500 (n=6) |
| kafka | 7 | 35.0% | 18.1-56.7% | 187,500 (n=6) |
| kubernetes | 7 | 35.0% | 18.1-56.7% | 195,000 (n=6) |
| go | 5 | 25.0% | 11.2-46.9% | - (n=4) |
| redis | 4 | 20.0% | 8.1-41.6% | - (n=4) |
| java | 3 | 15.0% | 5.2-36.0% | - (n=2) |
| *All analyzed jobs* | 20 | | | 175,000 (n=15) |

## Reading the example

- **20 jobs, not 25.** Three jobs are not backend roles and one is 45 days old, so the filters
  drop them. One posting was captured from two boards and is counted once.
- **"backend development" is at 100 % because of the filter.** `q=backend` keeps jobs with that
  word in the title, company or location, and the title is one of the texts that is read. A
  skill you filter on says nothing about demand.
- **Python is mentioned by 10 of 20 jobs.** The interval, 30 % to 70 %, is wide because 20 jobs
  are few. It overlaps the interval of every skill below it in the table, so this feed does not
  settle whether Python is asked for more often than Kafka.
- **Two jobs had no description.** Only their titles were read. With `described_only=true` they
  leave the denominator: 18 jobs are analyzed and PostgreSQL goes from 40 % to 44 %.
- **Pay uses USD only.** 15 of the 20 jobs state pay in USD and 2 in EUR. The euro amounts are
  not converted; they are left out and the response says so. Go shows no median because only 4
  of its 5 jobs state pay in USD, and a median needs 5.
- **Kubernetes jobs state a higher median (195,000) than all jobs together (175,000).** That does
  not mean learning Kubernetes adds 20,000. In this feed those jobs are also more often senior
  roles (3 of 7, against 4 of 20 overall).

## Compare with your resume

Send the plain text of your resume with the same filters.
[`RESUME_JOB_MATCH_SAMPLE_RESUME.txt`](RESUME_JOB_MATCH_SAMPLE_RESUME.txt) is synthetic:

```bash
jq -n --rawfile resume docs/guides/RESUME_JOB_MATCH_SAMPLE_RESUME.txt \
  '{resume_text: $resume, q: "backend", hours_old: 720, min_jobs: 2}' \
  | curl -s localhost:8000/jobs/skills/gap -H 'content-type: application/json' -d @- \
  | jq -r '.missing[] | "\(.skill): \(.jobs) jobs, 95% interval \(.ci_low)-\(.ci_high)"'
```

```text
kafka: 7 jobs, 95% interval 0.1812-0.5671
java: 3 jobs, 95% interval 0.0524-0.3604
distributed systems: 2 jobs, 95% interval 0.0279-0.301
```

`present` lists the demanded skills the resume has. A skill also counts as present when the
resume names one that implies it: the sample names GitHub Actions, so `ci/cd` is present with
`"implied_by": ["github actions"]`. "Missing" means that the text does not name the skill. You
may have it and not have written it down.

**Privacy.** The rules are those of [`POST /jobs/match`](RESUME_JOB_MATCH_GUIDE.md): the text is
used in memory for one request and never written to the database or the logs. The log line has
its SHA-256 digest, its length and counts. Error messages do not repeat what you sent.

## API reference

### `GET /jobs/skills`

It takes every filter of `GET /jobs`: `q`, `company`, `location`, `remote`, `min_score`,
`source_config_id`, `run_id`, `created_after`, `hours_old`, `min_salary`, `max_salary`,
`salary_currency` and `has_salary`. They are explained in the
[search guide](JOB_SEARCH_EXPORT_GUIDE.md#filter-reference). In addition:

| Parameter | Default | Meaning |
|---|---|---|
| `dedupe` | `true` | Count each posting once. Re-captures of one URL and copies on other boards collapse to the first capture. `GET /jobs` has this off by default |
| `described_only` | `false` | Leave out jobs without a description |
| `min_jobs` | `1` | Drop skills that fewer jobs mention (1 to 5,000) |
| `limit` | `25` | Skills returned (1 to 500) |
| `sort` | `demand` | `demand`: most jobs first. `pay`: highest median first, skills without a median last. `name`: alphabetical. Ties in `demand` are alphabetical; ties in `pay` follow demand |
| `pay_currency` | see below | Currency of the medians, for example `EUR`. It does not filter jobs |
| `format` | `json` | `json`, `csv` or `markdown` |

`pay_currency` defaults to `salary_currency` when you filter by it, otherwise to the currency
that most analyzed jobs state pay in. If you send both and they differ, the answer is `422`.

The `X-Total-Count` header is the number of skills before `limit`.

### `POST /jobs/skills/gap`

A JSON body of at most 1 MiB: `resume_text` (required, 1 to 50,000 characters of plain text), the
filters above, `dedupe`, `described_only`, `min_jobs`, `limit` (applies to each list) and
`pay_currency`. The answer is JSON, ranked by demand. Unknown fields are refused with `422`, a
larger body with `413` and a body that is not JSON with `415`.

### Response fields

Both answers share these fields:

| Field | Meaning |
|---|---|
| `filters` | Filters in effect; `hours_old` appears as the `created_after` it resolves to |
| `jobs_matching` | Jobs that match the filters |
| `jobs_scanned` | Of these, the newest ones that were read |
| `jobs_without_description` | Scanned jobs of which only the title is known |
| `jobs_analyzed` | The denominator of every share |
| `jobs_without_skills` | Analyzed jobs that mention no skill of the lexicon |
| `scan_limit`, `scan_limit_reached` | The cap (5,000) and whether it left out older jobs |
| `pay` | `currency`, `currency_basis` (`requested` or `most_common`), `min_jobs` (5), `jobs_by_currency`, and `pay_jobs` and `pay_median_annual` over all analyzed jobs |
| `notes` | What these particular numbers mean and leave out, in sentences |

`GET /jobs/skills` adds `sort`, `total` and `skills`. The gap adds `resume_sha256`,
`resume_skills`, `present_total`, `missing_total`, `present` and `missing`. Each skill has:

| Field | Meaning |
|---|---|
| `skill` | Name in the lexicon, for example `kubernetes` for "k8s" |
| `jobs`, `share` | Jobs that mention it, and that number divided by `jobs_analyzed` |
| `ci_low`, `ci_high` | 95 % interval of the share |
| `pay_jobs` | Of these jobs, how many state pay in `pay.currency` |
| `pay_median_annual` | Their median, or `null` when `pay_jobs` is below 5 |
| `implied_by` | Only in `present`: the resume skills that imply it |

The CSV has one row per skill and repeats `jobs_analyzed`, `jobs_matching`,
`jobs_without_description` and `scan_limit_reached` on every row, so a sheet passed on without
this page still shows its coverage. Cells are quoted and protected against spreadsheet formulas
like the other exports.

## How the numbers are made

1. **Jobs.** The filters and duplicate detection are the ones of `GET /jobs`. Jobs are read
   newest first in batches of 500, up to 5,000.
2. **Skills.** The title and the description-like fields of `raw` (`description`, `summary`,
   `requirements`, `qualifications`, `responsibilities`, `skills`) are compared with a fixed list
   of 254 skills and their spellings, as in `POST /jobs/match`. A skill counts once per job, no
   matter how often the text repeats it.
3. **Usable description.** At least one of those fields has a letter or a digit after HTML tags
   are removed.
4. **Pay.** Each job's stated range is annualized when it is captured
   ([pay guide](PAY_TRANSPARENCY_GUIDE.md)); an hourly rate, for example, is multiplied by 2,080.
   The report takes the middle of each range and then the median over the jobs.

## How to read the interval

You collected some jobs; there are more like them that you did not collect. The interval says how
far the share could be off for that reason alone. If your jobs were a random draw from all jobs
your sources and filters could return, intervals made this way would contain the true share in
about 95 of 100 such draws.

- The formula is Wilson's score interval, the one the
  [application analytics](APPLICATION_ANALYTICS_GUIDE.md) use. It stays between 0 % and 100 % and
  works for small numbers.
- When two intervals overlap a lot, treat the two skills as similarly common.
- More jobs make it narrower: about ±20 points around 50 % with 20 jobs, ±10 with 100 and ±3 with
  1,000.
- With dozens of skills in one table, a few intervals will miss the true value by chance.
- It does not cover the errors of the next section, which more jobs do not fix.

## Your jobs are not the job market

The report describes your collection. Things that shape it:

- **Which sources you configured.** Ten start-up boards give ten start-ups' tools.
- **What you searched for.** A search for "python backend" returns jobs that mention Python.
- **Who writes descriptions.** One employer with 30 open roles and one text template counts 30
  times. Use `company` to look at one employer by itself.
- **Who states pay.** Pay rules differ by place, so jobs with stated pay are not typical of all
  jobs. Medians are over those jobs only.
- **Mention is not requirement.** "Nice to have: Kafka" and "you will not need Kafka" both count.

Use it to decide what to look at next in your own search. Do not quote it as a market statistic.

## Limits

- Only six adapters keep descriptions; see the note at the top.
- The lexicon is English and fixed. A skill it does not know is invisible.
- At most 5,000 jobs are read. When more match, `scan_limit_reached` is `true` and `notes` says
  how many matched. A full scan with 4,000-character descriptions took about 1.8 seconds on an
  Apple laptop with SQLite. Real Greenhouse descriptions are longer (7,200 characters on average
  over 1,417 postings), which about doubles the time. With `dedupe=true`, duplicate detection also
  looks at the title, company, location and URL of every stored job, as `GET /jobs` does.
- Of each job, the first 20,000 characters are read.
- When copies of a posting collapse, the first capture is the one that is read, even if a later
  copy has a description and the first has none. For postings that were first captured without
  one, add `hours_old=24` or `run_id` to read the copies of a recent run.
- The middle of a wide range is a rough number: $100,000 to $300,000 counts as $200,000.
- An hourly rate is annualized as full-time work, which overstates part-time and short contracts.
- There is no MCP tool, no trend over time and no list of skills that appear together.

## Troubleshooting

| What you see | Why, and what to do |
|---|---|
| Almost every job is in `jobs_without_description` | Expected for adapters that store titles only, and for postings first captured by an older version (see [Limits](#limits)). Shares then describe titles |
| `described_only=true` returns nothing | None of the matching jobs has a description |
| Every median is missing | Fewer than 5 jobs state pay in the chosen currency; look at `pay.jobs_by_currency` and try `pay_currency`. The 8-job feed of `scripts/seed_demo_jobs.py` has only 4 jobs with USD pay |
| Fewer jobs than with `GET /jobs` | `dedupe` is on here by default |
| `422` for `pay_currency` | It is not an ISO 4217 code, or it differs from `salary_currency` |
| `415` from the gap | Add `-H 'content-type: application/json'` |

## Compared with other projects

Checked on 2026-12-29.

- [datanerd.tech](https://datanerd.tech) shows skill demand and salaries for data jobs, from
  4 million postings in 171 countries by its own description. That is a far larger and broader
  sample than yours will be. It covers data roles; it does not see the jobs in your feed or your
  resume.
- [Data_Analyst_Streamlit_App_V1](https://github.com/lukebarousse/Data_Analyst_Streamlit_App_V1),
  an open-source dashboard by the same author, shows the share of data-analyst postings per
  skill, a daily trend and a salary histogram per skill. It has charts, which this report does
  not. It shows shares without an interval, does not compare them with a resume, and was last
  updated in July 2023.
- [JobSpy](https://github.com/speedyapply/JobSpy) collects postings from many boards into a table,
  with descriptions. Its README covers collecting postings, not summarizing them.

## How the demo was recorded

Every `$` line of the transcript was run in order at the repository root on 2026-12-29 against a
fresh database, and the lines after it are the unedited output (carriage returns of the CSV
removed). The recording waited for `/health/ready` after starting the server. Render the GIF
again with:

```bash
./scripts/generate_demo_gif.sh --only skill-demand.gif
```
