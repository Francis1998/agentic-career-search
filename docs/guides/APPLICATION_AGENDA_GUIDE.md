# Daily application agenda

Use `GET /applications/agenda` to see what is coming up and what you still need to
record. Today's follow-ups and interview rounds appear together, followed by older
outstanding tasks. Reading the agenda never marks anything done.

![A local agenda with three tasks drops to one after recording a completed round and clearing a reminder](../../assets/demo/application-agenda.gif)

[JobOps](https://github.com/DaKheera47/job-ops#post-application-tracking) brings
post-application updates into one tracker using inbox integration. Here, the
[application tracker](APPLICATION_TRACKER_GUIDE.md) and
[interview list](INTERVIEWS_AND_CONTACTS_GUIDE.md) already store the dates.
The agenda combines those records without an inbox, provider or calendar connection.
Unlike [analytics](APPLICATION_ANALYTICS_GUIDE.md), it shows current tasks, not
historical conversions or a prediction that an application has gone quiet.

## Try it with fictional jobs

From the repository root, use Python 3.11+, `uv`, `jq` and curl 7.82+.
In a first terminal, choose a **new** database so the example IDs match. The seed
command creates the schema. It does not fetch the postings.

```bash
uv sync --extra dev --frozen
export DATABASE_URL=sqlite+aiosqlite:///./.agenda-demo.db
export ENABLE_WORKER=false ENABLE_SCHEDULER=false LLM_ENABLE_ENRICHMENT=false
uv run --offline --frozen python scripts/seed_demo_jobs.py
uv run --offline --frozen uvicorn autoapply_agent.main:app --host 127.0.0.1 --port 8437 --log-level warning
```

If you already have a tracker database, skip seeding and use the read-only query
below with your own server address. No new migration or setting is required for
databases already at `alembic upgrade head`.

In a second terminal, create a reminder for yesterday, a phone round from two days
ago and a technical round an hour from now. These writes only record local examples.

```bash
api=http://127.0.0.1:8437
A=$api/applications
jq -nc '{job_id:1,next_action:"Review draft",next_action_at:(now-86400|todate)}' \
  | curl -fsS "$A" --json @- | jq -c '{id,stage,next_action}'
jq -nc '{kind:"phone",starts_at:(now-172800|todate)}' \
  | curl -fsS "$A/1/interviews" --json @- | jq -c '{id,round,kind}'
jq -nc '{kind:"technical",starts_at:(now+3600|todate)}' \
  | curl -fsS "$A/1/interviews" --json @- | jq -c '{id,round,kind}'
```

Read two calendar days so the next hour is included even just before midnight:

```bash
curl -fsS "$A/agenda?days=2" \
  | jq -cr '{total,backlog_count},(.items[]|[.status,.company,(.next_action//.interview_kind),.at]|join("  "))'
```

Example output (your clock will differ):

```text
{"total":3,"backlog_count":2}
upcoming  Acme Robotics  technical  2026-12-20T03:56:40Z
overdue  Acme Robotics  Review draft  2026-12-19T02:56:40Z
review  Acme Robotics  phone  2026-12-18T02:56:40Z
```

**Close the loop manually.** In this example the phone round took place and the
draft review is done. Record those facts, then refresh:

```bash
curl -fsS -X PATCH "$api/interviews/1" --json '{"status":"completed"}' | jq -c '{id,status}'
curl -fsS -X PATCH "$A/1" --json '{"next_action_at":null}' | jq -c '{id,stage,next_action}'
curl -fsS "$A/agenda?days=2" | jq '{total,backlog_count,items}'
```

Only the technical round remains (`total: 1`, `backlog_count: 0`). The stage stays
`saved`. Clearing the date also clears the label unless you supply another one.
To defer a reminder instead, patch `next_action_at` with a new ISO 8601 timestamp.
For a missed or cancelled round, record `no_show` or `cancelled` rather than
`completed`. Only the explicit writes add timeline events. Stop the demo with
Ctrl+C in the first terminal; the database stays local.

## Query and ordering

```bash
curl -fsS "$A/agenda?timezone=America/Los_Angeles&days=3&limit=10&offset=0"
```

| Parameter | Default | Meaning |
|---|---|---|
| `timezone` | `UTC` | IANA zone for day boundaries, up to 64 characters |
| `days` | `1` | 1–366 local calendar days including today, not rolling 24-hour periods |
| `limit` | `50` | 1–500 tasks per page |
| `offset` | `0` | Tasks to skip, from 0 through 9223372036854775807 |

The response gives the server time `as_of`, `timezone`, `window_start` (local
midnight today) and `window_end` (midnight after the last day). All timestamps are
UTC. Local days can run 23 or 25 hours. The window includes its start but excludes
its end. An interview belongs to its **start** day, even if it runs past midnight.

`items` lists the window in chronological order, then tasks dated before the window
in reverse chronological order. Ties use increasing `application_id`, then the
follow-up before rounds in increasing `interview_id` order. Every round counts once;
one reminder stays one reminder even with multiple rounds. `total` counts all tasks
before paging; `backlog_count` is the subset before `window_start`. An overdue task
from earlier today is not backlog. Increase `offset` by `limit` for the next page.
Each response reads the counts and page from one database snapshot. Separate
requests can see different data. Refresh from zero after edits or a change of day.

### Replay a rejection during paging

Run this from the repository root after the development setup. It uses fictional
jobs, an isolated SQLite database and in-process HTTP requests; no server is needed.

```bash
uv run --offline --frozen pytest -q tests/integration/test_interviews_api.py::test_agenda_page_and_counts_share_a_snapshot_during_rejection
```

Two applications have tasks at the same instant: a round on the first and a
reminder on the second. The first also has a reminder from yesterday. While
`GET /applications/agenda?limit=2&offset=1` is reading, a second request marks
the first application `rejected`.

The in-flight read skips the round and returns both reminders (`total: 3`,
`backlog_count: 1`). Repeating that query returns an empty page with `total: 1`
and `backlog_count: 0`: the offset now skips the only remaining reminder.
An empty page with the old counts would mix the two states.

## Reading a task

All tasks have `kind`, `status`, `at`, `application_id`, `stage`, job `title` and
`company` (possibly null). Only unarchived `saved`, `applied`, `interview` and
`offer` applications qualify.

| `kind` | Additional fields | How to interpret `status` |
|---|---|---|
| `follow_up` | `next_action` (nullable); `at` is the reminder time | `overdue` before now, `due` from now through seven days ahead, `scheduled` later if the window is long enough |
| `interview` | `interview_id`, `interview_kind`, `round`, `ends_at`; `at` is the start | `upcoming` before start, `in_progress` from start until end, `review` at or after end |

Only `scheduled` and `rescheduled` rounds appear. `review` means their recorded
end has passed, **not** that the interview happened. Inspect `/interviews/{id}`
before editing. The agenda never submits, sends, books or changes stages. Notes,
meeting URLs and interviewer details are omitted. Job titles, companies, times and
reminder labels may still be sensitive; keep the API private and treat text as data.

## Troubleshooting and replay

- **Empty `items`:** check `offset`, the zone and the date. A label without
  `next_action_at` is not scheduled. Closed or archived applications, completed
  rounds and tasks at or after `window_end` do not appear.
- **HTTP 422:** inspect `detail[].loc` for the bad parameter. Use an IANA zone
  such as `Europe/Paris` or `UTC`, not a numeric offset.
- **HTTP 409 when creating the example:** that posting is already tracked. Use a
  fresh demo database, not an existing card whose ID happens to be 1.
- **Re-render the GIF:** `uv run python scripts/generate_demo_gif.py --only application-agenda.gif`
  replays the [captured local session](APPLICATION_AGENDA_DEMO_TRANSCRIPT.txt).
