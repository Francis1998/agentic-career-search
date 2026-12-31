# API Reference

FastAPI routes exposed by `agentic-career-search`.

Base URL (local default): `http://127.0.0.1:8000`

Interactive docs: `http://127.0.0.1:8000/docs`

Integer ids (`source_config_id`, `job_id` and the items of `source_config_ids`) must be
between `1` and `2^63-1` (`9223372036854775807`), and `offset` between `0` and `2^63-1`:
the range of a SQLite `INTEGER`. Other values return `422` with the standard FastAPI
validation body instead of reaching the database.

## Health

| Method | Path | Description |
|---|---|---|
| `GET` | `/health/live` | Liveness probe |
| `GET` | `/health/ready` | Readiness probe (DB connectivity) |

## Source configs

| Method | Path | Description |
|---|---|---|
| `POST` | `/source-configs` | Create a source adapter config |
| `POST` | `/source-configs/detect` | Work out `source_type` and `base_url` from a careers link `{url}`: `{status, message, candidates}`; creates and requests nothing |
| `GET` | `/source-configs` | List source configs |
| `GET` | `/source-configs/{source_config_id}` | Fetch one source config |
| `PATCH` | `/source-configs/{source_config_id}` | Update source config fields |

Supported `source_type` values: [Supported sources](SUPPORTED_SOURCES.md).

`POST /source-configs/detect` recognises 26 applicant-tracking systems by the text of the link.
`status` is `detected`, `ambiguous` (every board the link names is listed) or `not_detected`
(`200` with a `message`, for example for a company's own domain). Each candidate has
`source_type`, `base_url`, `suggested_name`, `decided_by`, `warning`, `existing_sources` and a
`create_body` for `POST /source-configs`, which is `null` if the board is already configured.
`422` (`link_invalid`) refuses other schemes, credentials, ports, `..` in the path and links over
2048 characters. No `422` of this route repeats the input. Details: [Source Detection Guide](guides/SOURCE_DETECTION_GUIDE.md).

## Runs

| Method | Path | Description |
|---|---|---|
| `POST` | `/runs` | Enqueue an autonomous run |
| `GET` | `/runs/{run_id}` | Inspect run lifecycle state |
| `GET` | `/runs/{run_id}/events` | Read ordered run event timeline |
| `POST` | `/runs/{run_id}/cancel` | Request run cancellation |

Run statuses: `queued`, `running`, `completed`, `failed`, `cancel_requested`, `cancelled`.

`POST /runs/{run_id}/cancel` cancels a `queued` run immediately (`cancelled`) and moves a
`running` run to `cancel_requested` until the worker stops it (`cancelled`). A run that
has already finished keeps its final status and gets a `run.cancel_ignored` event; this
includes a run that finishes while the cancel request waits for the worker's database
write (on SQLite, a cancel sent while the last source is being ingested). Such a run
used to be switched from `completed` to `cancel_requested`, which it never left.

With LLM enrichment enabled the worker commits before each provider call, so a cancel
sent while a call is in flight is accepted at once; the job being enriched is still
stored and no further provider call is made. Such a cancel used to wait for the whole
source on SQLite and fail with a 500 (`database is locked`).

## Jobs

| Method | Path | Description |
|---|---|---|
| `GET` | `/jobs` | Search jobs with filters, `sort`, `dedupe` and `limit`/`offset`; total matches in the `X-Total-Count` header |
| `GET` | `/jobs/{job_id}` | Fetch one job (`404 {"detail": "job not found"}` when missing) |
| `GET` | `/jobs/export` | Stream every match as `format=csv` (default, OWASP CSV-injection safe) or `format=jsonl` |
| `GET` | `/jobs/feed.atom` | Atom 1.0 feed of the newest distinct matches (stable entry ids) |
| `POST` | `/jobs/match` | Rank jobs against resume text: `match_score`, `matched_skills`, `missing_skills`, `explanation`; `?format=csv` |
| `GET` | `/jobs/skills` | Skills the matching jobs mention: count, share, 95 % interval, median stated pay; `format=json\|csv\|markdown` |
| `POST` | `/jobs/skills/gap` | The same skills split into `present` and `missing` for a resume |

Shared filters: `q` (each term in title/company/location), `company`, `location`, `remote`, `min_score`, `source_config_id`, `run_id`, `created_after` (ISO-8601), `hours_old`, and the pay filters below. `/jobs` and `/jobs/export` also take `sort=newest|score|salary` and `dedupe=true|false`; the feed is always deduplicated. Without parameters `GET /jobs` still returns the 50 newest jobs. Semantics, recipes and security notes: [Job Search, Export & Atom Feed Guide](guides/JOB_SEARCH_EXPORT_GUIDE.md).

Job payloads include deterministic `agent_decision` traces and optional `llm_enrichment` when provider enrichment is enabled. Jobs from the `greenhouse`, `lever`, `ashby`, `recruitee`, `workable` and `jsonld` adapters also carry `raw.description`, the posting's own text without HTML (at most 10,000 characters; 7,200 on average over 1,417 real Greenhouse postings). `GET /jobs` and the JSON Lines export therefore return several kilobytes per job; CSV and Atom do not contain the text. It is text from a public web page: show it as text, not as markup or instructions.

### Pay filters and fields

Pay stated by the posting (schema.org `baseSalary`, else the description text) is captured
for new jobs: `raw.compensation` holds `min_amount`, `max_amount`, `currency`, `interval`,
`annual_min`, `annual_max`, `source` (`structured` | `description`) and `snippet`, and
every job has `salary_min_annual`, `salary_max_annual`, `salary_currency` and
`salary_interval` (all `null` without pay). Annual factors: hour ×2080, day ×260, week ×52,
month ×12.

| Parameter | Values | Meaning |
|---|---|---|
| `salary_currency` | ISO 4217 code, case-insensitive | Only jobs paying in this currency |
| `min_salary` | integer 0 – 2^63-1 | Overlap: `salary_max_annual >= min_salary` |
| `max_salary` | integer 0 – 2^63-1 | Overlap: `salary_min_annual <= max_salary` |
| `has_salary` | `true` / `false` | Only jobs with / without captured pay |
| `sort=salary` | — | Highest `salary_max_annual` first, ties newest first, no pay last |

`min_salary`, `max_salary` and `sort=salary` **require** `salary_currency` (amounts are
never converted or compared across currencies); otherwise, for an unknown currency code or
for `min_salary > max_salary`, the response is `422` with
`{"detail": [{"type": "value_error", "loc": ["query", "salary_currency"], "msg": "min_salary needs salary_currency ..."}]}`.
The CSV export appends `salary_min`, `salary_max`, `salary_interval`, `salary_currency`,
`salary_min_annual`, `salary_max_annual`, `salary_source`; Atom summaries add `Pay: ...`.
Details: [Pay Transparency Guide](guides/PAY_TRANSPARENCY_GUIDE.md).

`POST /jobs/match` takes a JSON body (`Content-Type: application/json`, at most 1 MiB):
`resume_text` (required, 1–50,000 characters, plain text), the shared filters above
(pay filters included, errors at `["body", ...]`),
`dedupe` (default `true`), `sort=match|blend`, `limit` (1–500, default 20), `min_match`
and `include_extra_skills`. Skills are extracted deterministically from the resume and from
each job's title and description-like `raw` fields with a curated alias-aware lexicon;
`match_score` is the share of the posting's skills found on the resume and
`blend_score = 0.7 * match_score + 0.3 * score`. The response carries `resume_sha256`,
`resume_skills`, `implied_skills`, `total` (also `X-Total-Count`) and the ranked jobs (every
`GET /jobs` field plus `rank`, `match_score`, `blend_score`, `matched_skills`,
`missing_skills`, `extra_skills`, `explanation`). Errors: `413` for a body over 1 MiB, `415`
for a non-JSON body, `422` for invalid fields (inputs are never echoed). The resume is never
stored or logged (only its SHA-256 digest is logged). Details:
[Resume-to-Job Match Guide](guides/RESUME_JOB_MATCH_GUIDE.md).

`GET /jobs/skills` takes the shared filters plus `dedupe` (default `true`), `described_only`
(default `false`), `min_jobs` (default 1), `limit` (1–500, default 25),
`sort=demand|pay|name`, `pay_currency` and `format=json|csv|markdown`. Each entry of `skills` has
`skill`, `jobs`, `share`, `ci_low`, `ci_high` (Wilson 95 %), `pay_jobs` and `pay_median_annual`
(`null` below 5 jobs). `jobs_analyzed` is the denominator; `jobs_without_description` counts
jobs of which only the title is known; `scan_limit_reached` is `true` when more than the newest
5,000 jobs match. Pay uses one currency (`pay_currency`, else `salary_currency`, else the most
common one) and is never converted; a `pay_currency` that contradicts `salary_currency` is a
`422`. `X-Total-Count` is the number of skills before `limit`.

`POST /jobs/skills/gap` takes `resume_text` plus the same fields (not `sort` or `format`) as a
JSON body and returns `present` and `missing`, most demanded first. Its limits, errors and privacy
rules are those of `POST /jobs/match`. Details: [Skill Demand Guide](guides/SKILL_DEMAND_GUIDE.md).

## Applications

Track captured jobs through `saved → applied → interview → offer → accepted / rejected`
(local bookkeeping only; nothing is submitted). Legal moves: `saved → applied | rejected`,
`applied → interview | rejected`, `interview → offer | rejected`, `offer → accepted |
rejected`; `accepted` and `rejected` are final. Ids must be 1..2^63-1; datetimes without an
offset are UTC. Errors are `{"detail": ...}`.

- `POST /applications` body `{job_id, stage?, notes?, note?, applied_at?, next_action_at?,
  next_action?}` → `201` + `Location`; `404` unknown job; `409` (with `Location`) when the
  job, or another capture of the same posting URL, is already tracked; `422` invalid fields
  (`notes` ≤ 10,000, `note` ≤ 2,000, `next_action` ≤ 200 single-line, `applied_at` not in
  the future, unknown fields).
- `GET /applications` filters `stage` (repeatable), `company`, `q`, `source` (adapter
  type, e.g. `greenhouse`), `source_config_id`, `applied_after` / `applied_before`
  (`applied_at` in `[after, before)`; dates or date-times, naive = UTC; `422` when
  `before <= after`), `follow_up=overdue|due|scheduled|none`, `due_within_days` (0–366,
  default 7), `include_archived`, `job_id`, `sort=updated|created|next_action|applied|score`,
  `limit` (1–500, default 50) / `offset`; total in `X-Total-Count`.
- `GET /applications/board` same filters + `per_stage` (1–100, default 20): six stage
  columns in pipeline order with counts and cards, plus `follow_ups` counts.
- `GET /applications/{id}`; `PATCH /applications/{id}` with any of `stage`, `note`,
  `notes`, `applied_at`, `next_action_at`, `next_action` (`null` clears) → `409` for an
  illegal move or a concurrent update (nothing changes; retry the latter); one timeline
  event per request.
- `GET /applications/{id}/events` append-only timeline (`tracked`, `stage_changed`,
  `updated`, `note_added`, `archived`, `unarchived`), oldest first.
- `POST /applications/{id}/archive` / `POST /applications/{id}/unarchive` optional body
  `{note}`; idempotent; `409` when a concurrent update won the race (retry).
- `GET /applications/export?format=csv|jsonl` list filters + optional `limit`
  (1–100,000): attachment, CSV-injection safe, `X-Total-Count`.
- `GET /applications/calendar.ics` list filters + `limit` (1–10,000, default 1,000):
  iCalendar feed of follow-ups (30-minute free events; notes never included).
- `GET /applications/analytics` job-search analytics from the recorded stage history:
  funnel, stage-to-stage conversion, response / interview / offer rates (each with
  `numerator`, `denominator` = n, Wilson 95 % `ci_low` / `ci_high`, `small_sample` when
  n < 5), days to first response (median, p75), time in stage (closed and open visits),
  outcomes and the stage each rejection left, breakdowns by `source`, `company`,
  `score_band`, `remote` and `pay_range`, weekly ISO-week cohorts, stale applications and
  `caveats`. Scope filters `company`, `q`, `source`, `source_config_id`, `applied_after`,
  `applied_before`, `include_archived`; plus `as_of` (default now; 1900-01-01 to 9999-01-01 UTC), `timezone` (IANA,
  default `UTC`), `stale_after_days` (1–365, default 14), `weeks` (1–104, default 12),
  `top` (1–100, default 10), `stale_limit` (0–200, default 20) and
  `format=json|csv|markdown` (tidy CSV-injection-safe attachment, or `text/markdown`);
  `422` for an unknown time zone or an out-of-range date-time.

Details: [Application Tracker Guide](guides/APPLICATION_TRACKER_GUIDE.md) and
[Application Analytics Guide](guides/APPLICATION_ANALYTICS_GUIDE.md).

## Interviews and contacts

Interview rounds and the people behind tracked applications (local bookkeeping only:
nothing books a meeting, sends an invitation or messages anyone). Every change appends
`interview_scheduled` / `interview_updated` / `interview_deleted` / `contact_linked` /
`contact_updated` / `contact_unlinked` to the application's timeline; a write that loses a
race is `409 application was changed by another request; retry`. Scheduling never moves a
stage: each interview carries a `stage_suggestion` (`current_stage`, `suggested_stage`,
legal `path`) that you apply with `PATCH /applications/{id}`.

| Method | Path | Description |
|---|---|---|
| `POST` | `/contacts` | Add a contact (`name`, `title`, `company`, `email`, `phone`, `profile_url`, `notes`, `tags`) → `201` + `Location` |
| `GET` | `/contacts` | List (`q`, `company`, `tag`, `application_id`, `relationship`, `sort=name\|updated\|created`, `limit` 1–500 / `offset`; `X-Total-Count`) |
| `GET` / `PATCH` / `DELETE` | `/contacts/{contact_id}` | One contact with its linked applications and `interview_ids`; change (`null` clears, not `name`); delete (`204`, `409` while linked or an interviewer) |
| `GET` | `/applications/{id}/contacts` | Contacts linked to an application with their relationship |
| `PUT` | `/applications/{id}/contacts/{contact_id}` | Link with `{relationship, note?}` (`recruiter`, `hiring_manager`, `interviewer`, `referrer`, `other`): `201` new, `200` existing |
| `DELETE` | `/applications/{id}/contacts/{contact_id}` | Unlink (`204`; `404` when not linked) |
| `POST` | `/applications/{id}/interviews` | Record a round → `201` + `Location` |
| `GET` | `/applications/{id}/interviews` | The application's rounds, earliest first |
| `GET` | `/interviews` | Across applications: `when=upcoming\|past\|all`, `days` (1–366 calendar days of `timezone`), `timezone`, `status` / `kind` / `outcome` (repeatable), `application_id`, `contact_id`, `include_archived`, `limit` 1–500 / `offset`; `X-Total-Count`, `X-Window-Start` / `X-Window-End` |
| `GET` / `PATCH` / `DELETE` | `/interviews/{interview_id}` | One round; reschedule / record the result (bumps `sequence`); delete (`204`) |
| `GET` | `/interviews/export?format=csv\|json` | Attachment (default `when=all`), CSV-injection safe, `X-Total-Count` |
| `GET` | `/interviews/calendar.ics` | iCalendar feed (default `when=all`, nearest rounds first, `limit` ≤ 10,000, default 1,000): UTC times, stable UIDs, `SEQUENCE`, `STATUS:CANCELLED`; never notes, e-mail addresses or phone numbers |

- `POST /applications/{id}/interviews` body `{kind, starts_at, timezone?, duration_minutes?,
  round?, title?, location?, meeting_url?, status?, outcome?, notes?,
  interviewer_contact_ids?}`: `kind` `recruiter_screen|phone|technical|take_home|onsite|panel|final|other`;
  `starts_at` with an offset is an instant, without one it is wall-clock time in the IANA
  `timezone` (default `UTC`; a spring-forward gap is `422 local_time_nonexistent`, a
  repeated hour is its first occurrence), 2000-01-01 to 730 days ahead; `duration_minutes`
  1–10,080 (default 60); `round` 1–50 (default next; `422 round_limit` after 50); `meeting_url` http(s) only;
  `status` `scheduled|rescheduled|completed|cancelled|no_show`, `outcome`
  `pending|advanced|rejected|offer` (`advanced`/`offer` need `completed`, `rejected` needs
  `completed`, `cancelled` or `no_show`); ≤ 20 interviewer contact ids (unknown → `404`).
- `PATCH /interviews/{id}` takes any of those fields; `timezone` needs `starts_at` in the
  same request; `null` clears `title`, `location`, `meeting_url`, `notes` only.
- `when=upcoming` (default) lists `scheduled` / `rescheduled` rounds starting now or later,
  soonest first; `past` started before now (most recent first); `all` earliest first.

Details: [Interviews and Contacts Guide](guides/INTERVIEWS_AND_CONTACTS_GUIDE.md).

## Schedules

Recurring discovery runs: the run parameters of `POST /runs` plus a cadence. The in-process
scheduler (`ENABLE_SCHEDULER`, `SCHEDULER_TICK_SECONDS`) queues a normal run when one is
due, applies the overlap policy and coalesces missed fires into one run. Schedules only
discover and score jobs. Errors are `{"detail": ...}`; invalid input is the standard `422`
list with types such as `cron_invalid`, `timezone_invalid` and `schedule_cadence`.

| Method | Path | Description |
|---|---|---|
| `POST` | `/schedules` | Create a schedule → `201` + `Location`; `409` name taken |
| `GET` | `/schedules` | List (`paused`, `kind`, `q`, `limit` 1–200 / `offset`; `X-Total-Count`), soonest next fire first |
| `GET` | `/schedules/preview` | Dry-run `cron` in `timezone` (`count` 1–20, `after`): next fires in UTC and local time |
| `GET` | `/schedules/{schedule_id}` | One schedule + `last_run_status` + next five fires (`upcoming`) |
| `PATCH` | `/schedules/{schedule_id}` | Change name, `query`, `source_config_ids`, cadence, `overlap_policy`, `jitter_seconds` |
| `DELETE` | `/schedules/{schedule_id}` | Delete it and its history (`204`); its runs and jobs stay |
| `POST` | `/schedules/{schedule_id}/pause` | Pause, optional body `{note}` (idempotent; drops a buffered fire) |
| `POST` | `/schedules/{schedule_id}/resume` | Resume from the next fire after now (no catch-up) |
| `POST` | `/schedules/{schedule_id}/trigger` | Run now honouring the overlap policy: `outcome` `triggered` / `buffered` / `skipped_overlap` (`409` on a concurrent fire) |
| `GET` | `/schedules/{schedule_id}/history` | Append-only history newest first (`kind` repeatable, `limit` 1–500 / `offset`; `X-Total-Count`) |

- `POST /schedules` body `{name, query?, source_config_ids?, interval_minutes | cron, kind?,
  timezone?, start_at?, overlap_policy?, jitter_seconds?, paused?, pause_note?}`:
  `interval_minutes` 15–43,200 (anchored at `start_at`, default the next second, so it fires
  on the next tick); `cron` five fields or `@hourly`/`@daily`/`@weekly`/`@monthly`/`@yearly`,
  at least 15 minutes between fires, evaluated in the IANA `timezone` (default `UTC`;
  nonexistent local times are skipped, repeated ones fire once); `overlap_policy`
  `skip` (default) or `buffer_one`; `jitter_seconds` 0–600; `query` and
  `source_config_ids` are validated exactly like `POST /runs`; unknown fields are `422`.
- History kinds: `fired`, `coalesced_misfire` (`details.missed_fires`), `triggered`,
  `buffered`, `skipped_overlap`, `paused`, `resumed`; each has `scheduled_for`, `run_id`,
  `reason` and `details`. Runs a schedule queues carry `run.created` with
  `{schedule_id, schedule_name, trigger, scheduled_for}`.

Details: [Run Schedules Guide](guides/RUN_SCHEDULES_GUIDE.md).

## Saved searches

Named `GET /jobs` filters and the matches that were not acknowledged yet. Reading never marks
a job as seen. Errors are `{"detail": ...}`; invalid input is the standard `422` list.

| Method | Path | Description |
|---|---|---|
| `POST` | `/saved-searches` | Create from `{name, filters?, mark_existing_seen?}` → `201` + `Location`; `409` name taken or 100 searches exist |
| `GET` | `/saved-searches` | Overview with `match_count` / `new_count` (`limit` 1–100 / `offset`; `X-Total-Count`), ordered by id |
| `GET` | `/saved-searches/{search_id}` | One saved search with its counts |
| `PATCH` | `/saved-searches/{search_id}` | Change `name` or replace `filters`; acknowledgements are kept |
| `DELETE` | `/saved-searches/{search_id}` | Delete it and its acknowledgements (`204`); jobs stay |
| `GET` | `/saved-searches/{search_id}/new` | New matches, newest first (`limit` 1–500): `{new_count, match_count, seen_keys, jobs}` |
| `POST` | `/saved-searches/{search_id}/seen` | Acknowledge `{seen_keys}` (up to 500): `{acknowledged, already_acknowledged, not_matching, last_seen_at}` |
| `GET` | `/saved-searches/{search_id}/feed.atom` | Atom 1.0 feed of the matches (`limit` 1–200) |

- `filters` takes every filter of `GET /jobs` with the same limits, not `sort` or `dedupe`. A
  blank text is refused.
- A job is new until its `seen_key` is acknowledged for this saved search. The key stands for the
  title, company and location, plus the URL if one of the three is missing or the company is only
  a web address.

Details: [Saved Searches Guide](guides/SAVED_SEARCHES_GUIDE.md).

## Closed postings

Whether postings are still on their Greenhouse or Lever board, from the complete lists that runs
recorded. Both requests are read-only: nothing is fetched and no application is changed.

| Method | Path | Description |
|---|---|---|
| `GET` | `/applications/postings` | Unarchived applications whose posting has `status` (default `gone`), furthest stage first: `{total, checked, counts, applications: [{application_id, stage, job_id, title, company, url, status, reason, posting}]}`. `stage` is repeatable (default `saved`, `applied`, `interview`), `limit` 1–200 (default 50), `offset` |
| `GET` | `/jobs/lifecycle` | Postings of the recorded boards, newest first: `{postings, next_before_id}`. Filters `status`, `source_config_id`, `reposted`; `limit` 1–200 (default 50); `before_id` continues a page |

- `status` is `open`, `gone` or `unknown`; `reason` says why.
- `gone` needs two complete lists of the board without the posting, at least one hour apart.
- `posting` is `null` if no complete list ever had the job, which is always so for other sources.
- One `/jobs/lifecycle` request looks at 2,000 postings at most, so a filtered page can be short
  while `next_before_id` is set. Times are UTC.

Details: [Closed Postings Guide](guides/CLOSED_POSTINGS_GUIDE.md).

## MCP (stdio)

The same data is available read-only to AI assistants through the Model Context Protocol:
`career-search-mcp` (or `python -m autoapply_agent.mcp`) speaks newline-delimited JSON-RPC
2.0 on stdio, protocol `2026-07-28` plus the `2025-11-25` / `2025-06-18` `initialize`
handshake.

| Tool | HTTP equivalent |
|---|---|
| `search_jobs` | `GET /jobs` (same filters incl. pay, `sort=newest\|score\|salary`, `dedupe`, `limit` ≤ 50 / `offset`, total in the result; each job has a `pay` object or `null`) |
| `get_job` | `GET /jobs/{job_id}`, with the decision trace unpacked and the stated `pay` |
| `explain_job_score` | — (score breakdown recomputed by the deterministic scorer) |
| `list_runs` | — (runs newest first, with job counts) |
| `get_run` | `GET /runs/{run_id}` + the most recent `GET /runs/{run_id}/events` |
| `list_sources` | `GET /source-configs`, with job counts |
| `match_resume_to_jobs` | `POST /jobs/match` (same ranking; `limit` ≤ 50) |
| `application_analytics` | `GET /applications/analytics` (same parameters; JSON report) |
| `list_applications` | `GET /applications` (same filters; `limit` ≤ 50) + board and follow-up counts |
| `get_application` | `GET /applications/{id}` + its most recent `GET /applications/{id}/events` |
| `list_interviews` | `GET /interviews` (same filters incl. `when`, `days`, `timezone`; `limit` ≤ 50) |
| `list_contacts` | `GET /contacts` (same filters; `limit` ≤ 50) |
| `list_schedules` | `GET /schedules` (`paused`, `kind`; `limit` ≤ 50) |
| `get_schedule` | `GET /schedules/{id}` (next five fires) + its most recent `GET /schedules/{id}/history` |
| `list_saved_searches` | `GET /saved-searches` (`limit` ≤ 50) |
| `list_new_matches` | `GET /saved-searches/{id}/new` (`limit` ≤ 50); marks nothing as seen |

There are no MCP tools for the routes that change state (`POST /source-configs`, `PATCH`,
`POST /runs`, `POST /runs/{run_id}/cancel`, `POST`/`PATCH /applications...`, `POST`/`PUT`/`PATCH`/`DELETE /contacts...` and `/interviews...`, `POST`/`PATCH`/`DELETE /schedules...` and `/saved-searches...`); `POST /jobs/match`
only reads. Reference, client
configuration and privacy notes: [MCP Server Guide](guides/MCP_SERVER_GUIDE.md).

## Example flow

```bash
curl -X POST "http://127.0.0.1:8000/source-configs" \
  -H "content-type: application/json" \
  -d '{"name":"demo","source_type":"greenhouse","base_url":"https://boards.greenhouse.io/embed/job_board?for=example"}'

RUN_ID=$(curl -s -X POST "http://127.0.0.1:8000/runs" \
  -H "content-type: application/json" \
  -d '{"query":"python backend"}' | python -c "import sys,json; print(json.load(sys.stdin)['id'])")

curl -s "http://127.0.0.1:8000/runs/$RUN_ID/events"
curl -s "http://127.0.0.1:8000/jobs?run_id=$RUN_ID"
curl -s "http://127.0.0.1:8000/jobs?run_id=$RUN_ID&remote=true&sort=score&limit=10"
curl -s -OJ "http://127.0.0.1:8000/jobs/export?format=csv&run_id=$RUN_ID"
curl -s "http://127.0.0.1:8000/jobs/feed.atom?q=python&min_score=0.7"
jq -n --rawfile resume resume.txt '{resume_text: $resume, remote: true}' \
  | curl -s "http://127.0.0.1:8000/jobs/match" -H "content-type: application/json" -d @-
```
