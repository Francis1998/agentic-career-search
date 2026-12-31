# Saved searches: what is new since you last looked

[Run schedules](RUN_SCHEDULES_GUIDE.md) bring jobs in every day and `GET /jobs` can filter
them, but you still have to remember the filters and re-read yesterday's results. A saved
search keeps the filters under a name and shows only the matches you have not dealt with yet.

- `GET /saved-searches/{id}/new` lists the new matches. Reading marks nothing.
- `POST /saved-searches/{id}/seen` marks the jobs you name, and only those.

The rule behind it: **a job is hidden only if you acknowledged a job with the same title,
company and location in this search.** When the app cannot tell, it shows the job again.

Nothing here applies to a job or sends a message.

![A saved search shows three new jobs, two after the first is acknowledged, none after a repeat run, and one when a back-dated job arrives](../../assets/demo/saved-searches.gif)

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
  "match_count": 3,
  "new_count": 3,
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
jq '{seen_keys}' page.json \
  | curl -sS localhost:8000/saved-searches/1/seen -H 'content-type: application/json' -d @-
```

```json
{
  "saved_search_id": 1,
  "acknowledged": 3,
  "already_acknowledged": 0,
  "not_matching": [],
  "last_seen_at": "2026-12-25T07:14:11.846146Z"
}
```

If the client crashes between the two requests, nothing is lost: the same jobs are listed
again. Each job also has its own `seen_key`; send fewer keys to keep the others new.

`/new` returns 50 jobs unless you set `limit` (at most 500). When `new_count` is larger than the
list, acknowledge the list and ask again: the next jobs move up.

## What counts as new

Each discovery run stores its own copy (a **capture**) of every job it finds, so one job usually
has many captures. The app compares them by title, company and location. Only upper and lower
case, spacing and Unicode variants of the same character are ignored. Captures that agree in all
three are one job.

The URL must be the same too when these three are not enough: one of them is missing, or the
company is only a web address. The second case is common, because most job boards the app reads
do not name the employer, and it stores the address of the board (such as `jobs.ashbyhq.com`)
instead.

The `seen_key` is a digest (a fixed-length fingerprint) of these values.

A job is **new for a saved search** when it matches the filters and its key has not been
acknowledged for that search. Each saved search keeps its own acknowledgements.

| What happens | Result |
|---|---|
| A later run captures the same job again, or its score or pay changes | Stays seen. |
| Two boards list the same job, or it is posted again under another URL | One job if both name the employer in the same way; it stays seen. The app cannot tell a re-post from a second opening with the same title, company and location. Otherwise two jobs: "Acme" and "Acme, Inc." are listed separately, and so is every new URL of a board that does not name the employer. |
| The title, company or location changes, even under the same URL | New: you have not seen this version. If you had not acknowledged the old version, both are listed. |
| Two employers on one shared board have a job with the same title and location | Two jobs, because their URLs differ. |
| Two titles differ only in a symbol, such as `C++` and `C#` | Two jobs. |
| A job did not match before and matches now, for example because a new capture states its pay | New, even when it was first captured long ago. |
| A job is stored late, or with a date in the past | New. |
| You edit the filters | Acknowledged jobs stay acknowledged. Older jobs that only match the new filters are new, because this search never showed them. |
| The job disappears from the board | The app keeps its captures, so an unacknowledged job stays in the list. For Greenhouse and Lever boards, [closed postings](CLOSED_POSTINGS_GUIDE.md) tells which ones are gone; otherwise check the link before you rely on it. |
| A job row is deleted from the database | It leaves the list, unless another capture of the same job is left. If it is captured again, it stays seen if you had acknowledged it. |
| `hours_old` is set and the job gets older than that | It no longer matches, so it leaves the list even if you never saw it. Leave `hours_old` out if you do not look every day. |

`GET /jobs?dedupe=true` groups more: it ignores punctuation and suffixes such as "Inc", and it
joins captures that share only a URL. That suits a list you can read again, but here it could
hide a job. So `match_count` can be higher than the number of jobs that request returns, and a
job can be listed twice.

### Why the key, and not a position or a job id

Three other designs can each hide a job you never saw:

- **One marker per search** ("everything up to this time is seen"). A job that is stored late
  falls behind the marker, and so does an old job that starts to match today.
- **The ids of the acknowledged jobs.** SQLite can give the id of a deleted job to the next one,
  which would then count as seen.
- **Groups of captures linked by URL or title.** A capture with the URL of a job you acknowledged
  and the title of a new one links the two, and the new one disappears.

A key depends only on the text you were shown. The set of keys only grows, so when two clients
acknowledge at the same time the result is the union of what each of them sent, and a repeated
or delayed request changes nothing. `last_seen_at` is only information for you; it never decides
what is new.

The cost is one small row per acknowledged job and search.

## Endpoints

| Method and path | What it does |
|---|---|
| `POST /saved-searches` | Create: `name`, `filters`, `mark_existing_seen`. `201` with `Location`; `409` if the name is taken or 100 searches exist |
| `GET /saved-searches` | Overview with `match_count` and `new_count`. `limit` 1–100 (default 50), `offset`, `X-Total-Count`. Ordered by id, so renaming or acknowledging does not move an entry |
| `GET /saved-searches/{id}` | One saved search with its counts |
| `PATCH /saved-searches/{id}` | Change `name` or `filters`. `filters` replaces the whole set |
| `DELETE /saved-searches/{id}` | Delete it and its acknowledgements (`204`); jobs stay |
| `GET /saved-searches/{id}/new` | New matches, newest first. `limit` 1–500 (default 50) |
| `POST /saved-searches/{id}/seen` | Acknowledge `seen_keys` (up to 500; an empty list is accepted, so a script can send back an empty page). Keys that no matching job has are not recorded and come back in `not_matching` |
| `GET /saved-searches/{id}/feed.atom` | Atom feed of the matches. `limit` 1–200 (default 50) |

**Filters.** `q`, `company`, `location`, `remote`, `min_score`, `source_config_id`, `run_id`,
`created_after`, `hours_old`, `min_salary`, `max_salary`, `salary_currency` and `has_salary`,
with the limits and meaning described in the
[search guide](JOB_SEARCH_EXPORT_GUIDE.md). `{}` matches every job. `jobs_url` in each response
is the `GET /jobs` request with the same filters. `hours_old` is counted back from each read, not
from when you saved the search. `sort` and `dedupe` are refused with `422`: a saved search always
lists distinct jobs, newest first. A blank text such as `"run_id": ""` is refused too, although
`GET /jobs` ignores it: a script with an empty variable would otherwise save a search for every
job, and `mark_existing_seen` would acknowledge them all.

**Names** have 1–120 characters, are trimmed, and are unique (case-sensitive).

**Errors** are `{"detail": ...}`: `404` for an unknown saved search, `409` as above, and the
usual `422` list for invalid input, for example `min_salary` without `salary_currency`.

## Follow a saved search in a feed reader

Subscribe to `http://localhost:8000/saved-searches/1/feed.atom`. Its address stays the same when
you rename the search or edit the filters. The id of an entry is made from the job's key, so it
does not change when the job is captured again and your reader shows the job once. Acknowledged
jobs stay in the feed, because feed readers keep their own read state. The feed's own `updated`
time is the time of the request, so that a reader also notices a job with a date in the past. An
entry is `published` when the job was first captured and `updated` when the capture it shows was
made.

The feed has the newest matches by the date a job was first captured, up to `limit`. An old job
that starts to match today can be below that limit, so use `/new` as the complete list.

## Ask your AI assistant (MCP)

The read-only [MCP server](MCP_SERVER_GUIDE.md) has two tools for this:

- `list_saved_searches` (`limit`, `offset`): names, filters and counts;
- `list_new_matches` (`saved_search_id`, `limit` up to 50): the newest new matches, and how many
  more there are.

An assistant cannot create, edit or delete a saved search, and it cannot mark a job as seen.
What it reads to you stays new until you acknowledge it through the HTTP API.

## Speed and limits

- Every read goes through all stored jobs, like `GET /jobs?dedupe=true`. With 20,000 stored jobs
  in SQLite on an Apple laptop, `/new` took 0.08 s, the same `GET /jobs?dedupe=true` request
  0.13 s, and an overview of 20 saved searches 0.45 s.
- `/new` has no page token: to see more than 500 new jobs, acknowledge some first.
- There are no user accounts in this app, so saved searches and acknowledgements are shared by
  everyone who can reach the API.
- An acknowledgement cannot be undone. The job is still in `GET /jobs`.
- `alembic downgrade b8d4f6a2c913` drops both tables, including your saved searches.
- The project installs only the SQLite driver, and its tests run on SQLite. The API tests of this
  feature were also run once against PostgreSQL 16, including the limit of 100 searches when
  several are created at the same moment.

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
