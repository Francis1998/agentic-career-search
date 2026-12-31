# Closed postings: is the job still listed?

A company takes a posting down and you keep preparing for it. When a run reads a Greenhouse or
Lever board, it also gets the vendor's complete list of that board. The app now remembers which
postings each list had, so two read-only requests can tell you what has changed:

- `GET /applications/postings` lists the applications you track whose posting is gone;
- `GET /jobs/lifecycle` lists the postings of those boards with status, history and reposts.

They use recorded runs only. They fetch nothing, and they never move or archive an application.

![Three months of runs: a posting is unknown after one list without it, gone after the second, and later listed again under two new ids](../../assets/demo/closed-postings.gif)

## Try it without a server

```bash
uv sync --extra dev --frozen
uv run --offline --frozen python scripts/demo_closed_postings.py
```

The script runs the real worker, Lever adapter and API in process. Only the board's answers and
the clock are simulated. The [transcript](CLOSED_POSTINGS_DEMO_TRANSCRIPT.txt) and the GIF above
are its output; `--render` regenerates both.

## Set it up

1. If you manage the schema with Alembic, run `alembic upgrade head` (revision `c9e1b7d4a628`).
   Otherwise the API creates the three new tables when it starts.
2. Configure each board by its plain address, without a filter:
   - `https://jobs.lever.co/{company}` or `https://jobs.eu.lever.co/{company}`
   - `https://boards.greenhouse.io/{company}`, `https://job-boards.greenhouse.io/{company}` or
     `https://boards.greenhouse.io/embed/job_board?for={company}`
3. Read it regularly, for example with a daily [run schedule](RUN_SCHEDULES_GUIDE.md).

Recording starts with the first run after the upgrade. A posting must be on at least one recorded
list before it can be reported as gone, so a job that was already closed by then stays `unknown`.
An application that you tracked before the upgrade is checked once a list has a posting with the
same id and the same address as its job.

## Which of my applications point to a closed posting?

```bash
curl -sS localhost:8000/applications/postings
```

```json
{
  "total": 2,
  "checked": 2,
  "counts": {"open": 1, "gone": 1, "unknown": 0},
  "applications": [
    {
      "application_id": 2,
      "stage": "applied",
      "job_id": 1,
      "title": "Data Engineer",
      "company": "acme",
      "url": "https://jobs.lever.co/acme/a1",
      "status": "gone",
      "reason": "missing",
      "posting": {
        "id": 1,
        "board": "https://api.lever.co/v0/postings/acme",
        "external_id": "a1",
        "title": "Data Engineer",
        "company": "acme",
        "location": "Remote",
        "url": "https://jobs.lever.co/acme/a1",
        "status": "gone",
        "reason": "missing",
        "first_seen_at": "2026-10-01T09:00:00Z",
        "last_seen_at": "2026-10-01T09:00:00Z",
        "reads_seen": 1,
        "missed_reads": 2,
        "gone_since": "2026-10-08T09:00:00Z",
        "checked_at": "2026-10-10T09:00:00Z",
        "came_back": 0,
        "times_listed": 1,
        "first_listed_at": "2026-10-01T09:00:00Z",
        "relisted_url": null
      }
    }
  ]
}
```

Look at `counts` too: an empty list with many `unknown` does not mean that everything is still
listed. `?status=unknown` shows those, with the reason for each.

By default the stages `saved`, `applied` and `interview` are checked. Repeat `stage` to choose
others (`?stage=offer&stage=applied`). Archived applications are left out. The furthest stage
comes first; `limit` (1–200, default 50) and `offset` page through the rest. A gone posting does not mean that you were rejected: companies also take a posting
down when they have enough candidates. That is why the app leaves the stage to you.

## What the statuses mean

| Status | Meaning |
|---|---|
| `open` | The latest complete list of the board had it. |
| `gone` | A complete list had it, and at least two later ones did not. At least one hour lies between the first and the last of those. |
| `unknown` | Neither can be shown. |

| `reason` | Status | Meaning |
|---|---|---|
| `listed` | `open` | See above. |
| `missing` | `gone` | See above. `gone_since` is the first list without it. |
| `missing_unconfirmed` | `unknown` | The latest list lacks it, but the rule for `gone` is not met yet. |
| `board_not_read_anymore` | `unknown` | You changed the address of the source, and no other source reads that board. |
| `never_on_a_complete_list` | `unknown` | No recorded list is known to have had this job. `posting` is `null`. This is the answer for every other source type. |

A status is as old as its evidence: `checked_at` is the latest complete list of the board. If you
stop running a source, its postings keep their last status.

### What counts as evidence

A wrong "gone" costs you a job, and a wrong "unknown" costs you one click. So presence and
absence both come from one place, the vendor's own list of the whole board. The page that the
jobs are captured from is not used, because a page can be filtered, cut off, or redirected. A
list is recorded only if all of this holds:

- the source has one of the plain addresses above;
- the list endpoint itself answered with a plain `200`: no error, no redirect, no partial content
  and no link to further pages;
- every entry of the list could be read and has its own id. Greenhouse also states the number of
  its jobs, and that number must match;
- all postings belong to this board, and so do all jobs that were read from the board's page;
- the list has every job that was read from the page;
- the list has at least one posting. A board that was moved or closed can answer with an empty
  list too.

A recorded list proves that its postings were listed. It proves that another posting was *not*
listed only if its run ended as `completed`, and only if it was both read and stored after the
last list that had the posting. So overlapping runs, or a clock that is set back, prove nothing.

`MAX_JOBS_PER_SOURCE` limits the captured jobs, not the list. The `query` of a run changes scores
only. If a list cannot be stored, the run keeps its jobs and logs `board_list_not_recorded`.

Checked against live boards on 2026-12-31: one Lever board had 315 postings both on its page and
in its list, and two Greenhouse lists had the 242 and 735 jobs that they stated.

### Which posting an application points to

A job is tied to a posting if the run that captured it recorded the board's list with the job's
id on it. For other jobs, the id *and* the address must be the same, and the posting must not have
ended before the job was captured. An equal id alone is not enough: you can move a source to
another company, or to a filtered address, and ids could repeat there.

### Why two lists, one hour apart

One missing entry can come from a cached list or from a posting that is being edited. A second
list that also lacks it makes that unlikely, and with a daily schedule you still know after two
days. The hour stops two runs started by hand in a row from counting as two looks. It is measured
between the list requests, less the age that a cached answer states. If the clock is set back
between two lists, it starts again.

## Reposts

```bash
curl -sS 'localhost:8000/jobs/lifecycle?reposted=true'
```

A posting is identified by the vendor's id on its board. If its title or address changes, it
stays the same posting. A new id with the same title, company and location is a repost.

- `times_listed` counts the separate periods in which the board listed that title, company and
  location, and `first_listed_at` is the start of the first: "listed 3 times since October".
  Openings that are listed side by side are one period, and so is a posting that returns before
  it met the rule for `gone`.
- `came_back` counts how often this very posting was gone, by the rule above, and then listed
  again under the same id. Each return is also a new period.
- `relisted_url` is set on a gone posting when another one followed it.

Company and location are compared with the same key as `GET /jobs?dedupe=true`, which ignores
case, punctuation and suffixes such as "Inc". The title must be written in exactly the same way.

This is a count, not a judgement. A team that hires for the same role every quarter looks the
same as a posting that is renewed to stay on top of a list.

## All postings

`GET /jobs/lifecycle` returns `{"postings": [...], "next_before_id": ...}`, newest first. It has
every posting of the boards, including those that were not captured because of the job limit.

| Parameter | Meaning |
|---|---|
| `status` | `open`, `gone` or `unknown` |
| `source_config_id` | Only the boards that this source has read |
| `reposted` | `true`: listed in more than one period; `false`: in one |
| `limit` | 1–200, default 50 |
| `before_id` | The `next_before_id` of the previous page |

One request looks at 2,000 postings at most. With a filter, a page can therefore be short or even
empty while `next_before_id` is set: continue until it is `null`.

Measured with 10 boards read once a day for a year (7,070 postings, 365,000 list entries, an 8 MB
SQLite file) on a laptop: the first page took 0.13 s on SQLite and on PostgreSQL 16,
`status=gone` 0.7 and 0.8 s, the slowest filter 1.2 and 1.3 s, and 500 tracked applications 0.3 s
on both.

All times are UTC. Invalid parameters answer `422`.

## Limits

- Only Greenhouse and Lever boards can be checked. Other vendors, a company's own careers page
  and filtered addresses are always `unknown`.
- A posting that opened and closed between two runs never appears, and `gone_since` is the first
  list without it, not the minute it was taken down.
- The status is as good as the vendor's list. If a vendor started to leave public postings out of
  it without saying so, those would look gone. For Lever, which states no total, the app could
  not notice.
- If a company takes down its last posting, the list is empty and the posting is not reported.
- `GET /applications/postings` checks the newest 2,000 matching applications; `total` and
  `checked` show when there are more.
- The MCP server does not have these lists yet.
