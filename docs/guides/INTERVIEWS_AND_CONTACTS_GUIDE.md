# Interviews and Contacts Guide

![Interview rounds and contacts - real terminal session](../../assets/demo/interviews-contacts.gif)

*Recorded from a real session against the seeded demo jobs
([transcript](INTERVIEWS_AND_CONTACTS_DEMO_TRANSCRIPT.txt)), rendered by
`scripts/generate_demo_gif.py`.*

The [application tracker](APPLICATION_TRACKER_GUIDE.md) knows *where* each application
stands. This feature records *who* and *when*: a **contacts book** of the people behind
your applications (recruiters, hiring managers, interviewers, referrers), linked to the
applications they belong to, and **interview rounds** with their kind, start time in your
time zone, duration, place or meeting link, interviewers, status and outcome. Upcoming
interviews are one query away, your calendar app can **subscribe to an iCalendar feed**
of them, they export to **CSV / JSON**, and AI assistants can read them through two
**read-only MCP tools**.

It is local bookkeeping. Nothing here books a meeting, sends an invitation, e-mails a
contact or moves an application on its own: you record what happened, and the tracker
suggests the stage move an interview implies.

## Contents

- [Why it exists](#why-it-exists)
- [Prerequisites](#prerequisites)
- [Quickstart (copy-paste)](#quickstart-copy-paste)
- [Concepts](#concepts)
- [HTTP API reference](#http-api-reference)
- [MCP tools](#mcp-tools)
- [Worked example with real output](#worked-example-with-real-output)
- [Configuration and storage](#configuration-and-storage)
- [How it fits with the rest of the project](#how-it-fits-with-the-rest-of-the-project)
- [Safety and privacy](#safety-and-privacy)
- [Troubleshooting](#troubleshooting)
- [FAQ](#faq)
- [Limitations and roadmap](#limitations-and-roadmap)

## Why it exists

A tracker card that says `interview` does not tell you that the system-design round is on
Wednesday at 10:00 Pacific with the engineering manager, or who referred you. Popular job
trackers keep that next to each application:

| Project | Interviews | Contacts | What this project lacked |
|---|---|---|---|
| [JobSync](https://github.com/Gsync/jobsync) (self-hosted, open source) | A per-job timeline of stages (`JobStage`: stage type, `occurredAt`, `durationMins`, format, location, outcome, notes) with interviewers (`JobStageInterviewer`) | `Contact` (name, title, e-mail, phone, profile link, company, notes) linked to jobs through `JobContact` with a per-job role | No interview rounds or contacts at all: `services/interview_prep.py` and `interview_debrief.py` are text helpers, `interview_rounds.py` an in-memory round tracker |
| [Huntr](https://huntr.co/) | Interview date and time logged on each job card, activities on a timeline | Contact tracking for recruiters and other people per job | The tracker guide listed "no contacts, documents or interview rounds per card" as a limitation |
| [Teal](https://www.tealhq.com/) | Interviews in its job search CRM | Contacts tracker; contacts attached to job applications (for example the hiring manager) | No upcoming-interview view, calendar or export |
| [RFC 5545](https://www.rfc-editor.org/rfc/rfc5545) (iCalendar) | `VEVENT` with UTC or `TZID` times, a stable `UID`, `SEQUENCE` on updates, `STATUS:CANCELLED`, folded and escaped lines | - | Only follow-ups had a calendar feed |

What this feature adds:

- tables `contacts`, `application_contacts`, `interviews` and `interview_interviewers`
  (Alembic migration `b8d4f6a2c913`);
- `/contacts` CRUD and `/applications/{id}/contacts` links with a relationship
  (`recruiter`, `hiring_manager`, `interviewer`, `referrer`, `other`);
- interview rounds under `/applications/{id}/interviews` and across applications under
  `/interviews` (`when=upcoming|past|all`, a window of calendar days in any IANA time
  zone), with a CSV-injection-safe CSV export, JSON and an iCalendar feed;
- `interview_*` and `contact_*` events in the application's append-only timeline, with
  the tracker's `409` protection against lost races;
- stage **suggestions** (never automatic moves) computed from the pipeline state machine;
- read-only MCP tools `list_interviews` and `list_contacts`.

## Prerequisites

- The API running (`uvicorn autoapply_agent.main:app`, see [QUICKSTART.md](../../QUICKSTART.md))
  and at least one tracked application (`POST /applications`).
- An existing database upgraded with `alembic upgrade head` (new databases get the tables
  at startup).
- `curl` and `jq` for the examples. No API keys, no network access.

## Quickstart (copy-paste)

```bash
export CT='content-type: application/json'
# 1. Track a job and add the recruiter to your contacts
curl -s localhost:8000/applications -H "$CT" -d '{"job_id": 1, "stage": "applied"}'
curl -s localhost:8000/contacts -H "$CT" \
  -d '{"name": "Sam Lee", "title": "Technical Recruiter", "company": "Acme Robotics", "email": "sam@acme.example"}'
curl -s -X PUT localhost:8000/applications/1/contacts/1 -H "$CT" -d '{"relationship": "recruiter"}'

# 2. Schedule a round: a start without an offset is wall-clock time in "timezone"
curl -s localhost:8000/applications/1/interviews -H "$CT" \
  -d '{"kind": "technical", "starts_at": "2026-12-09T10:00", "timezone": "America/Los_Angeles", "interviewer_contact_ids": [1]}'

# 3. What is coming up in the next 14 days of my calendar?
curl -s 'localhost:8000/interviews?days=14&timezone=America/Los_Angeles' \
  | jq -r '.[] | "\(.local_start) \(.kind) round \(.round) - \(.application.company)"'

# 4. Record the result, then subscribe a calendar app to the feed
curl -s -X PATCH localhost:8000/interviews/1 -H "$CT" -d '{"status": "completed", "outcome": "advanced"}'
curl -s localhost:8000/interviews/calendar.ics
```

## Concepts

### Contacts and relationships

A contact is a person: `name` (required), `title`, `company`, `email`, `phone`,
`profile_url` (any public profile or personal page, http/https only), `notes` and `tags`.
Linking a contact to an application records how that person relates to **that**
application, one relationship per pair: `recruiter`, `hiring_manager`, `interviewer`,
`referrer` or `other`, plus an optional one-line `note`. The same recruiter can be linked
to several applications with different relationships.

### Interview rounds

| Field | Values |
|---|---|
| `kind` | `recruiter_screen`, `phone`, `technical`, `take_home`, `onsite`, `panel`, `final`, `other` |
| `round` | 1-50; defaults to one past the application's highest round (after round 50, send one: `422 round_limit`) |
| `status` | `scheduled`, `rescheduled` (still happening, at a new time), `completed`, `cancelled`, `no_show` |
| `outcome` | `pending`, `advanced`, `rejected`, `offer` |

`advanced` and `offer` need `status=completed`; `rejected` needs `completed`, `cancelled`
or `no_show` (a cancelled onsite because the role was filled is `cancelled` +
`rejected`); `pending` fits every status. Anything else is a `422`.

Prefer `status=cancelled` over deleting a called-off round: it stays in the history and
subscribed calendars see the cancellation. Delete only entries made by mistake.

### Time zones and daylight saving

An interview stores its start as a **UTC instant** plus the **IANA time zone** you
scheduled it in. Every response shows both: `starts_at` / `ends_at` in UTC and
`local_start` / `local_end` as wall-clock time with the offset in force that day.

- `starts_at` **with** an offset (`2026-12-09T18:00:00Z`, `2026-12-09T10:00-08:00`) is
  that exact instant.
- `starts_at` **without** an offset (`2026-12-09T10:00`) is wall-clock time in
  `timezone` (default `UTC`). This is different from the rest of the API, where a naive
  time means UTC: an interview is booked in someone's local time.
- A wall-clock time that does not exist because clocks spring forward (02:30 on
  2027-03-14 in Los Angeles) is a `422 local_time_nonexistent`. A time that happens twice
  when clocks fall back (01:30 on 2026-11-01) is its **first** occurrence; send an offset
  (`-08:00`) for the second.
- Changing `timezone` with `PATCH` needs `starts_at` in the same request, so it is always
  explicit whether the instant or the wall-clock time moves.

### Upcoming and past windows

`GET /interviews` takes `when`:

| `when` | Interviews | Order |
|---|---|---|
| `upcoming` (default) | Starting now or later **and** `scheduled` or `rescheduled` | Soonest first |
| `past` | Started before now, any status | Most recent first |
| `all` | Every interview | Earliest first |

`days` limits the window to whole **calendar days** of `timezone`, today included:
`upcoming` ends at the start of local day *today + days*, `past` starts at the start of
local day *today - days + 1* and `all` does both. Because days are local, a seven-day
window across a daylight-saving change is 167 or 169 hours long and still ends at local
midnight. The window applied is returned in the `X-Window-Start` / `X-Window-End`
headers.

### Stage suggestions (no automatic moves)

Scheduling an interview never changes the application's stage. Each interview carries a
`stage_suggestion` when the pipeline lags behind it, computed with the tracker's own
state machine:

| The interview | Suggests | Example `path` from `saved` |
|---|---|---|
| scheduled, rescheduled or completed | `interview` | `["applied", "interview"]` |
| `outcome: offer` | `offer` | `["applied", "interview", "offer"]` |
| `outcome: rejected` | `rejected` | `["rejected"]` |

It is `null` when the application is already there (or further), in a final stage, or the
round was cancelled or a no-show with no decision. Apply it yourself, one
`PATCH /applications/{id} {"stage": ...}` per element of `path`; each move is validated
and recorded like any other.

### Timeline events

Every change lands in the application's append-only timeline
(`GET /applications/{id}/events`), next to stage moves and follow-ups:

| Event | `changes` |
|---|---|
| `interview_scheduled` | `interview_id` and the initial value of every recorded field that is set (`round`, `kind`, `title`, `starts_at`, `timezone`, `duration_minutes`, `location`, `meeting_url`, `status`, `outcome`) plus `interviewer_contact_ids` |
| `interview_updated` | `interview_id` and `{field: {from, to}}` for the time, zone, duration, place, status, outcome, round, kind, title or interviewers |
| `interview_deleted` | `interview_id`, `round`, `kind`, `starts_at`, `status`, `outcome` |
| `contact_linked` / `contact_unlinked` | `contact_id`, `name`, `relationship` and the link's `note` when set |
| `contact_updated` | `contact_id`, `name` and `{from, to}` for `relationship` / `note` |

Editing interview `notes` alone records no event (notes are a scratchpad, like the
application's). Each recorded interview change also bumps the interview's `sequence`,
which becomes the calendar `SEQUENCE`.

### Concurrent requests

Every write that records an event takes the application's next timeline sequence, so
when two requests change the same application at once, the one that loses is a
`409 application was changed by another request; retry` and records nothing (exactly
like `PATCH /applications/{id}`). A request whose interview, link or contact was removed
by another request meanwhile gets the usual `404`, and a contact is never deleted while a
link or interviewer row that another request just wrote still uses it. Edits that record
no event (`notes` alone, and contact fields) are last-write-wins, like the application's
`notes`.

## HTTP API reference

Errors use the tracker's shapes: `{"detail": "..."}` for `404` / `409` and FastAPI's list
(`{"detail": [{"type", "loc", "msg", "input"}]}`) for `422`. Ids must be 1 to 2^63-1.
Unknown body fields are `422`. Text fields are trimmed (blank becomes `null`); one-line
fields refuse line breaks and every field refuses other control characters.

### Contacts

| Method | Path | Description |
|---|---|---|
| `POST` | `/contacts` | Add a contact → `201` + `Location` |
| `GET` | `/contacts` | List with filters and paging (`X-Total-Count`) |
| `GET` | `/contacts/{contact_id}` | One contact with notes, linked applications and interviews |
| `PATCH` | `/contacts/{contact_id}` | Change fields; omitted are kept, `null` clears (not `name`) |
| `DELETE` | `/contacts/{contact_id}` | `204`; `409` while it is linked to an application or listed as an interviewer |

Contact fields:

| Field | Limits |
|---|---|
| `name` | Required, 1-200 characters, one line |
| `title`, `company` | ≤ 200 / ≤ 256 characters, one line |
| `email` | ≤ 254; `local@domain.tld` (ASCII), the domain is lower-cased |
| `phone` | ≤ 40; digits with `+`, spaces, `( ) . - /`, at least three digits, optional `x 12` / `ext. 12` |
| `profile_url` | ≤ 1024; absolute `http`/`https` URL with a host, no spaces, no `user:password@` |
| `notes` | ≤ 5,000 characters, multi-line |
| `tags` | ≤ 20 tags of 1-40 characters (letters, digits, `-`, `_`, `.`, `+`); lower-cased, inner spaces become `-`, duplicates dropped |

Responses add `id`, `created_at`, `updated_at`, `applications` (each link:
`application_id`, `relationship`, `note`, `linked_at`, `stage`, `archived`, `job_id`,
`job_title`, `company`) and `interview_ids` (interviews the contact is on).

`GET /contacts` parameters:

| Parameter | Default | Meaning |
|---|---|---|
| `q` | - | Space-separated terms (≤ 200 characters); each must match the name, title, company, e-mail or notes |
| `company` | - | Case-insensitive substring (≤ 256) |
| `tag` | - | Contacts with this tag (normalized like stored tags) |
| `application_id` | - | Contacts linked to this application |
| `relationship` | - | Contacts linked with this relationship (to any application, or to `application_id`) |
| `sort` | `name` | `name` (A-Z, case-insensitive), `updated` or `created` (newest first); `id` breaks ties |
| `limit`, `offset` | 50, 0 | `limit` 1-500 |

### Contacts of an application

| Method | Path | Description |
|---|---|---|
| `GET` | `/applications/{id}/contacts` | Linked contacts (oldest link first): `application_id`, `contact_id`, `relationship`, `note`, `linked_at`, `updated_at`, `contact` (no notes) |
| `PUT` | `/applications/{id}/contacts/{contact_id}` | Body `{"relationship": ..., "note": ...}`: `201` when the link is new, `200` when it existed. Repeating the same relationship and note records nothing; a change records `contact_updated`; a `PUT` without `note` clears it |
| `DELETE` | `/applications/{id}/contacts/{contact_id}` | `204`; the contact stays in the book. `404 contact is not linked to this application` |

`note` is ≤ 500 characters, one line. Unknown application or contact: `404`
(`application not found` / `contact not found`).

### Interviews

| Method | Path | Description |
|---|---|---|
| `POST` | `/applications/{id}/interviews` | Record a round → `201` + `Location: /interviews/{interview_id}` |
| `GET` | `/applications/{id}/interviews` | Every round of one application (archived included), earliest first |
| `GET` | `/interviews` | Across applications: `when`, `days`, filters, paging |
| `GET` | `/interviews/{interview_id}` | One interview |
| `PATCH` | `/interviews/{interview_id}` | Reschedule, re-staff or record the result |
| `DELETE` | `/interviews/{interview_id}` | `204`; records `interview_deleted` |
| `GET` | `/interviews/export?format=csv\|json` | Attachment download |
| `GET` | `/interviews/calendar.ics` | iCalendar feed |

Interview fields (`POST`; `PATCH` takes any of them):

| Field | Default | Limits |
|---|---|---|
| `kind` | required | See [Concepts](#interview-rounds) |
| `starts_at` | required | ISO-8601; with an offset an instant, without one wall-clock time in `timezone`; between 2000-01-01 and 730 days from now |
| `timezone` | `UTC` | IANA name (≤ 64), e.g. `America/Los_Angeles`, `Europe/Berlin` |
| `duration_minutes` | 60 | 1-10,080 (a week, for take-home windows) |
| `round` | next | 1-50; automatic numbering stops at 50 (`422 round_limit`) |
| `title` | null | ≤ 200, one line (shown in the calendar title) |
| `location` | null | ≤ 300, one line |
| `meeting_url` | null | ≤ 1024, absolute `http`/`https` URL, no credentials |
| `status`, `outcome` | `scheduled`, `pending` | Must be consistent (see above) |
| `notes` | null | ≤ 10,000, multi-line; never in the calendar or logs |
| `interviewer_contact_ids` | `[]` | ≤ 20 contact ids, duplicates dropped, order kept; unknown id → `404 interviewer contact N not found` |

`PATCH` rules: send at least one field; `null` clears `title`, `location`, `meeting_url`
and `notes` but is a `422 field_not_nullable` for the others (send `[]` to clear the
interviewers); `timezone` needs `starts_at` in the same request
(`422 timezone_without_start`); a naive `starts_at` is read in the new `timezone`, or in
the interview's zone. Changes other than `notes` bump `sequence` and record one
`interview_updated` event.

Interview object: `id`, `application_id`, `round`, `kind`, `title`, `status`,
`outcome`, `starts_at`, `ends_at` (UTC), `timezone`, `local_start`, `local_end`
(wall-clock time with offset; minutes, or seconds when the start has them), `duration_minutes`, `location`,
`meeting_url`, `notes`, `interviewer_contact_ids`, `interviewers` (`id`, `name`, `title`,
`company`), `sequence`, `created_at`, `updated_at`, `application` (`id`, `stage`,
`archived`, `job_id`, `job_title`, `company`, `job_url`) and `stage_suggestion`
(`current_stage`, `suggested_stage`, `path`, or `null`).

`GET /interviews` parameters (also taken by the export and the calendar):

| Parameter | Default | Meaning |
|---|---|---|
| `when` | `upcoming` (export and calendar: `all`) | `upcoming`, `past` or `all` (see [windows](#upcoming-and-past-windows)) |
| `days` | - | 1-366 calendar days of `timezone`, today included |
| `timezone` | `UTC` | IANA zone whose days `days` counts (`422 timezone_invalid` otherwise) |
| `status`, `kind`, `outcome` | all | Repeat for several: `?status=scheduled&status=rescheduled` |
| `application_id` | - | One application's rounds |
| `contact_id` | - | Rounds this contact interviews on |
| `include_archived` | false | Include rounds of archived applications |
| `limit`, `offset` | 50, 0 | `limit` 1-500 (export: optional cap 1-100,000; calendar: 1-10,000, default 1,000, keeping the nearest rounds) |

### Export

`GET /interviews/export?format=csv|json` returns `interviews-<UTC time>.csv` or `.json`
with `X-Total-Count`. CSV columns: `interview_id, application_id, job_id, job_title,
company, stage, round, kind, title, status, outcome, starts_at, ends_at, timezone,
local_start, duration_minutes, location, meeting_url, interviewers,
interviewer_contact_ids, sequence, created_at, updated_at, notes`. Every cell is quoted,
text cells starting with `=`, `+`, `-`, `@`, tab or carriage return get a leading `'` (the
OWASP rule shared with the job and application exports) and links are http(s) only.
JSON is an array of interview objects.

### Calendar feed

`GET /interviews/calendar.ics` is an RFC 5545 calendar named `<APP_NAME> interviews` with
one `VEVENT` per interview: upcoming rounds soonest first, then past rounds most recent
first, so its `limit` drops the oldest history and the most distant rounds, never the next
ones:

| Property | Value |
|---|---|
| `UID` | Derived from the interview's API URL, so it never changes when you edit the interview |
| `DTSTART` / `DTEND` | UTC (`...Z`): every calendar app shows them in your own zone |
| `SUMMARY` | `<Kind> (round N)[: title] - <job title> at <company>` |
| `DESCRIPTION` | Local time and zone, status and outcome, application stage, interviewers (name and title), location, meeting, posting and API links |
| `LOCATION` / `URL` | The location (else the meeting link) / the meeting link |
| `STATUS` | `CONFIRMED`, or `CANCELLED` for cancelled rounds (they stay in the feed so subscribers drop them) |
| `SEQUENCE` | The interview's `sequence`: it grows with every recorded change, so updates replace the event |
| `TRANSP` | `OPAQUE` (blocks time); cancelled rounds are `TRANSPARENT` |
| `CREATED` / `LAST-MODIFIED` | When the interview was recorded / the latest change of the interview, its application (the stage shown) or an interviewer (name and title shown) |

TEXT values are escaped (`\`, `;`, `,`, line breaks), other control characters dropped and
lines folded at 75 octets without splitting UTF-8 characters, exactly like the follow-up
feed. Notes, e-mail addresses and phone numbers are never included, and neither are
links that embed credentials (`https://user:password@...`). Subscribe through one stable
base URL (UIDs derive from it).

### Errors

| Status | When | Example `detail` |
|---|---|---|
| `404` | Unknown application, interview, contact or interviewer, or no such link | `"interview not found"`, `"interviewer contact 42 not found"` |
| `409` | Another request changed the application meanwhile (nothing from this one is recorded; retry; see [concurrent requests](#concurrent-requests)) | `"application was changed by another request; retry"` |
| `409` | Deleting a contact that is still linked or an interviewer | `"contact 2 is still linked to 1 application and listed as an interviewer on 2 interviews; ..."` |
| `422` | Invalid input | types `timezone_invalid`, `local_time_nonexistent`, `starts_at_range`, `round_limit`, `url_invalid`, `email_invalid`, `phone_invalid`, `tag_invalid`, `text_blank`, `text_control_characters`, `interview_outcome_status`, `timezone_without_start`, `field_not_nullable`, `update_empty`, `name_required`, `extra_forbidden`, plus FastAPI's own (`enum`, `string_too_long`, `greater_than_equal` ...) |

## MCP tools

The [MCP server](MCP_SERVER_GUIDE.md) exposes both read-only (SQLite connections run
`PRAGMA query_only`; no tool schedules, edits, links or messages anyone):

| Tool | Arguments | Returns |
|---|---|---|
| `list_interviews` | `when` (default `upcoming`), `days`, `timezone`, `status` / `kind` / `outcome` (arrays), `application_id`, `contact_id`, `include_archived`; `limit` (default 10, max 50), `offset` | `total`, paging, `when`, `timezone`, `window_start` / `window_end` and the interviews (notes cut to a 280-character preview, `notes_truncated`, `stage_suggestion`) |
| `list_contacts` | `q`, `company`, `tag`, `application_id`, `relationship`, `sort`; `limit`, `offset` | `total`, paging, `sort` and the contacts with their linked applications, `interview_ids` and a notes preview |

Example prompts: "What interviews do I have in the next 7 days in my time zone
(America/New_York)?", "Who is the recruiter for application 3?", "Which applications
have an interview but are still marked applied?". To change anything, use the HTTP API.

## Worked example with real output

From the [recorded session](INTERVIEWS_AND_CONTACTS_DEMO_TRANSCRIPT.txt) (seeded demo
jobs, API on port 8792): two applications, three contacts, a system-design round in Los
Angeles, a phone screen booked in Berlin time and an onsite.

```text
$ curl -s localhost:8792/applications/1/interviews -H "$CT" -d '{"kind": "technical", "title": "System design", "starts_at": "2026-12-09T10:00", "timezone": "America/Los_Angeles", "meeting_url": "https://meet.example.com/acme-sd", "interviewer_contact_ids": [2]}' | jq -c '{id, round, starts_at, local_start, stage_suggestion}'
{"id":1,"round":1,"starts_at":"2026-12-09T18:00:00Z","local_start":"2026-12-09T10:00-08:00","stage_suggestion":{"current_stage":"applied","suggested_stage":"interview","path":["interview"]}}
$ curl -s localhost:8792/applications/2/interviews -H "$CT" -d '{"kind": "phone", "starts_at": "2026-12-10T17:00", "timezone": "Europe/Berlin", "duration_minutes": 30, "interviewer_contact_ids": [3]}' | jq -c '{id, kind, starts_at, local_start}'
{"id":2,"kind":"phone","starts_at":"2026-12-10T16:00:00Z","local_start":"2026-12-10T17:00+01:00"}
$ curl -s localhost:8792/applications/1/interviews -H "$CT" -d '{"kind": "onsite", "starts_at": "2027-03-14T02:30", "timezone": "America/Los_Angeles"}' | jq -r '.detail[0] | "\(.type): \(.msg)"'
local_time_nonexistent: 2027-03-14T02:30 does not exist in America/Los_Angeles (clocks spring forward); pick another time or give a UTC offset
$ curl -s 'localhost:8792/interviews?days=14&timezone=America/Los_Angeles' | jq -r '.[] | "#\(.id) \(.local_start)  \(.kind) round \(.round) · \(.application.company) · with \([.interviewers[].name] | join(", "))"'
#1 2026-12-09T10:00-08:00  technical round 1 · Acme Robotics · with Priya Nair
#2 2026-12-10T17:00+01:00  phone round 1 · Hooli · with Jonas Weber
#3 2026-12-15T09:30-08:00  onsite round 2 · Acme Robotics · with Priya Nair, Sam Lee
```

Recording the result suggests the stage move; the user applies it:

```text
$ curl -s -X PATCH localhost:8792/interviews/1 -H "$CT" -d '{"status": "completed", "outcome": "advanced"}' | jq -c '{status, outcome, sequence, stage_suggestion}'
{"status":"completed","outcome":"advanced","sequence":1,"stage_suggestion":{"current_stage":"applied","suggested_stage":"interview","path":["interview"]}}
$ curl -s -X PATCH localhost:8792/applications/1 -H "$CT" -d '{"stage": "interview"}' | jq -c '{stage, allowed_stages}'
{"stage":"interview","allowed_stages":["offer","rejected"]}
$ curl -s localhost:8792/applications/1/events | jq -r '.[] | "\(.sequence) \(.event_type) \(.to_stage // (.changes | del(.interview_id, .contact_id, .timezone, .meeting_url) | tojson))"'
1 tracked applied
2 contact_linked {"name":"Sam Lee","relationship":"recruiter"}
3 contact_linked {"name":"Priya Nair","relationship":"hiring_manager"}
4 interview_scheduled {"round":1,"kind":"technical","title":"System design","starts_at":"2026-12-09T18:00:00Z","duration_minutes":60,"status":"scheduled","outcome":"pending","interviewer_contact_ids":[2]}
5 interview_scheduled {"round":2,"kind":"onsite","starts_at":"2026-12-15T17:30:00Z","duration_minutes":240,"location":"Acme HQ, 500 Market St; Floor 12","status":"scheduled","outcome":"pending","interviewer_contact_ids":[2,1]}
6 interview_updated {"status":{"from":"scheduled","to":"completed"},"outcome":{"from":"pending","to":"advanced"}}
7 stage_changed interview
```

The Berlin phone screen was then cancelled; the feed keeps it as `STATUS:CANCELLED` with
a higher `SEQUENCE`, so a subscribed calendar removes it:

```text
$ curl -s localhost:8792/interviews/calendar.ics | perl -0pe 's/\r\n //g; s/\r//g' | grep -E '^(DTSTART|SUMMARY|STATUS|SEQUENCE)'
DTSTART:20261209T180000Z
SUMMARY:Technical interview (round 1): System design - Senior Python Engineer at Acme Robotics
STATUS:CONFIRMED
SEQUENCE:1
DTSTART:20261210T160000Z
SUMMARY:Phone interview (round 1) - Data Engineer at Hooli
STATUS:CANCELLED
SEQUENCE:1
DTSTART:20261215T173000Z
SUMMARY:Onsite interview (round 2) - Senior Python Engineer at Acme Robotics
STATUS:CONFIRMED
SEQUENCE:0
$ curl -s -X DELETE localhost:8792/contacts/2 -w '  HTTP %{http_code}\n'
{"detail":"contact 2 is still linked to 1 application and listed as an interviewer on 2 interviews; unlink it from those applications and remove it from those interviews' interviewer_contact_ids first"}  HTTP 409
```

## Configuration and storage

- No new settings. The feed is named `<APP_NAME> interviews` (`APP_NAME` already exists).
- Tables: `contacts` (index on `name`), `application_contacts` (unique
  `(application_id, contact_id)`, index on `contact_id`), `interviews` (indexes on
  `starts_at` and `(application_id, starts_at)`) and `interview_interviewers` (unique
  `(interview_id, contact_id)`, index on `contact_id`).
- New databases: created at app startup like every other table.
- Existing databases: `alembic upgrade head` applies `b8d4f6a2c913`;
  `alembic downgrade f5c8a2d71b39` drops the four tables and their data. Applications and
  their timelines stay: this feature's `interview_*` / `contact_*` events become
  `note_added` events whose `note` is the original type (their `changes` are kept), so the
  previous version can still read every timeline. The migration is idempotent, so a
  database created by app startup and stamped at the baseline upgrades cleanly.
- `contacts` and `interviews` use SQLite `AUTOINCREMENT`: the id of a deleted interview
  (its calendar UID) or contact (a saved link or timeline reference) is never reused, even
  after a downgrade: the downgrade keeps both id counters in `sqlite_sequence`, so the
  tables continue from them when a new upgrade or app startup creates them again (the
  upgrade also checks the ids the kept timeline events mention).

## How it fits with the rest of the project

- **Application tracker**: interviews and links belong to tracked applications and are
  recorded in the same append-only timeline; the stage stays under your control and the
  `stage_suggestion` uses the tracker's state machine. Archived applications hide their
  interviews unless `include_archived=true`.
- **Follow-up calendar**: `GET /applications/calendar.ics` (follow-ups, free time) and
  `GET /interviews/calendar.ics` (interviews, busy time) share the iCalendar code; subscribe
  to both.
- **Interview preparation helpers**: the offline text helpers
  (`services/interview_prep.py`, `interview_debrief.py`, `phone_screen_agenda.py`) prepare
  for or summarize a round; this feature records when the round happens and how it went.
- **Assistants**: `list_interviews` and `list_contacts` read the same queries as
  `GET /interviews` and `GET /contacts`. An assistant (for example on GPT-6.2 Sol, Claude
  Opus 5.5, Gemini 4 Neon or Kimi K3.1 Pro) can answer "what is on my calendar this week"
  without write access.

## Safety and privacy

- Local bookkeeping only: no endpoint sends an invitation, books a meeting, e-mails or
  messages a contact, or moves an application's stage on its own.
- Contacts are personal data about other people. They stay in your database; logs carry
  ids, event types and sequences only, never names, notes, e-mail addresses or phone
  numbers. The calendar feed shows interviewer names and titles, never notes, e-mail
  addresses or phone numbers.
- Like the rest of the API, these routes have no authentication of their own: keep the API
  on localhost or behind your own proxy, and only connect the MCP server to assistants you
  would show your contacts to.
- Links are validated as absolute http(s) URLs without credentials and re-checked before
  they are written to the calendar or a CSV cell; CSV cells are neutralized against
  formula injection.
- Input is validated at the boundary: IANA zone names, daylight-saving gaps, date range,
  durations, enums, consistent status and outcome, lengths and control characters.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `422 local_time_nonexistent` | The wall-clock time falls in a spring-forward gap; pick another time or send an explicit offset. |
| The interview shows one hour off | A naive `starts_at` is read in `timezone`, not UTC. Check `timezone`, or send an offset (`...-08:00` / `...Z`). |
| `422 timezone_without_start` | `PATCH` changed `timezone` alone; send `starts_at` too, so it is clear which wall-clock time you mean. |
| `422 interview_outcome_status` | `advanced` / `offer` need `status=completed`; `rejected` needs `completed`, `cancelled` or `no_show`. Send both fields together. |
| `404 interviewer contact N not found` | Create the person with `POST /contacts` first, then use its `id`. |
| `409 application was changed by another request` | Two writes raced on the same application; nothing from yours was recorded. Repeat it. |
| `409 contact N is still linked ...` | Unlink it (`DELETE /applications/{id}/contacts/{contact_id}`) and remove it from interviews (`PATCH /interviews/{id}` with the remaining `interviewer_contact_ids`). |
| An interview is missing from `GET /interviews` | `when=upcoming` shows future `scheduled` / `rescheduled` rounds only; use `when=all`. Archived applications need `include_archived=true`. |
| The calendar shows a cancelled round | It is marked `STATUS:CANCELLED`; most apps hide or strike it through. Delete the interview if it was a mistake. |
| `no such table: interviews` | An old database: run `alembic upgrade head`. |
| `422 timezone_invalid` for every zone but `UTC` | The machine has no IANA time zone database (Windows, minimal containers): install the `tzdata` Python package or the OS time zone data. `UTC` works without it, and the API and MCP server start either way. |

## FAQ

**Does scheduling an interview move my application to `interview`?** No. The response's
`stage_suggestion` tells you the legal moves; you make them with `PATCH /applications/{id}`.

**How do I reschedule?** `PATCH /interviews/{id}` with the new `starts_at` (and
`status: rescheduled` if you want to remember that it moved). The timeline keeps the old
and new time, and the calendar event is updated in place (same UID, higher `SEQUENCE`).

**Can one person be on several applications?** Yes: link the same contact to each
application, with a relationship per application.

**Do I have to link interviewers to the application?** No. Interviewers are any contacts;
link them too if you want them listed under the application's contacts.

**Why are calendar times in UTC?** UTC `DTSTART`/`DTEND` need no `VTIMEZONE` definitions
and every calendar app converts them to your zone; the description states the local time
in the interview's own zone.

**Is there a separate contacts export?** Not yet; `GET /contacts` returns JSON and
`list_contacts` serves assistants.

## Limitations and roadmap

- Single user, no authentication of its own (like the rest of the API).
- No invitations, reminders or two-way calendar sync: the feed is read-only and calendar
  apps poll it (`REFRESH-INTERVAL` one hour).
- One relationship per application and contact; contacts are not de-duplicated
  automatically (no merge yet).
- Calendar events use UTC times rather than `TZID` with `VTIMEZONE` blocks.
- No CSV import of contacts, no contacts export and no per-contact interaction log
  ("last contacted") yet.
- `GET /applications/{id}` keeps its shape; an application's rounds and contacts are under
  `/applications/{id}/interviews` and `/applications/{id}/contacts`, and its history under
  `/events`.
- Optional LLM summaries of interview notes (for example with GPT-6.2 Sol, Claude Opus 5.5
  or Gemini 4 Neon) are not part of this feature; scheduling and suggestions stay
  deterministic.
