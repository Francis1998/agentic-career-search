# QUICKSTART

## 0) Prerequisites

- Python `3.11+`
- `uv` installed
- Network access to install dependencies; public career pages only for the live-board path

## First run: discover and rank offline

From the repository root, no `.env` or running server required:

```bash
uv sync --extra dev --frozen
uv run --offline --frozen python scripts/demo_discovery.py
```

The worker reads a synthetic board on loopback. Expect **three** ranked jobs, not
just `status: completed`: the query ranks Python Backend Engineer first, while
the sample skills rank Platform Engineer (Kubernetes) first. The script prints the
paths to the database and `trace.json`. [Inspect the run and both rankings](docs/guides/PORTFOLIO_WALKTHROUGH.md#replay-the-offline-shortlist).
Continue below only if you want to run your own API and sources.

## 1) Install

```bash
# From the repository root:
uv venv
source .venv/bin/activate
uv sync --extra dev --frozen
cp .env.example .env
```

## 2) Run API

```bash
uv run uvicorn autoapply_agent.main:app --reload
```

Health checks:

```bash
curl -s "http://127.0.0.1:8000/health/live"
curl -s "http://127.0.0.1:8000/health/ready"
```

## 3) Configure a source

Paste the link of a public job board, or of one job on it. The answer names the hiring system and
holds a `create_body`:

```bash
curl -sS "http://127.0.0.1:8000/source-configs/detect" \
  -H "content-type: application/json" \
  -d '{"url": "https://job-boards.greenhouse.io/gitlab"}'
```

Send that `create_body` to create the source:

```bash
curl -X POST "http://127.0.0.1:8000/source-configs" \
  -H "content-type: application/json" \
  -d '{
    "name": "gitlab",
    "source_type": "greenhouse",
    "base_url": "https://job-boards.greenhouse.io/gitlab"
  }'
```

If the answer is `not_detected`, the company probably uses its own domain:
[find the board behind it](docs/guides/SOURCE_DETECTION_GUIDE.md#the-company-uses-its-own-domain).

## 4) Create a run

```bash
RUN_ID=$(curl -s -X POST "http://127.0.0.1:8000/runs" \
  -H "content-type: application/json" \
  -d '{"query":"python backend"}' | python -c "import sys,json; print(json.load(sys.stdin)['id'])")

echo "$RUN_ID"
```

## 5) Track run and results

```bash
curl -s "http://127.0.0.1:8000/runs/$RUN_ID"
curl -s "http://127.0.0.1:8000/runs/$RUN_ID/events"
curl -s "http://127.0.0.1:8000/jobs?run_id=$RUN_ID"
```

Search, export and subscribe across all captured jobs (no network needed to try it:
`uv run python scripts/seed_demo_jobs.py` seeds demo data):

```bash
curl -s "http://127.0.0.1:8000/jobs?q=python&remote=true&sort=score&dedupe=true"
curl -s -OJ "http://127.0.0.1:8000/jobs/export?format=csv&min_score=0.7"
curl -s "http://127.0.0.1:8000/jobs/feed.atom?q=python&remote=true"
```

See [docs/guides/JOB_SEARCH_EXPORT_GUIDE.md](docs/guides/JOB_SEARCH_EXPORT_GUIDE.md).

Rank the captured jobs against your resume (plain text; it is never stored) and see the
matched and missing skills of each posting:

```bash
jq -n --rawfile resume resume.txt '{resume_text: $resume, remote: true}' \
  | curl -s "http://127.0.0.1:8000/jobs/match" -H "content-type: application/json" -d @- \
  | jq -c '.jobs[] | [.match_score, .title, .missing_skills]'
```

See [docs/guides/RESUME_JOB_MATCH_GUIDE.md](docs/guides/RESUME_JOB_MATCH_GUIDE.md).

Track the jobs you apply to (stage, timeline, follow-ups; nothing is submitted for you):

```bash
curl -s "http://127.0.0.1:8000/applications" -H "content-type: application/json" -d '{"job_id": 1}'
curl -s -X PATCH "http://127.0.0.1:8000/applications/1" -H "content-type: application/json" \
  -d '{"stage": "applied", "next_action_at": "2026-11-24T17:00:00Z", "next_action": "Email the recruiter"}'
curl -s "http://127.0.0.1:8000/applications?follow_up=due" | jq -c '.[] | [.id, .stage, .next_action]'
```

An existing database needs `alembic upgrade head` once for the new tables. See
[docs/guides/APPLICATION_TRACKER_GUIDE.md](docs/guides/APPLICATION_TRACKER_GUIDE.md).

Once a few applications have moved, see how your search is going (funnel, rates with
sample sizes and intervals, response times, sources and score bands that led to
interviews, stale applications):

```bash
curl -s "http://127.0.0.1:8000/applications/analytics" | jq '.summary'
curl -s "http://127.0.0.1:8000/applications/analytics?format=markdown"
```

To try it on ten weeks of demo history, seed an empty database with
`uv run python scripts/seed_analytics_demo.py`. See
[docs/guides/APPLICATION_ANALYTICS_GUIDE.md](docs/guides/APPLICATION_ANALYTICS_GUIDE.md).

Record an interview round and who you are meeting (times are read in the IANA zone you
give; nothing is booked or sent):

```bash
curl -s "http://127.0.0.1:8000/contacts" -H "content-type: application/json" \
  -d '{"name": "Sam Lee", "title": "Technical Recruiter", "company": "Acme Robotics"}'
curl -s "http://127.0.0.1:8000/applications/1/interviews" -H "content-type: application/json" \
  -d '{"kind": "phone", "starts_at": "2026-12-09T10:00", "timezone": "America/Los_Angeles", "interviewer_contact_ids": [1]}'
curl -s "http://127.0.0.1:8000/interviews?days=7&timezone=America/Los_Angeles" | jq -c '.[] | [.id, .local_start, .kind]'
```

See [docs/guides/INTERVIEWS_AND_CONTACTS_GUIDE.md](docs/guides/INTERVIEWS_AND_CONTACTS_GUIDE.md).

### Filter by pay

Jobs whose posting states pay carry it annualized (`salary_min_annual`, `salary_max_annual`,
`salary_currency`, `salary_interval`; full range in `raw.compensation`). Pay comparisons
always name a currency:

```bash
curl -s "http://127.0.0.1:8000/jobs?salary_currency=USD&min_salary=150000&sort=salary" \
  | jq -c '.[] | [.title, .salary_min_annual, .salary_max_annual, .salary_interval]'
curl -s "http://127.0.0.1:8000/jobs?has_salary=false" | jq -r '.[].title'
```

An existing database needs `alembic upgrade head` once for the pay columns; jobs captured
before that get pay when a run captures them again. See
[docs/guides/PAY_TRANSPARENCY_GUIDE.md](docs/guides/PAY_TRANSPARENCY_GUIDE.md).

## 6) Optional: cancel an active run

```bash
curl -s -X POST "http://127.0.0.1:8000/runs/$RUN_ID/cancel"
```

## 6b) Optional: re-run discovery on a schedule

Save the same run parameters as a schedule and the API's scheduler (`ENABLE_SCHEDULER=true`,
the default) queues a normal run whenever it is due — every N minutes (at least 15) or on a
cron expression in your time zone:

```bash
# Dry-run the expression first: weekdays at 08:30 Los Angeles time.
curl -s "http://127.0.0.1:8000/schedules/preview?cron=30+8+*+*+1-5&timezone=America/Los_Angeles" \
  | jq -r '.upcoming[].local'

curl -s -X POST "http://127.0.0.1:8000/schedules" \
  -H "content-type: application/json" \
  -d '{"name": "weekday mornings", "cron": "30 8 * * 1-5",
       "timezone": "America/Los_Angeles", "query": "python backend"}'

curl -s "http://127.0.0.1:8000/schedules/1" | jq '{next_run_at, upcoming}'
curl -s -X POST "http://127.0.0.1:8000/schedules/1/trigger"    # run it now
curl -s "http://127.0.0.1:8000/schedules/1/history"
```

While a scheduled run is still active the next fire is skipped (`overlap_policy=skip`) or
kept for later (`buffer_one`); fires missed while the API was down become one run.
Details: [docs/guides/RUN_SCHEDULES_GUIDE.md](docs/guides/RUN_SCHEDULES_GUIDE.md).

## 7) Optional: enable LLM provider enrichment

Add to `.env` before starting the API:

```env
LLM_ENABLE_ENRICHMENT=true
LLM_PROVIDER=gemini   # or kimi / claude / gpt
GEMINI_API_KEY=your_key_here
```

Only a usable provider reply creates an `agent.llm_enrichment` event and
`raw.llm_enrichment` on the job. No key is needed for scoring, matching or plan steps.

## 8) Optional: ask your AI assistant (MCP)

`career-search-mcp` serves the same database read-only to MCP hosts over stdio. Try it on
an offline demo database built by the real worker pipeline:

```bash
export DATABASE_URL=sqlite+aiosqlite:///./mcp-demo.db
uv run python scripts/seed_mcp_demo.py
uv run python scripts/mcp_demo_session.py      # a scripted MCP client session
```

Then register it in your host with an absolute database path, for example in Claude Code:

```bash
claude mcp add --transport stdio career-search -- \
  "$PWD/.venv/bin/career-search-mcp" --database-url "sqlite+aiosqlite:///$PWD/mcp-demo.db"
```

See [docs/guides/MCP_SERVER_GUIDE.md](docs/guides/MCP_SERVER_GUIDE.md) for Claude Desktop,
VS Code and Cursor configuration examples.

## 9) Local quality checks

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest -q
```
