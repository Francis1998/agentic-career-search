# Saved searches: what is new since you last looked

[Run schedules](RUN_SCHEDULES_GUIDE.md) bring jobs in every day and `GET /jobs` can filter
them, but you still have to remember the filters and re-read yesterday's results. A saved
search keeps the filters under a name and shows only the matches you have not dealt with yet.

- `GET /saved-searches/{id}/new` lists the new matches. Reading marks nothing.
- `POST /saved-searches/{id}/seen` marks the jobs you name, and only those.

Nothing here applies to a job or sends a message.

![A saved search shows two new jobs, one after the first is acknowledged, none after a repeat run, and one when a back-dated job arrives](../../assets/demo/saved-searches.gif)

## Try it without a server

```bash
uv sync --extra dev --frozen
uv run --offline --frozen python scripts/demo_saved_searches.py
```

The script calls the real API routes in process, on the jobs of `scripts/seed_demo_jobs.py`
in an in-memory SQLite database. The [transcript](SAVED_SEARCHES_DEMO_TRANSCRIPT.txt) and the
GIF above are its output; `--render` regenerates both.

## Daily use

Start the API (see [QUICKSTART.md](../../QUICKSTART.md)). The API creates the two new tables
when it starts; if you manage the schema with Alembic, run `alembic upgrade head` (revision
`a7e3d9b5c041`).

Save a search. `filters` takes the filter parameters of `GET /jobs`:

```bash
curl -sS localhost:8000/saved-searches -H 'content-type: application/json' \
  -d '{"name": "Remote Python", "filters": {"q": "python", "remote": true}}'
```

```json
{
  "id": 1,
  "name": "Remote Python",
  "filters": {"q": "python", "remote": true},
  "jobs_url": "/jobs?q=python&remote=true&dedupe=true",
  "match_count": 2,
  "new_count": 2,
  "last_seen_at": null,
  "created_at": "2026-12-25T07:14:11.814636Z",
  "updated_at": "2026-12-25T07:14:11.814636Z"
}
```

Every current match starts as new. To start from an empty list instead, add
`"mark_existing_seen": true`: everything that matches at that moment is acknowledged, and only
later matches are new.

Each day, check the overview, read what is new, then acknowledge it:

```bash
curl -sS localhost:8000/saved-searches | jq -r '.[] | "\(.new_count) new of \(.match_count)  \(.name)"'
curl -sS localhost:8000/saved-searches/1/new > page.json
jq -r '.jobs[] | "\(.title) | \(.company) | \(.url)"' page.json
jq '{job_ids}' page.json \
  | curl -sS localhost:8000/saved-searches/1/seen -H 'content-type: application/json' -d @-
```

```json
{
  "saved_search_id": 1,
  "acknowledged": 2,
  "already_acknowledged": 0,
  "unknown_job_ids": [],
  "last_seen_at": "2026-12-25T07:14:11.846146Z"
}
```

If the client crashes between the two requests, nothing is lost: the same jobs are listed
again. Send fewer ids to keep the others new.

## What counts as new

A **posting** is one opening. Each discovery run stores its own copy (a **capture**) of every
job it finds, so one posting usually has many captures. Captures belong to the same posting
when they share a URL, or a title, company and location after normalization. This is the
grouping `GET /jobs?dedupe=true` and the Atom feeds already use.

A posting is **new for a saved search** when it matches the filters and none of its captures
has been acknowledged for that search. Each saved search keeps its own acknowledgements.

| What happens | Result |
|---|---|
| A later run captures the same job again | Stays seen. |
| The job is updated (title, score, pay) under the same URL | Stays seen if you acknowledged it. If it did not match before and matches now, it is new, even when it was first captured long ago. |
| The job is posted again under another URL with the same title, company and location | Stays seen. The app cannot tell a re-post from a second identical opening. |
| Same title and company, another location | A different posting, so it is new. |
| Two boards list the same job | One posting. Acknowledging either capture covers both. |
| A later capture links two postings (URL of one, title of the other) | It joins the older posting. The two that existed stay separate, each with its own state. |
| You edit the filters | Acknowledged jobs stay acknowledged. Older jobs that only match the new filters are new, because this search never showed them. |
| The job disappears from the board | The app keeps its captures, so an unacknowledged posting stays in the list. Check the link before you rely on it. |
| A job row is deleted from the database | It leaves the list. Acknowledging its id does not fail; the id is returned in `unknown_job_ids`. If the job is captured again, it is new. |
| `hours_old` is set and the job gets older than that | It no longer matches, so it leaves the list even if you never saw it. Leave `hours_old` out if you do not look every day. |

### Why jobs are acknowledged one by one

The usual design is one marker per search: "everything up to this time (or id) is seen". It
loses jobs in two ordinary cases:

- A job gets its timestamp and id when it is written, but other clients see it only after the
  commit. If a job written later is committed first and you acknowledge it, the marker moves
  past the slower one.
- A posting first captured last week can start to match today, because a new capture states its
  pay or because you widened the filters. Its first-seen time is far behind the marker.

Storing the acknowledged jobs instead has no such gap. The set only grows, so when two clients
acknowledge at the same time the result is the union of what each of them sent, a repeated or
delayed request changes nothing, and a job nobody sent stays new. `last_seen_at` is only
information for you; it never decides what is new.

The cost is one small row per acknowledged job and search.

## Endpoints

| Method and path | What it does |
|---|---|
| `POST /saved-searches` | Create: `name`, `filters`, `mark_existing_seen`. `201` with `Location`; `409` if the name is taken or 100 searches exist |
| `GET /saved-searches` | Overview with `match_count` and `new_count`. `limit` 1–100 (default 50), `offset`, `X-Total-Count`. Ordered by id, so renaming or acknowledging does not move an entry |
| `GET /saved-searches/{id}` | One saved search with its counts |
| `PATCH /saved-searches/{id}` | Change `name` or `filters`. `filters` replaces the whole set |
| `DELETE /saved-searches/{id}` | Delete it and its acknowledgements (`204`); jobs stay |
| `GET /saved-searches/{id}/new` | New matches, newest first. `limit` 1–500 (default 50), `cursor` |
| `POST /saved-searches/{id}/seen` | Acknowledge `job_ids` (up to 500 ids; an empty list is accepted, so a script can send back an empty page) |
| `GET /saved-searches/{id}/feed.atom` | Atom feed of the matches. `limit` 1–200 (default 50) |

**Filters.** `q`, `company`, `location`, `remote`, `min_score`, `source_config_id`, `run_id`,
`created_after`, `hours_old`, `min_salary`, `max_salary`, `salary_currency` and `has_salary`,
with the limits and meaning described in the
[search guide](JOB_SEARCH_EXPORT_GUIDE.md). `{}` matches every job. `jobs_url` in each response
is the `GET /jobs` request that lists the same postings. `hours_old` is counted back from each
read, not from when you saved the search. `sort` and `dedupe` are refused with `422`: a saved
search always lists distinct postings, newest first.

**Names** have 1–120 characters, are trimmed, and are unique (case-sensitive).

**Pages.** Pass `next_cursor` as `cursor` until it is `null`. A cursor is a position, not a
count, so you can acknowledge a page before you ask for the next one without skipping
anything. A job that arrives while you are paging shows up when you start again.

**Errors** are `{"detail": ...}`: `404` for an unknown saved search, `409` as above, and the
usual `422` list for invalid input, for example `min_salary` without `salary_currency`.

## Follow a saved search in a feed reader

Subscribe to `http://localhost:8000/saved-searches/1/feed.atom`. It has the same entries, with
the same entry ids, as `GET /jobs/feed.atom` with these filters, and its address stays the same
when you rename the search or edit the filters. Acknowledged jobs stay in the feed, because
feed readers keep their own read state.

## Ask your AI assistant (MCP)

The read-only [MCP server](MCP_SERVER_GUIDE.md) has two tools for this:

- `list_saved_searches` (`limit`, `offset`): names, filters and counts;
- `list_new_matches` (`saved_search_id`, `limit`, `cursor`): the new matches.

An assistant cannot create, edit or delete a saved search, and it cannot mark a job as seen.
What it reads to you stays new until you acknowledge it through the HTTP API.

## Speed and limits

- Every read groups all stored jobs, like `GET /jobs?dedupe=true`. With 20,000 stored jobs in
  SQLite on an Apple laptop, `/new` took 0.14 s, the same `GET /jobs?dedupe=true` request
  0.15 s, and an overview of 20 saved searches 0.57 s.
- There are no user accounts in this app, so saved searches and acknowledgements are shared by
  everyone who can reach the API.
- An acknowledgement cannot be undone. The job is still in `GET /jobs`.
- `alembic downgrade b8d4f6a2c913` drops both tables, including your saved searches.
- The tests run on SQLite. The code uses no SQLite-only statement, but it has not been run
  against PostgreSQL.

## How other tools do it

- [JobSync](https://github.com/Gsync/jobsync#automated-job-discovery) runs searches on a
  schedule and lists what they found for review; you accept or dismiss each job. Here the
  decision is per job too, but per saved search, and it is separate from
  [tracking an application](APPLICATION_TRACKER_GUIDE.md).
- [changedetection.io](https://github.com/dgtlmoon/changedetection.io/blob/2613fce20db5970cc1394f26042406d72876ffa0/changedetectionio/model/Watch.py#L365)
  keeps one `last_viewed` time per watched page. That suits a page, which has one latest
  version. A search has many jobs that can arrive out of order, hence the per-job record.
- [JobSpy](https://github.com/speedyapply/JobSpy) has `hours_old`, a time window. It is
  available here as a filter, but a window alone repeats jobs when you look twice and drops
  them when you skip a day.
