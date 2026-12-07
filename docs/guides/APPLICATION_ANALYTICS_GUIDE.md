# Application analytics guide

Job-search analytics for the [application tracker](APPLICATION_TRACKER_GUIDE.md): how far
your applications get, how often and how fast employers answer, where applications stall,
and which sources, companies, score bands, remote roles and posted pay ranges actually led
to interviews and offers. Everything is computed from the stage history the tracker
already records (`application_events`), with the sample size and a Wilson 95 % interval
on every rate, so a "100 %" built on two applications reads as what it is.

![Application analytics — real terminal session](../../assets/demo/application-analytics.gif)

*A real session: [`scripts/seed_analytics_demo.py`](../../scripts/seed_analytics_demo.py)
replays 32 ten-week application histories through the tracker into a local SQLite
database, then `curl` and the MCP server read the analytics. The full text is in
[APPLICATION_ANALYTICS_DEMO_TRANSCRIPT.txt](APPLICATION_ANALYTICS_DEMO_TRANSCRIPT.txt).*

## Contents

- [Why this exists](#why-this-exists)
- [Prerequisites](#prerequisites)
- [Quickstart](#quickstart)
- [Metric definitions](#metric-definitions)
- [HTTP API reference](#http-api-reference)
- [CSV and Markdown](#csv-and-markdown)
- [MCP tool](#mcp-tool)
- [Worked examples](#worked-examples)
- [How it fits with the rest of the agent](#how-it-fits-with-the-rest-of-the-agent)
- [Reading the numbers safely](#reading-the-numbers-safely)
- [Performance](#performance)
- [Troubleshooting](#troubleshooting)
- [FAQ](#faq)
- [Limitations and roadmap](#limitations-and-roadmap)

## Why this exists

Popular job trackers sell the dashboard on top of the pipeline: you want to know which of
your efforts turn into interviews.

| Project | What its analytics show | What it leaves out |
|---|---|---|
| [Huntr](https://huntr.co/product/job-tracker) (SaaS) | "Metrics" over the Kanban board and activity timeline: progress and where to improve | Closed SaaS; no export of the definitions or the history behind them |
| [Teal](https://www.tealhq.com/tools/job-tracker) (SaaS) | A pipeline view of opportunities by stage | Stage totals, not conversion or response times; closed |
| [JobSync](https://github.com/Gsync/jobsync) (open source, self-hosted) | A dashboard: jobs applied in a window with a trend against the previous one, applications per day, an activity calendar ([`src/actions/dashboard`](https://github.com/Gsync/jobsync/tree/main/src/actions/dashboard)) | Counts only: no funnel, conversion, response time or breakdown by source |
| **agentic-career-search** (this guide) | Funnel and stage-to-stage conversion, response / interview / offer rates with n and Wilson intervals, days to first response, time in stage, outcomes, breakdowns by source, company, score band, remote flag and stated pay, weekly cohorts in your time zone, stale applications; JSON, CSV, Markdown and MCP | No charts UI (use the CSV in a spreadsheet); see [roadmap](#limitations-and-roadmap) |

Before this, the tracker stored every stage move but its only aggregate was the board's
count of applications per *current* stage; `services/weekly_pace.py` is a standalone
advisor that never reads the tracked history.

## Prerequisites

- Applications tracked with `/applications` (see the
  [application tracker guide](APPLICATION_TRACKER_GUIDE.md)), or the demo seed below.
- Nothing else: no settings, no migration (it reads the existing tables), no network and
  no LLM. The numbers are deterministic for a given database, filters and `as_of`.

## Quickstart

Offline, from the repository root (the seed replays 32 histories through the tracker with
timestamps over the last ten weeks; it refuses a database that already holds any data,
including run schedules, so use a new file):

```bash
export DATABASE_URL=sqlite+aiosqlite:///./analytics-demo.db
uv run python scripts/seed_analytics_demo.py
ENABLE_WORKER=false uv run uvicorn autoapply_agent.main:app --port 8000 --log-level warning &
A=localhost:8000/applications/analytics

curl -s $A | jq '.summary'                                   # headline rates with n and CI
curl -s $A | jq -c '.funnel[] | [.stage, .reached]'          # the funnel
curl -s "$A?format=markdown"                                 # the whole report, readable
curl -s "$A?format=csv" -o analytics.csv                     # tidy CSV for a spreadsheet
curl -s "$A?timezone=America/Los_Angeles&stale_after_days=21" | jq '.stale'
```

On your own database just call `GET /applications/analytics`; every parameter is optional.

## Metric definitions

The *stage path* of an application is its `tracked` and `stage_changed` timeline events in
order (the stage and the moment it was entered), cut at `as_of`. The forward stages are
`saved → applied → interview → offer → accepted`; `rejected` is an outcome, not a step.
The *furthest stage* is the furthest forward stage on the path. *Applied* applications are
those whose furthest stage is `applied` or later.

| Metric | JSON field | Definition | n (denominator) |
|---|---|---|---|
| Tracked | `summary.applications` | Applications in scope: they match the filters and were tracked at or before `as_of` | - |
| Applied | `summary.applied` | Furthest stage is `applied` or later (starting at `interview` implies `applied`) | - |
| Open | `summary.open` | Stage at `as_of` is `saved`, `applied`, `interview` or `offer` | - |
| Funnel | `funnel[].reached` | Applications whose furthest stage is at least that stage | - |
| Share of tracked | `funnel[].share_of_tracked` | `reached / tracked` | tracked |
| Conversion | `conversions[].conversion` | `advanced / entered`: of those that reached `from_stage`, how many reached `to_stage` | `entered` |
| Still open / closed | `conversions[].still_open`, `.closed` | Of those that stopped at `from_stage`: not rejected (may still advance) / rejected | - |
| Response rate | `summary.response_rate` | Applied applications with a move out of an `applied` visit into `interview`, `offer`, `accepted` or `rejected`, or tracked past `applied` | applied |
| Interview rate | `summary.interview_rate` | Applied applications that reached `interview` or later | applied |
| Offer rate | `summary.offer_rate` | Applied applications that reached `offer` or later | applied |
| Positive / negative responses | `response.positive`, `.negative` | Reached `interview` or later / rejected without an interview | - |
| Awaiting | `response.awaiting` | Still in `applied` with no response | - |
| Days to first response | `response.days_to_first_response` | From the applied date (`applied_at` as the timeline recorded it at `as_of`, else the moment `applied` was recorded) to the first move out of an `applied` visit into `interview`, `offer`, `accepted` or `rejected`; median and p75 | responses with a recorded `applied` visit |
| Days awaited so far | `response.awaiting_days` | `as_of` minus the applied date of the awaiting ones; median and longest | awaiting |
| Time in stage, closed | `time_in_stage[].closed` | Visits that ended: time from entering the stage to the next move; median and p75 | closed visits |
| Time in stage, open | `time_in_stage[].open` | Visits still running at `as_of`: time so far; median and longest | open visits |
| Outcomes | `outcomes` | Stage at `as_of`: in progress (`saved` / `applied` / `interview`), `offer_pending`, `accepted`, `rejected` | - |
| Rejected at | `outcomes.rejected_at` | The stage each rejection left (`unknown` if tracked as `rejected`) | - |
| Breakdown rates | `breakdowns[].groups[].*_rate` | Response, interview and offer rate within the group | the group's applied |
| Cohort week | `cohorts.weeks[]` | Applications whose applied date (`applied_at` as recorded at `as_of`, else when `applied` or a later stage was first recorded) falls in that ISO week in `timezone`; `furthest_stage` splits them by furthest stage; `tracked` counts applications created that week | the week's applied |
| Stale | `stale` | Open applications whose stage has not changed for `stale_after_days` days or more; oldest first | - |

Every rate is an object: `numerator`, `denominator` (n), `rate` (`null` when n is 0),
`ci_low` / `ci_high` (Wilson 95 % score interval) and `small_sample` (true when n < 5).
Rates and intervals are rounded to 4 decimals, days to 2. Medians and percentiles
interpolate linearly between order statistics (the NumPy and spreadsheet default), so the
median of an even number of values is the mean of the middle two.

Breakdown groups:

| `dimension` | Groups | Source of the attribute |
|---|---|---|
| `source` | Adapter type of the job's source config (`greenhouse`, `lever`, ...); `(unknown)` without one | `jobs.source_config_id` → `source_configs.source_type` |
| `company` | One group per company, case, punctuation and legal suffixes ignored (`Acme Robotics` = `Acme Robotics, Inc.`), labelled with the most frequent spelling; `(unknown)` without one | `jobs.company` |
| `score_band` | `high` (score ≥ 0.8), `medium` (0.65 ≤ score < 0.8), `low` — the decision engine's priority tiers | `jobs.score` |
| `remote` | `remote` / `not_remote`, the rule of `GET /jobs?remote=` | `jobs.location` |
| `pay_range` | `stated` / `not_stated`: whether discovery captured a pay range | [pay transparency](PAY_TRANSPARENCY_GUIDE.md) columns |

`source` and `company` keep the `top` largest groups (ties by label) and report the rest as
`omitted_groups` / `omitted_applications`; the other three always list every group.

## HTTP API reference

### `GET /applications/analytics`

| Parameter | Default | Limits | Meaning |
|---|---|---|---|
| `company` | - | ≤ 256 chars | Case-insensitive company substring |
| `q` | - | ≤ 200 chars | Space-separated terms; each must match the job title, company or location, or the application's notes or next action |
| `source` | - | an adapter type | Only jobs captured by a source config of this adapter type, e.g. `greenhouse` |
| `source_config_id` | - | 1 – 2^63-1 | Only jobs captured by this source config |
| `applied_after` | - | ISO-8601 date or date-time | `applied_at` at or after it (naive = UTC); applications without `applied_at` are left out |
| `applied_before` | - | later than `applied_after` | `applied_at` before it |
| `include_archived` | `false` | | Include archived applications |
| `as_of` | now | ISO-8601, 1900-01-01 – 9999-01-01 UTC | Count the history up to this instant (see [as_of](#time-travel-with-as_of)) |
| `timezone` | `UTC` | IANA name, ≤ 64 chars | Zone of the weekly cohorts (ISO weeks start on Monday there) |
| `stale_after_days` | 14 | 1 – 365 | Days without a stage change that make an open application stale |
| `weeks` | 12 | 1 – 104 | Most recent ISO weeks in the cohort table (empty weeks included) |
| `top` | 10 | 1 – 100 | Source and company groups kept |
| `stale_limit` | 20 | 0 – 200 | Stale applications listed (all are counted) |
| `format` | `json` | `json`, `csv`, `markdown` | Response format |

The first seven are the *scope filters*; `GET /applications`, `/applications/board`,
`/applications/export` and `/applications/calendar.ics` take them too (with the same
meaning), so a list and its analytics can always be compared. The analytics endpoint does
not take `stage`, `follow_up`, `job_id` or `sort`: the report is about stages.

Errors use FastAPI's shape, `{"detail": [{"type", "loc", "msg", "input"}]}` with status
`422`:

| Cause | `loc` | `type` |
|---|---|---|
| Unknown time zone | `["query", "timezone"]` | `value_error` |
| `applied_before` not later than `applied_after` | `["query", "applied_before"]` | `value_error` |
| A date-time outside the UTC range (e.g. `9999-12-31T23:59:59-01:00`) | the parameter | `datetime_utc_range` |
| `as_of` before 1900-01-01 or after 9999-01-01 UTC | `["query", "as_of"]` | `value_error` |
| Unknown `source`, out-of-range number, unknown `format` | the parameter | FastAPI's own |

Response (`format=json`, abridged from the demo database with `as_of=2026-12-07T01:56:40Z`;
without `as_of` the echoed instant keeps its microseconds):

```json
{
  "as_of": "2026-12-07T01:56:40Z",
  "timezone": "UTC",
  "filters": {"company": null, "q": null, "source": null, "source_config_id": null,
              "applied_after": null, "applied_before": null, "include_archived": false},
  "summary": {"applications": 32, "applied": 29, "open": 16,
              "response_rate": {"numerator": 20, "denominator": 29, "rate": 0.6897,
                                "ci_low": 0.5077, "ci_high": 0.8272, "small_sample": false},
              "interview_rate": {"...": "..."}, "offer_rate": {"...": "..."}},
  "funnel": [{"stage": "saved", "reached": 32, "share_of_tracked": 1.0}, "..."],
  "conversions": [{"from_stage": "applied", "to_stage": "interview", "entered": 29,
                   "advanced": 12, "still_open": 9, "closed": 8, "conversion": {"...": "..."}}],
  "response": {"applied": 29, "responded": 20, "positive": 12, "negative": 8, "awaiting": 9,
               "days_to_first_response": {"n": 20, "median_days": 7.0, "p75_days": 9.0},
               "awaiting_days": {"n": 9, "median_days": 30.33, "max_days": 65.04}},
  "time_in_stage": [{"stage": "applied", "closed": {"...": "..."}, "open": {"...": "..."}}],
  "outcomes": {"in_progress": {"saved": 2, "applied": 9, "interview": 4}, "offer_pending": 1,
               "accepted": 0, "rejected": 16, "rejected_at": {"...": "..."}},
  "breakdowns": [{"dimension": "source", "groups": ["..."], "omitted_groups": 0,
                  "omitted_applications": 0}, "..."],
  "cohorts": {"timezone": "UTC", "weeks": ["..."], "applied_before_window": 0},
  "stale": {"after_days": 14, "count": 9, "applications": ["..."], "truncated": false},
  "caveats": ["38 of 74 rates rest on fewer than 5 applications ...", "..."]
}
```

A stale entry is `{id, job_id, title, company, stage, entered_stage_at, days_in_stage,
last_activity_at, applied_at}`: `last_activity_at` is the latest timeline event of any
kind, so you can see that a note or follow-up was recorded even though the stage did not
move. Notes are never included.

## CSV and Markdown

`format=csv` downloads `application-analytics-<UTC timestamp>.csv`, a *tidy* table with one
value per row, ready for a spreadsheet pivot table or a notebook:

| Column | Meaning |
|---|---|
| `section` | `report`, `filter`, `summary`, `funnel`, `conversion`, `response`, `time_in_stage`, `outcome`, `breakdown`, `cohort`, `stale`, `caveat` |
| `dimension` | `stage`, `week`, a breakdown dimension, `rejected_at` or the stale stage |
| `group` | The stage, `from->to` pair, ISO week, group label or `#id title at company` |
| `metric` | e.g. `reached`, `conversion_rate`, `first_response_median_days`, `interview_rate`, `furthest_offer`, `days_in_stage` |
| `value` | The number (or text such as `as_of`, kept to the microsecond so it replays the report) |
| `numerator`, `denominator`, `ci_low`, `ci_high`, `small_sample` | Filled on rate rows only |

From the demo:

```text
"summary","","","response_rate","0.6897","20","29","0.5077","0.8272","false"
"summary","","","interview_rate","0.4138","12","29","0.2551","0.5926","false"
```

It is spreadsheet-safe like the other exports: every cell is quoted and captured text
(company names, job titles) that starts with `=`, `+`, `-`, `@`, tab or carriage return
is prefixed with `'` (OWASP CSV injection), so a hostile company name stays text.

`format=markdown` returns `text/markdown`: the funnel with conversions, the rates and
response times, time in stage, outcomes, one table per breakdown (rates shown with their
Wilson interval as `50.0% (9.4-90.5%) of 2*`, `*` marking fewer than 5 applied
applications), the weekly cohorts, the stale list (or how many were left out with
`stale_limit=0`) and the caveats. Captured text is escaped, so a company called
`[click](https://evil.example)` cannot add a link or a table column. From the demo:

```text
| Stage | Reached | Share of tracked | Conversion from previous stage |
|---|---:|---:|---|
| saved | 32 | 100.0% |  |
| applied | 29 | 90.6% | 90.6% (95% CI 75.8-96.8%, n=32) |
| interview | 12 | 37.5% | 41.4% (95% CI 25.5-59.3%, n=29) |
| offer | 2 | 6.2% | 16.7% (95% CI 4.7-44.8%, n=12) |
| accepted | 0 | 0.0% | 0.0% (95% CI 0.0-65.8%, n=2, small sample) |
```

## MCP tool

The read-only MCP server (see the [MCP server guide](MCP_SERVER_GUIDE.md)) exposes the
same report as `application_analytics`, so an assistant can answer *"which of my sources
actually lead to interviews?"* from your own history:

- Arguments: the scope filters (`company`, `q`, `source`, `source_config_id`,
  `applied_after`, `applied_before`, `include_archived`) plus `as_of`, `timezone`,
  `stale_after_days`, `weeks`, `top` and `stale_limit`, with the HTTP limits.
- `structuredContent` is the JSON report (closed output schema; the stale listing's
  timestamps are second-precision RFC 3339, while `as_of` and the applied-date bounds keep
  their fractional seconds so sending them back replays the same report), and the text
  content is a short summary.
- Invalid arguments come back as `isError` results that do not echo what was sent, e.g.
  `timezone must be an IANA time zone name such as America/Los_Angeles.`

`list_applications` takes the new scope filters too. From the demo, over stdio (the request is
wrapped here and its `_meta` shortened to `{...}`):

```text
$ echo '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"application_analytics",
  "arguments":{"stale_after_days":21},"_meta":{...}}}' | career-search-mcp --database-url $DATABASE_URL
As of 2026-12-07T03:08:53.843890Z: 32 tracked, 29 applied, 16 open.
Funnel: saved 32 → applied 29 → interview 12 → offer 2 → accepted 0
Response 69.0% (95% CI 50.8-82.7%, n=29); interview 41.4% (95% CI 25.5-59.3%, n=29); offer 6.9% (95% CI 1.9-22.0%, n=29).
Days to first response: median 7, p75 9 (n=20); 9 awaiting.
By source: greenhouse: interview 63.6% (95% CI 35.4-84.8%, n=11); lever: interview 42.9% (95% CI 15.8-75.0%, n=7); workday: interview 0.0% (95% CI 0.0-32.4%, n=8); ashby: interview 66.7% (95% CI 20.8-93.8%, n=3, small sample)
Stale (no stage change for 21+ days): 6 — #21 applied 65d, #14 applied 54d, #23 applied 51d, #25 applied 37d, #5 interview 36d
Note: 38 of 74 rates rest on fewer than 5 applications (small_sample: true): read them as anecdotes, not trends.
```

## Worked examples

Every output below is from the [recorded session](APPLICATION_ANALYTICS_DEMO_TRANSCRIPT.txt)
(`A=localhost:8406/applications/analytics`).

### Where do applications stall?

```text
$ curl -s $A | jq -r '.conversions[] | "\(.from_stage) -> \(.to_stage): \(.advanced)/\(.entered), 95% CI \(.conversion.ci_low)-\(.conversion.ci_high), still open \(.still_open)"'
saved -> applied: 29/32, 95% CI 0.7578-0.9676, still open 2
applied -> interview: 12/29, 95% CI 0.2551-0.5926, still open 9
interview -> offer: 2/12, 95% CI 0.047-0.448, still open 4
offer -> accepted: 0/2, 95% CI 0.0-0.6576, still open 1
```

The applied → interview step loses most applications, but 9 of them are still waiting, so
that 41 % can still rise. The offer → accepted interval (0–66 %) says two offers tell you
almost nothing yet.

### Which sources lead to interviews?

```text
$ curl -s $A | jq -r '.breakdowns[0].groups[] | "\(.label): interviews \(.interview_rate.numerator)/\(.applied), 95% CI \(.interview_rate.ci_low)-\(.interview_rate.ci_high), small_sample \(.interview_rate.small_sample)"'
greenhouse: interviews 7/11, 95% CI 0.3538-0.8483, small_sample false
lever: interviews 3/7, 95% CI 0.1582-0.7495, small_sample false
workday: interviews 0/8, 95% CI 0.0-0.3244, small_sample false
ashby: interviews 2/3, 95% CI 0.2077-0.9385, small_sample true
```

Eight Workday applications without an interview is a pattern worth a look (the interval
still reaches 32 %); Ashby's 2 of 3 is flagged `small_sample`. The overlapping intervals of
Greenhouse and Lever mean the difference may be noise.

### Does the score predict interviews?

```text
$ curl -s $A | jq -r '.breakdowns[2].groups[] | "\(.label): offers \(.offer_rate.numerator)/\(.applied), interviews \(.interview_rate.numerator)/\(.applied)"'
high (score >= 0.8): offers 2/10, interviews 9/10
medium (0.65 <= score < 0.8): offers 0/14, interviews 2/14
low (score < 0.65): offers 0/5, interviews 1/5
```

In this history the high band converted far better: a reason to spend effort on the
`high` tier, not proof that the score causes interviews (strong candidates may also apply
more carefully to those roles).

### How long do employers take?

```text
$ curl -s $A | jq -c '.response | {responded, awaiting, days_to_first_response, awaiting_days}'
{"responded":20,"awaiting":9,"days_to_first_response":{"n":20,"median_days":7.0,"p75_days":9.0},"awaiting_days":{"n":9,"median_days":30.33,"max_days":65.04}}
```

Three quarters of the answers came within 9 days, while the 9 applications still waiting
have waited 30 days at the median: most of them will not answer.

### Weekly cohorts in your time zone

```text
$ curl -s "$A?timezone=America/Los_Angeles&weeks=6" | jq -r '.cohorts.weeks[] | "\(.week) applied \(.applied), responded \(.responded), reached interview \(.furthest_stage.interview + .furthest_stage.offer)"'
2026-W44 applied 3, responded 2, reached interview 1
2026-W45 applied 4, responded 3, reached interview 3
2026-W46 applied 3, responded 3, reached interview 2
2026-W47 applied 2, responded 1, reached interview 1
2026-W48 applied 4, responded 1, reached interview 0
2026-W49 applied 1, responded 1, reached interview 1
```

Weeks are ISO weeks in `timezone`: an application sent on Sunday evening in Los Angeles
counts in that week even though it is Monday in UTC. Recent cohorts have had less time to
answer.

### What needs a follow-up?

```text
$ curl -s "$A?stale_after_days=21" | jq -r '.stale | "\(.count) stale", (.applications[] | "  #\(.id) \(.stage) for \(.days_in_stage) days: \(.company)")'
6 stale
  #21 applied for 65 days: MegaCorp
  #14 applied for 54 days: Oscorp
  #23 applied for 51 days: Fabrikam
  #25 applied for 37 days: Litware
  #5 interview for 36 days: Umbrella Health
  #26 applied for 30 days: Adatum
```

Follow up, or close them (`PATCH /applications/{id}` with `{"stage": "rejected", "note":
"No answer after 9 weeks"}`) so the rates stop counting them as open.

### Time travel with `as_of`

`as_of` replays the history: applications tracked later are left out, events recorded
later are ignored (including a later change of `applied_at`: the applied date is the one the
timeline recorded at `as_of`), and "open" durations run to `as_of`. Compare this week with last
month: `curl -s "$A?as_of=2026-11-06T00:00:00Z" | jq '.summary'`. The scope filters still
select by the applications' *current* fields (`archived`, `applied_at`, the job), so an
application archived after `as_of` is hidden unless `include_archived=true`.

## How it fits with the rest of the agent

- **State machine and timeline.** The stage path is the tracker's append-only
  `application_events` (validated by the single state machine in
  `services/application_stages.py`); the report never writes. Starting an application at a
  later stage (allowed by `POST /applications`) counts the earlier forward stages as passed.
- **Same filters as the tracker views.** `source`, `source_config_id`, `applied_after` and
  `applied_before` were added to the shared filters, so `GET /applications?source=workday`
  lists exactly the applications behind `GET /applications/analytics?source=workday`.
- **Decision engine.** Score bands are the priority tiers the decision engine records for
  every job (`high` ≥ 0.8, `medium` ≥ 0.65), so the breakdown tells you whether the
  ranking you act on matches your results.
- **Pay transparency and remote.** The `pay_range` and `remote` breakdowns use the same
  columns and rule as `GET /jobs?has_salary=` and `GET /jobs?remote=`.
- **Follow-ups.** `stale` complements the follow-up filters (`follow_up=overdue|due`): a
  follow-up is a date you set, staleness is what the history says.
- **MCP.** `application_analytics` joins `list_applications` and `get_application` in the
  read-only server; nothing there can move a stage.

## Reading the numbers safely

- **n and intervals first.** A Wilson 95 % score interval stays inside 0–100 % and does not
  collapse to a point at 0 % or 100 % (the normal approximation does), which matters at job
  search sample sizes: 2 of 3 is 21–94 %. Rates with n < 5 carry `small_sample: true`, and
  the caveats count them.
- **Open applications are not failures.** Conversion and response rates divide by every
  application that reached the earlier stage, including the `still_open` ones that may
  still advance, so the rates of recent applications are lower bounds. Cohorts show the
  same effect: the last weeks have had less time.
- **No causation.** Breakdowns compare groups you chose to apply to; differences reflect
  everything that differs between them (roles, timing, your effort), not just the
  attribute. The report says so in `caveats`.
- **Withdrawals.** The state machine has one closed outcome, `rejected`, for rejections by
  the employer and withdrawals by you alike (write the reason in the move's note), so
  "responded" and "rejected" include withdrawals you recorded as `rejected`.
- **Backward moves and reopened applications.** The API never records them, but a history
  edited outside the API may contain them; the report stays well-defined: the furthest
  stage counts for the funnel, the first move out of an `applied` visit into `interview`,
  `offer`, `accepted` or `rejected` is the response (a rejection after moving back to
  `saved` is not), every visit is timed and the current stage decides the outcome.
- **Unusual data.** An `applied_at` later than the recorded response has no response time
  (it is left out of the timing, not counted as zero). An application without stage
  events counts with its current stage from the moment it was tracked. One without a
  `tracked` event (imported outside the tracker) starts in the stage its first recorded
  move left, from the moment it was tracked, and keeps its `applied_at` until an event
  changes it.
- **Sub-second precision.** Event payloads keep fractional seconds; older ones truncated
  applied dates to the second, so a whole-second applied date only says the instant lies
  within that second, and a response inside that second gets no response time.
- **Concurrent writes.** Each history is replayed in the order events were recorded, up
  to the first event recorded after `as_of`: a write stamped slightly earlier than the
  event before it never shows up in a past report without that event.

## Performance

The report costs one SQL statement whatever the number of applications: the applications
in scope with their job, source and replayed events (outer-joined, served by the
`(application_id, sequence)` unique index), so everything comes from one snapshot even
while the tracker is being written to; then one pass in Python. The statement computes
each history's replay cut (the first event recorded after `as_of`) and returns only the
events before it, so a report for an early `as_of` does not read the rest of the
timeline (a history without a `tracked` event also returns its later stage and
applied-date changes, which say where it started). The test suite builds
5,000 applications with up to five stage events each and asserts exactly one SQL
statement; on a laptop the report takes about 0.1 s. No index or table was added.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `422` on `timezone` | Use an IANA name such as `Europe/Berlin`; abbreviations like `PST` are not zones |
| `422` on `applied_before` | It must be later than `applied_after` (the range is half-open) |
| Every rate is `null` | No application in scope reached `applied`; check the filters (`include_archived`, `applied_after`) |
| Rates look too low | Check `still_open` and `response.awaiting`: recent applications have not had time |
| An application is missing from the cohorts | Cohorts only count applications with an applied date inside the `weeks` window; see `applied_before_window` |
| A stale application has a recent `last_activity_at` | A note or follow-up was recorded, but the stage has not moved |
| `source` groups say `(unknown)` | The job has no source config (e.g. inserted by a script) |
| Numbers differ between two calls | `as_of` defaults to now: durations grow and later events appear; pass `as_of` for a fixed report |

## FAQ

**Does it change anything?** No. It only reads `applications`, `application_events`,
`jobs` and `source_configs`, and the MCP tool runs on a read-only connection.

**Why medians and the 75th percentile, not averages?** Response times are skewed: one
two-month wait would dominate an average. The 75th percentile answers "by when have most
employers answered?".

**Why Wilson intervals?** They are the standard small-sample interval for a proportion
(Wilson 1927; recommended for small samples by Newcombe 1998 and by Brown, Cai & DasGupta
2001), and the tests pin them to Newcombe's published values.

**Can I chart it?** Download `format=csv` and pivot on `section` / `metric`, or read the
JSON from a notebook. The Markdown report renders in any Markdown viewer.

**Can an assistant use it?** Yes: the MCP tool returns the same report. Assistants built on
current models (GPT-6.2 Sol, Claude Opus 5.5, Gemini 4 Neon, Kimi K3.1 Pro) read the
`caveats` along with the numbers; the tool never asks a model for anything.

## Limitations and roadmap

- **No separate `withdrawn` outcome**: the state machine records withdrawals as `rejected`.
  A dedicated stage would need a state-machine change and a migration.
- **Filters use current fields**: `include_archived`, `applied_after` / `applied_before`
  and the job filters look at today's values even with a past `as_of`.
- **Interview rounds** are not split out: the tracker has one `interview` stage.
- **No goals or targets** (e.g. "10 applications a week"); `weekly_pace` stays a separate
  advisor.
- **No charts UI**: the API, CSV and Markdown are the interfaces.
- **One time zone per report** for the cohorts; durations are absolute and zone-free.
