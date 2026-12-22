# Find time for another interview

Someone asks for 45 minutes between 09:00 and noon. Rather than trying one
candidate start at a time, ask `GET /interviews/availability` for **all the gaps
that fit**. Choose a time inside a gap and check your own calendar before replying.
The search neither reserves a slot nor contacts anyone.

![A tracker with three fictional rounds returns two windows for 45 minutes, one for 60 and none for 75](../../assets/demo/interview-availability.gif)

## Try it without a server or personal data

From the repository root with Python 3.11+ and `uv`:

```bash
uv sync --extra dev --frozen
uv run --offline --frozen python scripts/demo_interview_availability.py
```

The demo uses the real FastAPI routes in process. It creates one fictional job
and application in **in-memory SQLite** and records three rounds for December 10,
2026 (UTC). The database disappears on exit. There is no network request or
access to your tracker. To regenerate the [transcript](INTERVIEW_AVAILABILITY_DEMO_TRANSCRIPT.txt)
and GIF, repeat the second command with `--render`.

| Recorded round | What it changes in the 09:00–12:00 search |
|---|---|
| 08:30–09:15, scheduled | Already in progress at 09:00, so the first gap starts at 09:15. |
| 10:00–11:00, rescheduled | Ends the first gap at 10:00 and leaves an hour after 11:00. |
| 11:30–12:00, cancelled | Does not split the last hour. |

## Query your tracker

Use your running [interview tracker](INTERVIEWS_AND_CONTACTS_GUIDE.md). No new
setting or migration is required. To run a local server after setup, select your
tracker's `DATABASE_URL` and run:

```bash
ENABLE_WORKER=false ENABLE_SCHEDULER=false LLM_ENABLE_ENRICHMENT=false \
  uv run --offline --frozen uvicorn autoapply_agent.main:app --host 127.0.0.1 --port 8000
```

In another terminal, change the dates and duration to the range you can offer.
Use `--data-urlencode` so the `+` in positive offsets survives URL decoding.

```bash
curl -sS -G http://127.0.0.1:8000/interviews/availability \
  --data-urlencode 'start=2026-12-10T09:00:00Z' \
  --data-urlencode 'end=2026-12-10T12:00:00Z' \
  --data-urlencode 'duration_minutes=45'
```

With the demo's rounds, the `200` response is:

```json
[
  {"starts_at": "2026-12-10T09:15:00Z", "ends_at": "2026-12-10T10:00:00Z"},
  {"starts_at": "2026-12-10T11:00:00Z", "ends_at": "2026-12-10T12:00:00Z"}
]
```

These are entire free intervals, earliest first, **not** a list of fixed starts.
For a 45-minute round you could offer 09:15, or any start from 11:00 through
11:15 inclusive. A 60-minute request keeps only the second window. A 75-minute
request returns `[]`. Your tracker can differ: the demo does not populate it.

## Parameters and time rules

All three query parameters are required.

| Parameter | Accepted value |
|---|---|
| `start` | Inclusive ISO 8601 timestamp with `T` and `Z` or a numeric UTC offset; no earlier than `2000-01-01T00:00:00Z`. |
| `end` | Exclusive timestamp in the same format, after `start` and at most 366 elapsed days later. |
| `duration_minutes` | Minimum continuous time needed, an integer from 1 to 10,080 (seven days). |

- Times are compared in UTC. For example, on the Los Angeles fall-back day,
  `2026-11-01T01:30:00-07:00` to `2026-11-01T01:30:00-08:00` is **60 minutes**.
  Supply the correct offset at each end; the endpoint does not infer an IANA zone.
- Only `scheduled` and `rescheduled` rounds on **unarchived** applications block
  time, across all application stages, as in the interview list. `completed`,
  `cancelled` and `no_show` do not. The explicit range can include past dates.
- Overlapping, nested and touching rounds block one continuous interval. A round
  ending exactly at `start` or starting exactly at `end` takes no time away.
  Gaps exactly as long as the requested duration qualify.
- `[]` means no gap fits, including when the search itself is too short. Widen
  the range or reduce the duration. With no blocking rounds, the entire range
  is returned if it fits. For `422`, check `detail[].loc` for the invalid query
  field. Include both offsets, check the UTC order and split very long searches.

## What “available” means

The [Cal.com slots API](https://cal.com/docs/api-reference/v2/slots/get-available-time-slots-for-an-event-type)
is a reference for searching by range and duration. This local search does not
call it or implement event-type booking rules. The [agenda](APPLICATION_AGENDA_GUIDE.md)
shows tasks; the interview calendar feed exports rounds. Neither follow-ups nor
external events, other people's calendars, working hours, travel or preparation
time are checked here. Search one suitable working period at a time and allow
your own buffers.

The response contains only UTC boundaries, never job or contact details, notes,
links or IDs. Even gaps can reveal a schedule, so share only the times you choose.
No application, timeline or interview changes on a read. Refresh before proposing
a time: another edit can make a previous result stale.
