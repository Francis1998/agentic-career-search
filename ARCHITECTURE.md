# ARCHITECTURE

```mermaid
flowchart TD
    API[FastAPI API] --> QUEUE[Run queue state in DB]
    API --> SCHEDULES[Run schedules + history]
    SCHEDULES --> SCHEDULER[RunScheduler tick]
    SCHEDULER -->|claims due fires, queues runs| QUEUE
    QUEUE --> WORKER[InProcessWorker]
    WORKER --> ADAPTERS[Greenhouse/Lever/JSON-LD adapters]
    ADAPTERS --> ENGINE[AgentDecisionEngine]
    WORKER -. optional summary after scoring .-> LLM[LLMEnrichmentService]
    ENGINE --> STORE[RunEvent + Job persistence]
    LLM --> STORE
    STORE --> API
    STORE --> MCP[Read-only MCP server]
    STORE --> MATCH[Resume match, in memory]
    MATCH --> API
    MATCH --> MCP
```

## Components

- **API Layer** (`autoapply_agent.api`): FastAPI routes for health, source config, run lifecycle, run schedules, saved searches, applications, interviews, contacts, and jobs search/detail/export/Atom feed.
- **Job Search & Export** (`autoapply_agent.services.job_search`, `job_export`): shared filter/sort/dedupe query builder plus streamed CSV (formula-injection safe), JSON Lines and Atom 1.0 renderers.
- **Pay Transparency** (`autoapply_agent.services.compensation`): one deterministic extractor for the pay a posting states. `compensation_from_monetary_amount()` reads schema.org `baseSalary` (`source="structured"`), `compensation_from_text()` reads description text with currency, interval, pay-word and false-positive rules (`source="description"`); both return a typed `Compensation` (ISO 4217 currency, interval, stated and annualized range) or `None`, never a guess. Adapters set `JobCandidate.compensation` (today the `jsonld` adapter); the worker stores `raw.compensation` and the indexed `salary_*` columns; `job_search` filters (`min_salary`/`max_salary` overlap, `salary_currency`, `has_salary`) and sorts (`salary`, nulls-last keyset) on them for every surface. Pay never feeds the scorer or the decision engine. See [docs/guides/PAY_TRANSPARENCY_GUIDE.md](docs/guides/PAY_TRANSPARENCY_GUIDE.md).
- **Resume Match** (`autoapply_agent.services.skill_extraction`, `resume_match`; route `POST /jobs/match` in `api/routes_match.py`): deterministic skill extraction with a curated 254-skill alias-aware lexicon (symbol-aware boundaries, case-sensitive ambiguous words, resume-side implied skills), coverage scoring through `ats_keyword_coverage.keyword_coverage()`, `match`/`blend` ranking over `job_search.iter_jobs` with a bounded top-k heap, and CSV through the export's hardening. `api/resume_body.py` reads and caps the body (1 MiB, `413`) so errors never echo the resume; resume text is never persisted or logged (SHA-256 digest only). See [docs/guides/RESUME_JOB_MATCH_GUIDE.md](docs/guides/RESUME_JOB_MATCH_GUIDE.md).
- **Skill Demand** (`autoapply_agent.services.skill_demand`; `GET /jobs/skills` and `POST /jobs/skills/gap` in `api/routes_skills.py`, registered before `/jobs/{job_id}`): counts lexicon skills over `job_search.iter_jobs` (newest 5,000 at most), with the Wilson interval and percentile of the application analytics and pay medians in one currency. The gap reuses `ResumeProfile` and the resume body reader, so it stores and logs no resume text. See [docs/guides/SKILL_DEMAND_GUIDE.md](docs/guides/SKILL_DEMAND_GUIDE.md).
- **Application Tracker** (`autoapply_agent.services.application_tracker`, `application_export`; routes in `api/routes_applications.py`): persistent pipeline over captured jobs. `applications` holds one card per job (stage, notes, `applied_at`, follow-up, archived); `application_events` is an append-only timeline numbered per application (unique `(application_id, sequence)`, so racing writers get a `409` instead of interleaving). Stage moves go through `application_stages.check_transition()`, the same state machine as the in-memory `ApplicationStageTracker`. Lists, the board, the CSV/JSONL export (job export's CSV hardening) and the iCalendar follow-up feed share one filter builder. Never submits applications. See [docs/guides/APPLICATION_TRACKER_GUIDE.md](docs/guides/APPLICATION_TRACKER_GUIDE.md).
- **[Daily agenda](docs/guides/APPLICATION_AGENDA_GUIDE.md)** (`services.application_agenda`, `GET /applications/agenda`): combines follow-ups and active rounds with `UNION ALL` before paging, so multiple rounds never duplicate a reminder. It uses the stage machine's open stages, the tracker's follow-up rules and the interview calendar's local day boundaries. No new storage, event writes or worker tasks.
- **Application Analytics** (`autoapply_agent.services.application_analytics`, `application_analytics_render`; `GET /applications/analytics`, MCP `application_analytics`): read-only job-search analytics rebuilt from each application's stage path in `application_events`, cut at an injected `as_of`. One query (the scoped applications with their job, source and events, so everything comes from one snapshot) and one pass produce the funnel, conversions, rates with n and Wilson 95 % intervals, response and stage durations, outcomes, breakdowns, weekly cohorts and stale applications; it uses the tracker's filter builder and the decision engine's priority tiers, and renders JSON, a tidy CSV or Markdown. See [docs/guides/APPLICATION_ANALYTICS_GUIDE.md](docs/guides/APPLICATION_ANALYTICS_GUIDE.md).
- **Interviews and contacts** (`autoapply_agent.services.interviews`, `contacts`, `interview_export`; routes in `api/routes_interviews.py` and `api/routes_contacts.py`): interview rounds of tracked applications (UTC start plus IANA zone, duration, place, interviewers, status, outcome) and a contacts book linked to applications with a relationship. Every change appends `interview_*` / `contact_*` events to the application's timeline at `revision + 1`, so lost races are `409` like stage moves; scheduling never moves a stage (a `stage_suggestion` is computed from `application_stages`). Upcoming/past windows count calendar days in an IANA zone; the iCalendar feed reuses the follow-up feed's RFC 5545 helpers. See [docs/guides/INTERVIEWS_AND_CONTACTS_GUIDE.md](docs/guides/INTERVIEWS_AND_CONTACTS_GUIDE.md).
- **Run Schedules** (`autoapply_agent.services.cron`, `schedules`, `scheduler`; routes in `api/routes_schedules.py`): recurring discovery runs. `run_schedules` stores the run parameters of `POST /runs` plus a cadence (`interval_minutes` anchored at `start_at`, or a five-field cron evaluated with `zoneinfo` in an IANA time zone: nonexistent local times skipped, ambiguous ones fire once); `run_schedule_events` is the append-only history. `RunScheduler` (started from the lifespan next to the worker, injectable clock) lists due schedules every `SCHEDULER_TICK_SECONDS` and handles each in its own transaction: it queues the run through `services.runs.enqueue_run` (the code behind `POST /runs`) and claims the fire with one conditional `UPDATE` on `next_run_at` + `last_run_id` + `updated_at`, so concurrent ticks, processes or manual triggers never double-fire and a decision taken on configuration a `PATCH` has since changed rolls back. Buffered fires are only selected once the run they wait for has ended, so they never fill a tick's batch. Overlap policies `skip` / `buffer_one`, missed fires coalesced into one run, pause / resume without catch-up, deterministic jitter. See [docs/guides/RUN_SCHEDULES_GUIDE.md](docs/guides/RUN_SCHEDULES_GUIDE.md).
- **[Source detection](docs/guides/SOURCE_DETECTION_GUIDE.md)** (`autoapply_agent.services.source_detection`; route in `api/routes_source_configs.py`): a pure function from the text of a careers link to the boards it names. It has no network access and no state; the route only compares the result with the stored sources.
- **[Saved searches](docs/guides/SAVED_SEARCHES_GUIDE.md)** (`autoapply_agent.services.saved_searches`; routes in `api/routes_saved_searches.py`): named `GET /jobs` filters. `resolve_filters` and `build_conditions` in `job_search` decide the matches for both. A job is new until its `seen_key`, a digest of the title, company and location (plus the URL if one is missing or the company is only a board host), is in `saved_search_seen`; no job id, posting group or "seen up to here" position is stored, so late, back-dated, merged or deleted captures cannot hide a job. Acknowledging first updates the search row, which serializes writers.
- **[Closed postings](docs/guides/CLOSED_POSTINGS_GUIDE.md)** (`autoapply_agent.services.posting_lifecycle`; `GET /jobs/lifecycle` and `GET /applications/postings` in `api/routes_lifecycle.py`, registered before the `/{id}` routes): when the list endpoint of a Greenhouse or Lever board states every posting (`BoardApiAdapter._is_whole_board`), the adapter returns `ListedJobs` and the worker stores that list in a savepoint next to `source.completed`. Status, returns and reposts are derived from the stored lists at request time, so there is no state to keep in sync. Captured jobs and board pages are never evidence.
- **MCP Server** (`autoapply_agent.mcp`, console script `career-search-mcp`): read-only, stdlib-only Model Context Protocol server over stdio (2026-07-28 stateless + 2025-11-25/2025-06-18 handshake). Its sixteen tools reuse `job_search`, `DeterministicScoringService.breakdown()`, `priority_tier_for_score()`, `read_queries`, `resume_match`, `application_tracker`, `application_analytics`, `interviews`, `contacts`, `schedules` and `saved_searches`; SQLite connections run `PRAGMA query_only`. See [docs/guides/MCP_SERVER_GUIDE.md](docs/guides/MCP_SERVER_GUIDE.md).
- **Read queries** (`autoapply_agent.services.read_queries`): run, run-event and source-config listings shared by the HTTP routes and the MCP server.
- **Worker** (`autoapply_agent.services.worker`): in-process async polling loop that claims queued runs.
- **Adapters** (`autoapply_agent.adapters`): [119 source types](docs/SUPPORTED_SOURCES.md) registered in `main.create_app`, including HTML parsers, public board APIs and the vendor-neutral `schema.org/JobPosting` parser (`jsonld`).
- **Agent Decision Engine** (`autoapply_agent.services.agent_decision`): deterministic scoring + rationale + priority + planning synthesis.
- **LLM Enrichment Service** (`autoapply_agent.services.llm_enrichment`): optional Gemini/Kimi/Claude/GPT summary augmentation for decision traces. Requests are shaped per model family (reasoning effort or thinking level, output cap, and sampling parameters only where the provider accepts them; see [CONFIGURATION.md](CONFIGURATION.md)), and provider failures fall back to deterministic-only output.
- **Domain Services** (`autoapply_agent.services.scoring`, `planning`): deterministic policy primitives used by the decision engine.
- **Persistence** (`autoapply_agent.db`): SQLAlchemy async models/session with SQLite.

## Agent Loop

The system follows an explicit Observe -> Decide -> Act loop:

1. **Observe:** source adapters fetch and parse public posting pages.
2. **Decide:** decision engine computes score, priority tier, matched terms, and rationale.
3. **Act:** worker optionally consumes provider LLM output, then persists job + decision trace (plus any pay range the adapter captured, which is informational and not part of the decision) and emits timeline events for API consumers.

Replay this loop with the [offline three-job board](docs/guides/PORTFOLIO_WALKTHROUGH.md#replay-the-offline-shortlist).
`score` and `plan_steps` are job fields; `raw.agent_decision` holds `priority_tier`,
`matched_query_terms` and `rationale`. The plan is text for the reviewer; there is
no plan executor. Join each job to its `agent.decision` event by run ID and posting URL.

## Run Lifecycle

1. Client creates run (`POST /runs`), or a due schedule fires -> run status `queued`, event `run.created` (with `schedule_id`, `trigger` and `scheduled_for` in its payload for scheduled runs).
2. Worker claims queued run -> status `running`, event `run.started`.
3. Worker resolves source configs, fetches jobs per source, and evaluates each job with the agent decision engine.
4. Worker persists source and summary events.
5. Run reaches terminal state: `completed`, `cancelled`, or `failed`.

## Run State Transitions

| From | To | Trigger |
|---|---|---|
| `queued` | `running` | Worker claim succeeds |
| `queued` | `cancelled` | API cancel requested before claim |
| `running` | `cancel_requested` | API cancel while run is active |
| `running` | `completed` | All enabled sources processed |
| `running` | `cancelled` | Worker observes `cancel_requested` flag |
| `running` | `failed` | Unhandled execution error, or the worker process died (see below) |
| `cancel_requested` | `cancelled` | Worker marks cancellation during processing, or its process died |

When no enabled source configs match a run, the worker sets `completed` and emits `run.no_sources` without emitting `run.completed`.

While a worker processes a run it refreshes the run's `updated_at` every 15 seconds. Every worker checks at start, before the scheduler of the same process (the API does not start if this check fails), and then between runs, for active runs that were not refreshed for 2 minutes: their process was killed or lost power. It ends them as `failed` (`cancelled` if a cancel was requested) with `"reason": "worker_stopped"` in the event payload. They are not queued again, and the jobs they had already stored stay in the feed.

## Persistence Model

- `Run`: lifecycle state and user query.
- `RunEvent`: ordered event stream for observability.
- `SourceConfig`: source adapter configuration.
- `SourceRead`: one complete list of a board read by a run: source, its address, board, start and end.
- `ListedPosting`: a posting of a board under the vendor's id, with the title, company, location and URL of the newest list.
- `PostingSighting`: a `SourceRead` had a `ListedPosting`.
- `Job`: normalized job snapshot tied to run, including `agent_decision` trace in `raw`, the posting's description in `raw.description` from the adapters that keep it (`jsonld`, and the five built on `adapters.board_api`, which reads a hosted board's public list endpoint once per board) (plain text, at most 10,000 characters; read by resume matching and the skill-demand report, never by the scorer), the captured pay in `raw.compensation` and its annualized, indexed `salary_min_annual` / `salary_max_annual` / `salary_currency` / `salary_interval` columns (`NULL` without pay).
- `Application`: one tracked job's pipeline card (stage, notes, applied date, follow-up, archived).
- `ApplicationEvent`: append-only, per-application numbered timeline of stage moves, follow-up changes, notes and archiving.
- `RunSchedule`: run parameters + cadence, `next_run_at` (planned fire, jitter included; `NULL` while paused), `buffered_at`, `last_run_id`, `paused` / `pause_note`.
- `RunScheduleEvent`: append-only schedule history (`fired`, `coalesced_misfire`, `triggered`, `buffered`, `skipped_overlap`, `paused`, `resumed`) with `run_id`, `scheduled_for`, `reason`, `details`.
- `SavedSearch`: unique name and the `GET /jobs` filters that were set, as given (`hours_old` stays relative).
- `SavedSearchSeen`: the `seen_key` of one acknowledged job for one saved search, with `seen_at`.

## Schedule Fire Decisions

| Situation when a fire is due | `overlap_policy` | Outcome (history kind) |
|---|---|---|
| Last run finished (or none) | any | Queue a run (`fired`; `coalesced_misfire` if several fires were missed) |
| Last run `queued` / `running` / `cancel_requested` | `skip` | No run (`skipped_overlap`) |
| Last run active, nothing buffered | `buffer_one` | Keep one fire (`buffered`), started by the first tick after the run ends (`fired`) |
| Last run active, a fire already buffered | `buffer_one` | No run (`skipped_overlap`) |
| Schedule paused | any | Not considered; resume plans the next fire after now |

Every decision plans `next_run_at` as the first fire after the tick (no catch-up storm).

## Event Contracts

- `run.created`, `run.started`, `run.completed`, `run.failed`, `run.cancelled`
- `run.no_sources` — run completed with no matching enabled sources (does not emit `run.completed`)
- `run.cancel_requested` — cancel flagged while run is active
- `run.cancel_ignored` — cancel requested on a terminal run, including one that finished
  while the cancel request waited for the database (the run keeps its final status)
- `source.started`, `source.completed`, `source.failed`, `source.unsupported`
- `agent.decision` with score, priority tier, and matched terms
- `agent.llm_enrichment` with provider/model metadata only when enrichment returned a usable summary; merely enabling a provider emits no such event

## Migrations

- Alembic scaffold included under `alembic/` and `alembic.ini`.
- Runtime creates tables for local simplicity; migrations are ready for incremental schema control.
- `d3a9f1c4b7e2` adds `applications` and `application_events` (`alembic upgrade head`; downgrade to `c41f2a7d9e60` drops them).
- `e5b8c2a7f913` adds the nullable `jobs.salary_*` columns and `ix_jobs_salary_currency_max_annual_created_at_id` (idempotent; downgrade to `d3a9f1c4b7e2` drops them). Startup `create_all` cannot add columns to an existing table, so existing databases must run `alembic upgrade head`.
- `f5c8a2d71b39` adds `run_schedules` and `run_schedule_events` (downgrade to `e5b8c2a7f913` drops them; runs and jobs are untouched).
- `b8d4f6a2c913` adds `contacts`, `application_contacts`, `interviews` and `interview_interviewers` (idempotent; `contacts` and `interviews` use SQLite `AUTOINCREMENT` so ids are never reused; downgrade to `f5c8a2d71b39` drops them and rewrites their `interview_*` / `contact_*` timeline events as `note_added` events the previous code can read).
- `a7e3d9b5c041` adds `saved_searches` and `saved_search_seen` (idempotent; downgrade to `b8d4f6a2c913` drops both, jobs are untouched).
- `c9e1b7d4a628` adds `source_reads`, `listed_postings` and `posting_sightings`, all empty (idempotent; downgrade to `a7e3d9b5c041` drops them, jobs and applications are untouched).
