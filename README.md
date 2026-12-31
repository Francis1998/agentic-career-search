# agentic-career-search

![CI](https://github.com/Francis1998/agentic-career-search/actions/workflows/ci.yml/badge.svg) ![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB) ![FastAPI](https://img.shields.io/badge/framework-FastAPI-009688) ![License](https://img.shields.io/badge/license-MIT-green)

**An agentic job-discovery backend that explains every decision.** Point it at public
career boards (119 ATS and job-board adapters: Greenhouse, Lever, Workday, Ashby,
SmartRecruiters, schema.org JSON-LD and more). A worker runs cancellable discovery runs
that score every posting and record why, then you search, export and subscribe to the
results. It does not apply to jobs.

## Try the agent on a three-job board

Which job best fits the search **remote Python backend engineer**? Which best fits a
profile with **Python, Kubernetes and platform engineering**? Run both rankings on the
same [synthetic board](examples/discovery/board.html):

```bash
git clone https://github.com/Francis1998/agentic-career-search.git && cd agentic-career-search
uv sync --extra dev --frozen
uv run --offline --frozen python scripts/demo_discovery.py
```

The demo registers a source with `POST /source-configs` and queues it with `POST /runs`.
The worker's JSON-LD adapter reads one page on loopback; no rows or scores are seeded.
After dependency installation you need no Internet access, API keys or personal data.

| Discovered job | Query score / tier | Skill coverage |
|---|---|---|
| Python Backend Engineer | 0.8739 / high | 1 of 2 (missing backend development) |
| Platform Engineer (Kubernetes) | 0.7212 / medium | **2 of 2** |
| Payroll Analyst (Excel) | 0.5172 / low | 0 of 1 |

Open the printed `trace.json`: it contains the queued and terminal run, eight ordered
events, scored jobs with rationale and the `/jobs/match` response. The companion
SQLite database is yours to query. [Follow the offline portfolio walkthrough](docs/guides/PORTFOLIO_WALKTHROUGH.md#replay-the-offline-shortlist)
to explain why the two rankings disagree or inspect the same run over HTTP.

![Job search, export and Atom feed — real terminal session](assets/demo/job-search-export-feed.gif)

## Why this exists

Job-search automation usually fails in practice because it:

- **can't explain its ranking** → every job stores `score` and advisory `plan_steps`,
  plus its priority tier, matched terms and rationale under `raw.agent_decision`;
- **breaks silently** → one adapter contract with timeouts, bounded scope and per-source
  `source.failed` events instead of a crashed script;
- **can't be steered** → runs follow a `queued → running → completed / cancelled / failed`
  state machine with cooperative cancellation and an ordered event log;
- **leaves results in a terminal** → JobSpy-style search, CSV/JSONL export and an Atom
  feed for Slack, Teams or any feed reader;
- **can't tell what fits *you*** → `POST /jobs/match` ranks the captured feed against your
  resume text with matched and missing skills — deterministic, and the resume is never stored;
- **needs your own cron job to stay fresh** → recurring schedules (every N minutes or a
  cron expression in your time zone) re-run discovery with overlap, misfire and pause
  semantics, so a laptop waking up never triggers a burst of catch-up runs;
- **asks which hiring system a company uses** → paste its careers link and
  [source detection](docs/guides/SOURCE_DETECTION_GUIDE.md) works that out;
- **shows yesterday's results again** → [saved searches](docs/guides/SAVED_SEARCHES_GUIDE.md)
  list only the matches you have not acknowledged yet;
- **lets you prepare for a job that is gone** → [closed postings](docs/guides/CLOSED_POSTINGS_GUIDE.md)
  names the tracked applications whose posting left its Greenhouse or Lever board;
- **can't be asked about** → a read-only MCP server lets Claude Desktop, Claude Code,
  VS Code or Cursor search your feed and explain any score;
- **depends on one LLM** → provider adapters for GPT, Claude, Gemini and Kimi can
  add optional summaries; the deterministic core runs without any of them.

## How it works

```mermaid
flowchart LR
    SC["Source configs<br/>POST /source-configs"] --> RUN["Runs<br/>POST /runs"]
    SCHED["Run schedules<br/>interval · cron + time zone"] -->|"scheduler tick<br/>claims due fires"| RUN
    RUN --> W["InProcessWorker<br/>claims queued runs"]
    W --> AD["119 source adapters<br/>Greenhouse · Lever · Workday · JSON-LD …"]
    AD --> SCORE["Deterministic scoring<br/>+ planning"]
    SCORE --> DT["Decision trace<br/>agent_decision + run events"]
    SCORE -. optional .-> LLM["LLM enrichment<br/>GPT-6.3 Astra · Claude Opus / Sonnet 5.6<br/>Gemini 4 Carbon · Kimi K3.1 Pro"]
    LLM -.-> DT
    DT --> DB[("Jobs + run events")]
    DB --> API["Search · export · Atom feed<br/>GET /jobs …"]
    DB --> MCP["Read-only MCP server<br/>career-search-mcp (stdio)"]
    DB --> MATCH["Resume match<br/>POST /jobs/match"]
```

Inspect run and source lifecycles and per-job decisions through `GET /runs/{run_id}/events`.
See [ARCHITECTURE.md](ARCHITECTURE.md) for the state machine and event types.

## Explore search and exports on a seeded feed

For a larger feed with sample descriptions and pay ranges, use the separate seed
below after installing dependencies. Unlike the discovery demo above, it supplies the
scored rows; you don't need to run a worker.

```bash
export DATABASE_URL=sqlite+aiosqlite:///./demo.db

uv run python scripts/seed_demo_jobs.py
ENABLE_WORKER=false ENABLE_SCHEDULER=false uv run uvicorn autoapply_agent.main:app --port 8000 &
# Wait up to 10 s for the server, then check it: continue once this prints {"status":"ready"}
for _ in $(seq 50); do curl -sf localhost:8000/health/ready >/dev/null && break; sleep 0.2; done
curl -sS localhost:8000/health/ready
```

Then search, export and subscribe:

```bash
curl -sS 'localhost:8000/jobs?q=python&remote=true&sort=score&dedupe=true' \
  | jq -c '.[] | [.title, .company, .score]'
curl -sS -OJ 'localhost:8000/jobs/export?format=csv&min_score=0.7'    # spreadsheet-safe CSV
curl -sS 'localhost:8000/jobs/feed.atom?remote=true' | head -20       # Atom feed
```

Rank the same feed against a resume (plain text; the sample is synthetic):

```bash
jq -n --rawfile resume docs/guides/RESUME_JOB_MATCH_SAMPLE_RESUME.txt '{resume_text: $resume, remote: true}' \
  | curl -sS localhost:8000/jobs/match -H 'content-type: application/json' -d @- \
  | jq -c '.jobs[] | [.rank, .match_score, .title, .missing_skills]'
```

![Resume-to-job match — real terminal session](assets/demo/resume-job-match.gif)

[RESUME_JOB_MATCH_GUIDE.md](docs/guides/RESUME_JOB_MATCH_GUIDE.md) covers the skill lexicon,
`sort=blend`, CSV output, limits and privacy.

Then ask what the collected jobs have in common: which skills they mention most, what they pay
and which of those skills your resume lacks. Each share comes with a 95 % interval, and the
answer says how many jobs were stored without a description (only their titles can be read):

```bash
curl -sS 'localhost:8000/jobs/skills?limit=10&format=markdown'
jq -n --rawfile resume docs/guides/RESUME_JOB_MATCH_SAMPLE_RESUME.txt '{resume_text: $resume}' \
  | curl -sS localhost:8000/jobs/skills/gap -H 'content-type: application/json' -d @- \
  | jq -c '.missing[] | [.skill, .jobs, .share]'
```

![Skill demand — real terminal session](assets/demo/skill-demand.gif)

[SKILL_DEMAND_GUIDE.md](docs/guides/SKILL_DEMAND_GUIDE.md) has a worked example and explains the
interval, the pay medians and why your jobs are not the job market.

Track the jobs you go for through `saved → applied → interview → offer → accepted / rejected`,
with an append-only timeline, follow-up dates, a board, a spreadsheet-safe CSV export and a
follow-up calendar feed (local bookkeeping only: nothing is ever submitted):

```bash
curl -sS localhost:8000/applications -H 'content-type: application/json' -d '{"job_id": 1}'
curl -sS -X PATCH localhost:8000/applications/1 -H 'content-type: application/json' \
  -d '{"stage": "applied", "next_action_at": "2026-11-24T17:00:00Z", "next_action": "Email the recruiter"}'
curl -sS localhost:8000/applications/board | jq -c '.columns[] | [.stage, .count]'
```

![Application tracker — real terminal session](assets/demo/application-tracker.gif)

[APPLICATION_TRACKER_GUIDE.md](docs/guides/APPLICATION_TRACKER_GUIDE.md) covers the state
machine, every endpoint, the MCP tools, the CSV and calendar exports and troubleshooting.

Start the day with `GET /applications/agenda?timezone=America/Los_Angeles`. The
[daily agenda guide and demo](docs/guides/APPLICATION_AGENDA_GUIDE.md) show how to
review follow-ups and interview rounds together, then clear outstanding tasks manually.

Then learn from that history: which stages your applications reach, how fast employers
answer, which sources, score bands, remote roles and posted pay ranges led to interviews,
weekly cohorts and what has gone stale. Every rate comes with its n and a Wilson 95 %
interval, and the report says when a sample is too small to mean much:

```bash
curl -sS localhost:8000/applications/analytics | jq '.summary.interview_rate'
curl -sS 'localhost:8000/applications/analytics?timezone=America/Los_Angeles&stale_after_days=21' \
  | jq -r '.stale.applications[] | "#\(.id) \(.stage) for \(.days_in_stage) days: \(.company)"'
curl -sS 'localhost:8000/applications/analytics?format=markdown'   # or format=csv
```

![Application analytics — real terminal session](assets/demo/application-analytics.gif)

[APPLICATION_ANALYTICS_GUIDE.md](docs/guides/APPLICATION_ANALYTICS_GUIDE.md) defines every
metric, the parameters, the CSV/Markdown formats, the MCP tool and how to read small samples.

Record the interview rounds and the people behind each application: a contacts book
(recruiters, hiring managers, interviewers, referrers) linked to tracked applications, and
interview rounds booked in any IANA time zone (daylight-saving gaps refused), with
interviewers, status and outcome, an upcoming-interviews window counted in local calendar
days and an iCalendar feed your calendar app can subscribe to. Scheduling suggests the
stage move an interview implies but never makes it:

```bash
curl -sS localhost:8000/contacts -H 'content-type: application/json' \
  -d '{"name": "Sam Lee", "title": "Technical Recruiter", "company": "Acme Robotics"}'
curl -sS localhost:8000/applications/1/interviews -H 'content-type: application/json' \
  -d '{"kind": "technical", "starts_at": "2026-12-09T10:00", "timezone": "America/Los_Angeles", "interviewer_contact_ids": [1]}'
curl -sS 'localhost:8000/interviews?days=14&timezone=America/Los_Angeles' | jq -r '.[] | "\(.local_start) \(.kind)"'
```

![Interview rounds and contacts — real terminal session](assets/demo/interviews-contacts.gif)

[INTERVIEWS_AND_CONTACTS_GUIDE.md](docs/guides/INTERVIEWS_AND_CONTACTS_GUIDE.md) covers time
zones and DST, upcoming / past windows, stage suggestions, every endpoint, the calendar
feed, exports, the MCP tools and privacy.

### Multi-Year Offer Comparison Workbench

Compare competing offers side-by-side (`POST /offers/compare`) across custom 4-year equity
vesting schedules (`[25,25,25,25]` vs `[5,15,40,40]`), COL normalization, configurable
preference weights, automatic vesting/deadline risk flags, and JSON / Markdown / OWASP-safe
CSV exports ([OFFER_WORKBENCH_GUIDE.md](docs/guides/OFFER_WORKBENCH_GUIDE.md)).

![Multi-year offer comparison workbench — real terminal session](assets/demo/offer-workbench.gif)

See what each job pays: discovery captures the range a posting states (schema.org
`baseSalary`, or text such as "$120k–$150k" or "$45/hr"), annualized in one ISO 4217
currency, never guessed. Filter, sort and export by it:

```bash
curl -sS 'localhost:8000/jobs?salary_currency=USD&min_salary=180000&sort=salary' \
  | jq -c '.[] | [.title, .salary_min_annual, .salary_max_annual, .salary_interval]'
curl -sS 'localhost:8000/jobs?has_salary=false' | jq -r '.[].title'   # postings without pay
```

![Pay transparency — real terminal session](assets/demo/pay-transparency.gif)

[PAY_TRANSPARENCY_GUIDE.md](docs/guides/PAY_TRANSPARENCY_GUIDE.md) covers the extractor's
rules and false-positive guards, annualization, currency handling, every parameter, the
CSV/feed/MCP output and upgrading an existing database.

Keep the feed fresh without an external cron job: save a run as a schedule (every N
minutes, or a cron expression evaluated in your time zone) and the agent re-runs it, with
overlap, misfire and pause semantics and an append-only history:

```bash
curl -sS 'localhost:8000/schedules/preview?cron=30+8+*+*+1-5&timezone=America/Los_Angeles' \
  | jq -r '.upcoming[].local'                                         # dry-run the expression
curl -sS localhost:8000/schedules -H 'content-type: application/json' \
  -d '{"name": "weekday mornings", "cron": "30 8 * * 1-5", "timezone": "America/Los_Angeles", "query": "python platform"}'
curl -sS localhost:8000/schedules/1/history | jq -r '.[] | "\(.kind) \(.reason)"'
```

![Run schedules — real terminal session](assets/demo/run-schedules.gif)

[RUN_SCHEDULES_GUIDE.md](docs/guides/RUN_SCHEDULES_GUIDE.md) covers interval and cron
cadences, DST rules, `skip` / `buffer_one`, misfire coalescing, pause / resume / trigger,
every endpoint and the MCP tools.

Then read only what is new. A saved search keeps `GET /jobs` filters under a name and lists
the matches you have not acknowledged; reading marks nothing, `POST .../seen` marks the jobs
you name:

```bash
curl -sS localhost:8000/saved-searches -H 'content-type: application/json' \
  -d '{"name": "Remote Python", "filters": {"q": "python", "remote": true}}'
curl -sS localhost:8000/saved-searches/1/new | jq '{seen_keys}' > shown.json
curl -sS localhost:8000/saved-searches/1/seen -H 'content-type: application/json' -d @shown.json
```

![Saved search demo: new jobs are listed until they are acknowledged](assets/demo/saved-searches.gif)

A job is hidden only if you acknowledged one with the same title, company and location; when
the app cannot tell, it shows the job again.
[SAVED_SEARCHES_GUIDE.md](docs/guides/SAVED_SEARCHES_GUIDE.md) lists what that means when jobs
are updated, re-posted or removed, and covers the Atom feed and MCP.

Before you prepare for an interview, check that the job is still listed:

```bash
curl -sS localhost:8000/applications/postings | jq '.counts, .applications[].url'
```

![Closed postings demo: a tracked posting is unknown after one list without it and gone after the second](assets/demo/closed-postings.gif)

"Gone" needs two complete lists of the board without the posting, at least an hour apart. They
come from the vendor's own list endpoint, for Greenhouse and Lever boards; every other posting
stays `unknown`. [CLOSED_POSTINGS_GUIDE.md](docs/guides/CLOSED_POSTINGS_GUIDE.md) explains what
counts as evidence and covers reposts.

For live data (not part of the offline demo), stop the seeded API and start it on a
separate database with the worker enabled. Paste the link of a permitted public board, or of
one job on it, create the source with the body that comes back, and scope the discovery run to
its ID:

```bash
curl -fsS localhost:8000/source-configs/detect -H 'content-type: application/json' \
  -d '{"url":"https://job-boards.greenhouse.io/gitlab"}' > found.json
jq '.message, .candidates[0].warning' found.json
SOURCE=$(jq -e '.candidates[0].create_body' found.json \
  | curl -fsS localhost:8000/source-configs -H 'content-type: application/json' -d @- | jq -er .id)
jq -n --argjson id "$SOURCE" '{query:"backend engineer python remote", source_config_ids:[$id]}' \
  | curl -fsS localhost:8000/runs -H 'content-type: application/json' -d @-
```

![Source detection: pasted careers links become sources, or are refused with a reason](assets/demo/source-detection.gif)

Detection reads the link as text and requests nothing. It recognises 26 hiring systems;
[SOURCE_DETECTION_GUIDE.md](docs/guides/SOURCE_DETECTION_GUIDE.md) lists them, says which of
their adapters find few or no jobs today, and covers companies that use their own domain.

[PORTFOLIO_WALKTHROUGH.md](docs/guides/PORTFOLIO_WALKTHROUGH.md) follows one real search
end to end, and [QUICKSTART.md](QUICKSTART.md) covers setup details.

## Ask your AI assistant (MCP)

`career-search-mcp` is a read-only [Model Context Protocol](https://modelcontextprotocol.io)
server (stdio; protocol 2026-07-28 plus the 2025-11-25 / 2025-06-18 handshake). Assistants
get sixteen tools — `search_jobs`, `get_job`, `explain_job_score`, `list_runs`, `get_run`,
`list_sources`, `match_resume_to_jobs`, `list_applications`, `get_application`,
`application_analytics`, `list_interviews`, `list_contacts`, `list_schedules`,
`get_schedule`, `list_saved_searches`, `list_new_matches` — over the jobs your runs already captured, scored and deduplicated, so
*"show me this week's best-fit remote roles and why the top one ranks first"*, *"which
sources actually got me interviews?"* or *"what interviews do I have this week?"* needs no
scraping, keys or writes. For example, in Claude Code:

```bash
claude mcp add --transport stdio career-search -- \
  /abs/path/agentic-career-search/.venv/bin/career-search-mcp \
  --database-url sqlite+aiosqlite:////abs/path/agentic-career-search/autoapply_agent.db
```

[MCP_SERVER_GUIDE.md](docs/guides/MCP_SERVER_GUIDE.md) covers Claude Desktop, VS Code and
Cursor configuration examples, every tool, the audit log and a recorded session.

## Feature map

| Area | What you get | Docs |
|---|---|---|
| Sources | 119 adapters (ATS, job boards, vendor-neutral JSON-LD) behind one `CareerSourceAdapter` contract; the Greenhouse, Lever, Ashby, Recruitee, Workable and JSON-LD adapters also keep each posting's description for skill matching | [Supported sources](docs/SUPPORTED_SOURCES.md) |
| Source detection | `POST /source-configs/detect`: paste the link of a job board or of one job and get the `source_type`, the `base_url` and a body that creates the source. 26 systems, from the text of the link only; own domains and lookalike hosts are refused with a reason | [Source detection guide](docs/guides/SOURCE_DETECTION_GUIDE.md) |
| Runs | Queue, worker, cooperative cancel, ordered run events | [ARCHITECTURE.md](ARCHITECTURE.md) |
| Decisions | Deterministic score, priority tier, matched terms, rationale, plan steps per job | [ARCHITECTURE.md](ARCHITECTURE.md) |
| Search & export | Filters, `X-Total-Count` paging, cross-board dedupe, OWASP-safe CSV, JSON Lines, Atom 1.0 | [Search & export guide](docs/guides/JOB_SEARCH_EXPORT_GUIDE.md) |
| Resume match | `POST /jobs/match` and MCP `match_resume_to_jobs`: rank jobs against resume text with a 254-skill alias-aware lexicon (`k8s` → `kubernetes`); match score, matched/missing skills, explanation, `sort=match\|blend`, CSV; resume never stored or logged | [Resume match guide](docs/guides/RESUME_JOB_MATCH_GUIDE.md) |
| Skill demand | `GET /jobs/skills`: the skills the matching jobs mention, with count, share, Wilson 95 % interval and median stated pay in one currency (hidden below 5 jobs); JSON / CSV / Markdown. `POST /jobs/skills/gap`: the same skills split by whether your resume has them; resume never stored or logged. Describes your collection, not the market | [Skill demand guide](docs/guides/SKILL_DEMAND_GUIDE.md) |
| Pay transparency | Stated pay per job from schema.org `baseSalary` or description text ("$120k–$150k", "$45/hr", "€60.000"), typed and annualized (hour ×2080, day ×260, week ×52, month ×12) in ISO 4217 currencies; `min_salary` / `max_salary` (overlap), `salary_currency`, `has_salary`, `sort=salary` on list, export, feed, match and MCP; false positives such as "$5M Series A" or "$50 stipend" rejected; informational only | [Pay transparency guide](docs/guides/PAY_TRANSPARENCY_GUIDE.md) |
| Application tracker | `/applications`: persistent pipeline `saved → applied → interview → offer → accepted/rejected` on one state machine (illegal moves `409`), append-only timeline, follow-ups (overdue/due), board, CSV/JSONL export, iCalendar follow-up feed; MCP `list_applications` / `get_application`; never submits anything | [Application tracker guide](docs/guides/APPLICATION_TRACKER_GUIDE.md) |
| Application analytics | `GET /applications/analytics`: funnel and stage-to-stage conversion, response / interview / offer rates with n, Wilson 95 % intervals and small-sample flags, days to first response (median, p75), time in stage, outcomes, breakdowns by source, company, score band, remote and stated pay, weekly cohorts in your time zone, stale applications; `as_of` replay, JSON / tidy CSV / Markdown; MCP `application_analytics`; never implies causation | [Application analytics guide](docs/guides/APPLICATION_ANALYTICS_GUIDE.md) |
| Interviews & contacts | `/interviews`, `/contacts`: interview rounds per application (kind, start in an IANA time zone with DST gaps refused, duration, place or meeting link, interviewers, status, outcome), a contacts book linked to applications with a relationship, upcoming / past windows in local calendar days, CSV/JSON export and an RFC 5545 interview feed (stable UIDs, `SEQUENCE`, `STATUS:CANCELLED`); timeline events and stage suggestions, never automatic moves; MCP `list_interviews` / `list_contacts` | [Interviews and contacts guide](docs/guides/INTERVIEWS_AND_CONTACTS_GUIDE.md) |
| Interview availability | `GET /interviews/availability`: find gaps long enough for a new round between tracked interviews. Returns UTC windows only; no calendar access or booking. | [Guide and recorded demo](docs/guides/INTERVIEW_AVAILABILITY_GUIDE.md) |
| Offer workbench | `POST /offers/compare`: side-by-side comparison of 2–20 offers with 4-year custom vesting schedules, COL normalization, configurable comp/cash/PTO/work-mode weights, vesting-cliff & deadline risk flags, and JSON / Markdown / OWASP-safe CSV export | [Offer workbench guide](docs/guides/OFFER_WORKBENCH_GUIDE.md) |
| Run schedules | `/schedules`: recurring discovery runs every N minutes (≥ 15) or on a 5-field cron in an IANA time zone (DST gaps skipped, repeated hours fire once); overlap `skip` / `buffer_one`, missed fires coalesced into one run, pause with a note, trigger now, deterministic jitter, exactly-once claims, append-only history, cron preview; MCP `list_schedules` / `get_schedule`; discovery only | [Run schedules guide](docs/guides/RUN_SCHEDULES_GUIDE.md) |
| Saved searches | `/saved-searches`: named `GET /jobs` filters with new-match counts, `/new` (reading marks nothing), `/seen` (marks exactly the jobs you name) and an Atom feed; MCP `list_saved_searches` / `list_new_matches` | [Saved searches guide](docs/guides/SAVED_SEARCHES_GUIDE.md) |
| Closed postings | `GET /applications/postings`: tracked applications whose posting is gone; `GET /jobs/lifecycle`: postings as `open`, `gone` or `unknown` with first and last seen, returns and reposts. From the complete lists of Greenhouse and Lever boards that runs recorded; never moves an application | [Closed postings guide](docs/guides/CLOSED_POSTINGS_GUIDE.md) |
| AI assistants (MCP) | Read-only stdio MCP server: search, decision traces, plain-language score explanations, runs and events; audit log with hashed arguments | [MCP server guide](docs/guides/MCP_SERVER_GUIDE.md) |
| LLM enrichment | Optional summaries from one [configured model](#llm-enrichment-current-model-stack) (GPT, Claude, Gemini or Kimi) | [CONFIGURATION.md](CONFIGURATION.md) |
| Alerts | Poll the Atom feed; a separate fail-soft webhook helper can be called by integrations, not by the built-in worker | [Webhook guide](docs/guides/PRIORITY_ALERT_WEBHOOK_GUIDE.md) |
| Career toolkit | 175+ offline, human-in-the-loop helpers (fit, salary bands, interview prep, offer and benefit gap advisors) | [Use-case catalog](docs/USE_CASE_CATALOG.md) |
| Operations | Health probes, Alembic migrations, CI (ruff, mypy, pytest), weekly security scan | [DEPLOYMENT.md](docs/DEPLOYMENT.md) |

## LLM enrichment (current model stack)

The worker can request a short summary from **one** configured provider after it scores
a job. A successful reply adds `raw.llm_enrichment`, a plan note and an
`agent.llm_enrichment` event; it doesn't change the score or execute a tool. Without a
key or usable reply, the deterministic trace stands.

Model names verified against official documentation on **2026-12-22 PT**:
[GPT-6.3 Astra](https://developers.openai.com/api/docs/models/gpt-6.3-astra),
[Claude Opus 5.6, Sonnet 5.6, Haiku 5.5 and Fable 5.2](https://platform.claude.com/docs/en/models/overview),
[Gemini 4 Carbon](https://aistudio.google.com/docs/models/gemini-4-carbon) and
[Neon](https://aistudio.google.com/docs/models/gemini-4-neon), and
[Kimi K3.1 Pro](https://www.kimi.ai/resources/kimi-k3-1-pro-pricing);
[Gemini Helium](https://aistudio.google.com/docs/whats-new-gemini-helium) on **2026-12-24 PT**;
[Kimi K3.2 Flash](https://platform.kimi.ai/docs/guide/kimi-k3-2-flash-quickstart) on **2026-12-29 PT**.
These are configurable choices, not live compatibility checks. The table shows the
implemented adapters and their defaults. The application agenda uses none of them.

| Provider | `LLM_PROVIDER` | Default model | Request shape |
|---|---|---|---|
| [OpenAI](https://developers.openai.com/api/docs/models) | `gpt` | `gpt-6-luna` | Chat Completions without tools; `reasoning_effort` from `OPENAI_REASONING_EFFORT` (`none`, so `temperature` is allowed); `gpt-6.3-astra`, `gpt-6.2-sol`, `gpt-6.2-astra`, `gpt-6.1-sol` and `gpt-6-astra` always reason, so they get `low` instead of `none` / `minimal` and no `temperature` |
| [Anthropic](https://platform.claude.com/docs/en/models/overview) | `claude` | `claude-haiku-5-5` | Messages API; `output_config.effort` from `CLAUDE_EFFORT` (`low`); no sampling parameters. Only visible text counts; truncated or refused replies are discarded. |
| [Google](https://aistudio.google.com/docs/models) | `gemini` | `gemini-helium` | `generateContent`; `thinkingLevel: LOW` on Gemini 3+ (required on Gemini 4); Gemini 4, including `gemini-helium`, keeps Google's default output limit; no sampling parameters |
| [Moonshot Kimi](https://platform.kimi.ai/docs/api/models-overview.md) | `kimi` | `kimi-k3.1-pro` | OpenAI-compatible; `reasoning_effort: low`; `temperature` is fixed at 1.0 by K3 and never sent |

<details>
<summary>Other model choices and provider release notes</summary>

- OpenAI: `gpt-6.1-terra` (fast and efficient),
  [`gpt-6.2-sol`](https://developers.openai.com/api/docs/models/gpt-6.2-sol) (released
  2026-11-17; OpenAI's go-to model for everyday work and agents, at the price of the
  `gpt-6.1-sol` it supersedes),
  [`gpt-6.3-astra`](https://developers.openai.com/api/docs/models/gpt-6.3-astra)
  (flagship for the hardest work).
- Anthropic: `claude-sonnet-5-6` balances speed and reasoning. `claude-opus-5-6`
  is Anthropic's recommended starting point for most workloads, and `claude-fable-5-2`
  targets demanding reasoning. Opus 5.6 and Fable 5.2 require
  [30-day retention](https://platform.claude.com/docs/en/manage-claude/api-and-data-retention#model-specific-data-retention-requirements)
  unless your organization qualifies for zero data retention on that model.
- Google: `gemini-3.5-flash-lite` (cheapest),
  [`gemini-helium`](https://aistudio.google.com/docs/whats-new-gemini-helium)
  (GA 2026-12-18; the default here since 2026-12-31 and the successor of
  `gemini-4-hydrogen`), `gemini-3.8-flash` (the previous default; the same price as Helium
  once its introductory rate ends on 2026-12-31),
  [`gemini-4-neon`](https://aistudio.google.com/docs/whats-new-gemini-4-neon) (GA
  2026-11-18; between Helium and Carbon, with quality close to Carbon at a lower token
  cost per task; paid tier only),
  [`gemini-4-carbon`](https://aistudio.google.com/docs/models/gemini-4-carbon) (strongest
  reasoning; paid tier only; $4 / $20 per 1M tokens since its introductory price ended on
  2026-11-30).
- Kimi: [`kimi-k3.2-flash`](https://platform.kimi.ai/docs/guide/kimi-k3-2-flash-quickstart)
  (December 2026; $0.30 / $1.20 per 1M input / output tokens, against $2 / $10 for
  K3.1 Pro; a good fit for short summaries of many jobs, see
  [the example](CONFIGURATION.md#llm-enrichment-enabled-kimi-example)) and
  `kimi-k3.1-pro-highspeed` (same intelligence, about 2-3x the speed).
  Kimi K2 models are retiring by the end of December 2026 and closed to new users on
  2026-10-31 ([Moonshot](https://platform.kimi.ai/docs/models)).
- Lifecycle: Gemini 4 Argon (`gemini-4-argon`) is deprecated since 2026-12-01; from
  2026-12-15 Google serves every request with `gemini-4-carbon` at Carbon rates, so set
  `GEMINI_MODEL=gemini-4-carbon` (or `gemini-4-neon` for faster, cheaper turns). The
  deprecated `gemini-2.5-pro` and `gemini-2.5-flash` are served by `gemini-3.8-flash` and
  `gemini-3.5-flash-lite` since 2026-12-01, and Claude Sonnet 4.5 was retired on 2026-11-30.
  See the [model lifecycle table](CONFIGURATION.md#model-lifecycle-verified-2026-12-06).

See each provider's page for pricing; [CONFIGURATION.md](CONFIGURATION.md#newest-models-verified-2026-12-06)
lists the limits, prices and request shape of the models added since 2026-11-19.

</details>

Enable provider enrichment:

```env
LLM_ENABLE_ENRICHMENT=true
LLM_PROVIDER=gemini   # or kimi / claude / gpt
```

Then set matching API keys in `.env` (see `CONFIGURATION.md`).

## API at a glance

- `POST /source-configs` create source adapter configs
- `POST /source-configs/detect` work out the adapter and base URL from a careers link; creates nothing
- `GET /source-configs` list configured sources (the worker selects enabled ones)
- `POST /runs` enqueue autonomous run
- `GET /runs/{run_id}` inspect run state
- `GET /runs/{run_id}/events` inspect event timeline
- `POST /runs/{run_id}/cancel` request cancellation
- `GET /jobs` search normalized, scored, and enriched outputs (`q`, `company`, `location`, `remote`, `min_score`, `source_config_id`, `run_id`, `created_after`, `hours_old`, `min_salary`/`max_salary` with `salary_currency`, `has_salary`, `sort=newest|score|salary`, `dedupe`, `limit`/`offset`); each job has `salary_min_annual`, `salary_max_annual`, `salary_currency`, `salary_interval`
- `GET /jobs/{job_id}` inspect one job
- `GET /jobs/export?format=csv|jsonl` stream filtered results as a download (CSV includes the stated and annualized pay columns)
- `GET /jobs/feed.atom` subscribe to new matches (Atom 1.0; entry summaries state the pay range)
- `POST /jobs/match` rank jobs against resume text (JSON body: `resume_text` + the `GET /jobs` filters, `sort=match|blend`, `limit`, `min_match`); matched/missing skills; `?format=csv`
- `GET /jobs/skills` count the skills the matching jobs mention (the `GET /jobs` filters, `dedupe` on by default, `described_only`, `min_jobs`, `limit`, `sort=demand|pay|name`, `pay_currency`, `format=json|csv|markdown`); `POST /jobs/skills/gap` split them by resume (JSON body: `resume_text` + the same filters)
- `POST /applications` track a captured job (`404` unknown job, `409` already tracked); `GET /applications` list (`stage`, `company`, `q`, `follow_up=overdue|due|scheduled|none`, `due_within_days`, `include_archived`, `job_id`, `sort`, `limit`/`offset`)
- `GET /applications/board` pipeline grouped by stage with counts; `GET /applications/{id}`; `PATCH /applications/{id}` move stage (`409` on illegal moves), notes, follow-up
- `GET /applications/agenda` dated follow-ups and active interview rounds, local calendar days first and older tasks next (`timezone`, `days`, `limit`, `offset`)
- `GET /applications/postings` tracked applications by the status of their posting, `gone` by default (`status`, `stage`, `limit`/`offset`); `GET /jobs/lifecycle` postings with status, history and reposts (`status`, `source_config_id`, `reposted`, `limit`, `before_id`)
- `GET /applications/{id}/events` append-only timeline; `POST /applications/{id}/archive` / `unarchive`
- `GET /applications/export?format=csv|jsonl` spreadsheet-safe export; `GET /applications/calendar.ics` follow-up calendar feed (list, board, export and calendar also take `source`, `source_config_id`, `applied_after` / `applied_before`)
- `GET /applications/analytics` funnel, conversion, response times, breakdowns, weekly cohorts and stale applications with n and Wilson intervals (`as_of`, `timezone`, `stale_after_days`, `weeks`, `top`, `format=json|csv|markdown`)
- `POST /contacts` / `GET /contacts` (`q`, `company`, `tag`, `application_id`, `relationship`) / `PATCH` / `DELETE /contacts/{id}`; `PUT` / `DELETE /applications/{id}/contacts/{contact_id}` link with a relationship
- `POST /applications/{id}/interviews` record a round (`starts_at` + IANA `timezone`, `duration_minutes`, interviewers, `status`, `outcome`); `GET /interviews` (`when=upcoming|past|all`, `days`, `timezone`, filters); `PATCH` / `DELETE /interviews/{id}`
- `GET /interviews/export?format=csv|json` spreadsheet-safe export; `GET /interviews/calendar.ics` interview calendar feed
- `POST /schedules` save a recurring run (`interval_minutes` ≥ 15 or `cron` + `timezone`, `overlap_policy=skip|buffer_one`, `jitter_seconds`); `GET /schedules` list (`paused`, `kind`, `q`, `limit`/`offset`)
- `GET /schedules/{id}` with the next five fires; `PATCH` / `DELETE /schedules/{id}`; `POST /schedules/{id}/pause` (note) / `resume` / `trigger`
- `GET /schedules/{id}/history` fired / coalesced_misfire / triggered / buffered / skipped_overlap / paused / resumed; `GET /schedules/preview?cron=…&timezone=…` dry run
- `POST /saved-searches` save `GET /jobs` filters under a name; `GET /saved-searches` overview with new-match counts; `GET` / `PATCH` / `DELETE /saved-searches/{id}`
- `GET /saved-searches/{id}/new` matches not acknowledged yet (`limit`); `POST /saved-searches/{id}/seen` acknowledge `seen_keys`; `GET /saved-searches/{id}/feed.atom`
- `GET /health/live` and `GET /health/ready`

MCP (stdio, read-only): `career-search-mcp` / `python -m autoapply_agent.mcp` — see the
[MCP server guide](docs/guides/MCP_SERVER_GUIDE.md).

## Documentation

| Document | What it covers |
|---|---|
| [QUICKSTART.md](QUICKSTART.md) | Local setup and a first run |
| [docs/guides/PORTFOLIO_WALKTHROUGH.md](docs/guides/PORTFOLIO_WALKTHROUGH.md) | Reproducible offline shortlist and traces; a separate recorded live-board search |
| [docs/guides/SOURCE_DETECTION_GUIDE.md](docs/guides/SOURCE_DETECTION_GUIDE.md) | Source detection: add a company from its careers link, recognised systems, own domains, limits |
| [docs/guides/JOB_SEARCH_EXPORT_GUIDE.md](docs/guides/JOB_SEARCH_EXPORT_GUIDE.md) | Filters, CSV/JSONL export, Atom feed |
| [docs/guides/MCP_SERVER_GUIDE.md](docs/guides/MCP_SERVER_GUIDE.md) | Read-only MCP server for AI assistants: client setup, tools, privacy |
| [docs/guides/RESUME_JOB_MATCH_GUIDE.md](docs/guides/RESUME_JOB_MATCH_GUIDE.md) | Resume-to-job match: API + MCP reference, skill lexicon, ranking, privacy |
| [docs/guides/SKILL_DEMAND_GUIDE.md](docs/guides/SKILL_DEMAND_GUIDE.md) | Skill demand and resume gap: worked example, reading the interval, pay medians, sample bias, limits |
| [docs/guides/APPLICATION_TRACKER_GUIDE.md](docs/guides/APPLICATION_TRACKER_GUIDE.md) | Application tracker: pipeline stages, timeline, follow-ups, board, CSV and calendar exports, MCP |
| [docs/guides/APPLICATION_ANALYTICS_GUIDE.md](docs/guides/APPLICATION_ANALYTICS_GUIDE.md) | Application analytics: metric definitions, funnel, Wilson intervals, response times, breakdowns, cohorts, stale applications, CSV / Markdown, MCP |
| [docs/guides/INTERVIEWS_AND_CONTACTS_GUIDE.md](docs/guides/INTERVIEWS_AND_CONTACTS_GUIDE.md) | Interviews and contacts: rounds in IANA time zones, upcoming windows, stage suggestions, contacts linked to applications, calendar feed, exports, MCP |
| [docs/guides/OFFER_WORKBENCH_GUIDE.md](docs/guides/OFFER_WORKBENCH_GUIDE.md) | Offer comparison workbench: 4-year vesting schedules, COL adjustment, weighted ranking, risk flags, Markdown & CSV exports |
| [docs/guides/PAY_TRANSPARENCY_GUIDE.md](docs/guides/PAY_TRANSPARENCY_GUIDE.md) | Pay transparency: captured pay ranges, annualization, currency rules, salary filters and sort, exports, MCP |
| [docs/guides/RUN_SCHEDULES_GUIDE.md](docs/guides/RUN_SCHEDULES_GUIDE.md) | Run schedules: interval / cron cadences, time zones and DST, overlap and misfire semantics, pause / resume / trigger, history, MCP |
| [docs/guides/SAVED_SEARCHES_GUIDE.md](docs/guides/SAVED_SEARCHES_GUIDE.md) | Saved searches: daily use, what counts as new, acknowledging, Atom feed, MCP |
| [docs/guides/CLOSED_POSTINGS_GUIDE.md](docs/guides/CLOSED_POSTINGS_GUIDE.md) | Closed postings: which tracked jobs are gone, what counts as evidence, reposts, limits |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Components, run lifecycle, events |
| [docs/API.md](docs/API.md) | HTTP API reference |
| [CONFIGURATION.md](CONFIGURATION.md) | Environment variables and provider profiles |
| [docs/SUPPORTED_SOURCES.md](docs/SUPPORTED_SOURCES.md) | Every source adapter |
| [docs/USE_CASE_CATALOG.md](docs/USE_CASE_CATALOG.md) | Advisor and use-case catalog, demo gallery |
| [SAFETY.md](SAFETY.md) | Scope boundaries and guardrails |
| [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) | Deployment and migrations |
| [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) | Common failures |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Development workflow |
| [CHANGELOG.md](CHANGELOG.md) | Release history |

## License

MIT © [Francis1998](https://github.com/Francis1998)
