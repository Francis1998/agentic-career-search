# Changelog

All notable changes to **agentic-career-search** are documented here.
Follows [Keep a Changelog](https://keepachangelog.com/en/1.0.0/).

## [Unreleased]

- **[Closed postings](docs/guides/CLOSED_POSTINGS_GUIDE.md)** (Alembic `c9e1b7d4a628`): `GET /applications/postings` lists the tracked applications whose posting is gone from its board, and `GET /jobs/lifecycle` the postings of a board as `open`, `gone` or `unknown` with first and last seen, returns and reposts. Runs now store the complete list that a Greenhouse or Lever board's own endpoint states. A posting is `gone` only if such a list had it and two later ones, at least an hour apart, did not; everything else, other sources and earlier runs included, is `unknown`. No request is added and no application is moved.
- **Gemini Helium is the default Gemini model** (`GEMINI_MODEL=gemini-helium`, was `gemini-3.8-flash`). The older model was kept only because it cost half as much, and that introductory price ends on 2026-12-31: from 2027-01-01 both cost $1.50 / $7.50 per 1M input / output tokens. Nothing changes if you set `GEMINI_MODEL` yourself, use another provider, or leave enrichment off (the default). Set `GEMINI_MODEL=gemini-3.8-flash` to go back.
- **[Source detection](docs/guides/SOURCE_DETECTION_GUIDE.md)** (`POST /source-configs/detect`): paste the link of a job board or of one job and get the `source_type`, the `base_url`, a free name and a body for `POST /source-configs`. It recognises 26 applicant-tracking systems from the text of the link and requests nothing. A link that names two boards returns both, a configured board returns its source id, and a company's own domain or a lookalike host is refused with a reason. Ten of the systems carry a warning: on the public boards tried on 2026-12-31 the adapters of nine mostly found no jobs, and iCIMS could not be checked.
- **Descriptions from five hosted job boards**: the `greenhouse`, `lever`, `ashby`, `recruitee` and `workable` adapters now store each posting's text in `raw.description`, as `jsonld` does. They read it from the vendor's public list endpoint with one extra request per board. `POST /jobs/match` and the skill reports therefore see the whole posting: match scores of these jobs change and are usually lower, because they no longer rest on one word in the title. Stated pay is captured for more jobs. Scores, priority tiers, CSV columns, the Atom feed's entry ids and LLM prompts do not change; `GET /jobs` and JSON Lines grow by up to 10,000 characters per job. See [Supported sources](docs/SUPPORTED_SOURCES.md#descriptions).
- Fixed boards that looked empty because their page is drawn by JavaScript (Ashby, Workable, some Recruitee sites) or redirects to the company's site (some Greenhouse boards): their postings now come from the same endpoint. If it fails, the source fails with the reason. The `company` of Ashby and Workable jobs is now the board's name (`acme`), as for Greenhouse and Lever, instead of the vendor's host, which made equal titles of two companies look like one job.
- Fixed pay read from amounts that are not the job's pay, found in real postings: budgets in brackets (`Funding for compute (~$15k/month)`), `COP $10.666.667` read as US dollars, `$1 - $2` placeholders, yearly amounts labelled hourly, and on-target earnings that widened a base range. `CAD $100,000` is now Canadian, not US, dollars.
- **Kept descriptions**: the `jsonld` adapter stores a posting's description as plain text in `raw.description` (at most 10,000 characters). `POST /jobs/match`, `GET /jobs/skills` and `POST /jobs/skills/gap` already read that field, but no adapter filled it, so for captured jobs they saw titles only. Jobs captured earlier are not changed. `scripts/demo_job_descriptions.py` shows the difference offline.
- Fixed job summaries that end mid-sentence: a GPT, Kimi or Gemini reply that was cut off at the output limit or stopped by a content filter was saved as the job's summary. It is now discarded, as Claude replies already were, and the deterministic result stands.
- **[Skill demand](docs/guides/SKILL_DEMAND_GUIDE.md)**: `GET /jobs/skills` counts the lexicon skills that the jobs matching the `GET /jobs` filters mention, with the share, a Wilson 95 % interval and the median annualized pay stated in one currency (never converted, hidden below 5 jobs), as JSON, CSV or Markdown. `POST /jobs/skills/gap` splits the same skills by whether a resume names or implies them; the resume has the limits and privacy rules of `POST /jobs/match`. At most the newest 5,000 jobs are read and the response says when more matched. It also counts jobs stored without a description: the current adapters store none, so for live captures the report reads titles only. No new table.
- **Kimi K3.2 Flash (`kimi-k3.2-flash`, verified 2026-12-29)** is documented as the low-cost Kimi choice for enrichment. Requests already ask it for `low` reasoning effort instead of its `max` default; a test now pins that. The default stays `kimi-k3.1-pro`.
- **Gemini Helium (`gemini-helium`, verified 2026-12-24)**: enrichment now sends it the Gemini 4 request (`thinkingLevel: LOW`, no `maxOutputTokens`). The generation was read from the digits in the model id, and this id has none, so the request had a 1,024-token cap and no thinking level: Helium then thinks at its `high` default inside that cap, which can end the turn before any text.
- **[Saved searches](docs/guides/SAVED_SEARCHES_GUIDE.md)** (`/saved-searches`, Alembic `a7e3d9b5c041`): keep `GET /jobs` filters under a name and list only the matches not acknowledged yet. Reading marks nothing; `POST /saved-searches/{id}/seen` marks exactly the jobs it names. A job is hidden only if one with the same title, company and location was acknowledged, so late, back-dated, merged or deleted captures never hide a new job. Includes an overview with new-match counts, an Atom feed per saved search and the read-only MCP tools `list_saved_searches` and `list_new_matches`.
- **Invalid input**: a request body with a number or text that JSON cannot write back, such as `1e309`, is now refused with `422` on every endpoint. It ended in a `500` before.
- **[Daily application agenda](docs/guides/APPLICATION_AGENDA_GUIDE.md)**: `GET /applications/agenda` combines follow-ups and interview rounds for open applications, showing the local calendar window first and older outstanding tasks next. Elapsed rounds are flagged for manual review without changing the tracker.
- Fixed runs that stayed `running` for ever after their process was killed. Their schedule answered `skipped_overlap` to every later fire, and cancelling only moved the run to `cancel_requested`. Workers now refresh `runs.updated_at` while they process a run and end active runs that were not refreshed for 2 minutes as `failed`, or `cancelled` if that was requested. No migration.
- **Model stack refresh (verified 2026-12-13)**: extended `_GPT_ALWAYS_REASONS` in `services/llm_enrichment.py` to cover OpenAI's current flagship `gpt-6.3-astra` (superseding `gpt-6.2-astra`) so `OPENAI_REASONING_EFFORT=none`/`minimal` clamps to `low` and omits `temperature` cleanly instead of failing with HTTP 400; updated `.env.example`, `README.md`, `CONFIGURATION.md`, `docs/CONFIGURATION.md`, and `tests/unit/test_llm_enrichment.py`.
- **Application analytics** (`GET /applications/analytics`, `services/application_analytics.py`, `services/application_analytics_render.py`, MCP `application_analytics`): job-search analytics computed from the tracker's recorded stage history (`application_events`), with no new table or index: the stage funnel (furthest forward stage reached; a later starting stage counts the earlier ones), stage-to-stage conversion with `still_open` / `closed`, response, interview and offer rates over applied applications, days to first response (median, p75, from `applied_at`) and days awaited so far, closed and open time in stage, outcomes with the stage each rejection left, breakdowns by source adapter, company (spellings grouped), score band (the decision engine's priority tiers), remote flag and stated pay, weekly ISO-week cohorts of the applied date in an IANA `timezone`, and stale applications (no stage change for `stale_after_days`, default 14). Every rate carries `numerator`, `denominator` (n), a Wilson 95 % score interval (pinned to Newcombe 1998 in the tests) and `small_sample` when n < 5; `caveats` state sample sizes, open applications, withdrawals recorded as `rejected` and that breakdowns are not causal. An injected `as_of` replays the history up to an instant. `format=csv` is a tidy, CSV-injection-safe table; `format=markdown` a compact report with captured text escaped. One query (one snapshot) for any number of applications (5,000 tested). The list, board, export and calendar endpoints (and MCP `list_applications`) share the new scope filters `source`, `source_config_id`, `applied_after` and `applied_before`. Demo data: `scripts/seed_analytics_demo.py`. Gap vs Huntr metrics, Teal's pipeline view and JobSync's dashboard. See `docs/guides/APPLICATION_ANALYTICS_GUIDE.md` and `assets/demo/application-analytics.gif`.
- Fixed application analytics edge cases found after #360 merged: each history is replayed as a sequence prefix up to `as_of` (a write stamped before the event recorded ahead of it no longer replays an interview without its move to applied), and the one query returns only the replayed events; a row without a `tracked` event starts in the stage its first recorded move left and keeps its `applied_at` until an event changes it; tracker event payloads keep fractional seconds for `applied_at` / `next_action_at`, and a whole-second applied date (as older payloads stored) times no response inside that second; the Markdown report and the MCP summary state the exact `as_of`; `scripts/seed_analytics_demo.py` refuses any database with rows in any table (run schedules included).
- **Interview rounds and contacts** (`/interviews`, `/contacts`, `services/interviews.py`, `services/contacts.py`, `services/interview_export.py`, Alembic `b8d4f6a2c913`): a contacts book (`name`, `title`, `company`, `email`, `phone`, `profile_url`, `notes`, `tags`) linked to tracked applications with a relationship (`recruiter`, `hiring_manager`, `interviewer`, `referrer`, `other`; `PUT` / `DELETE /applications/{id}/contacts/{contact_id}`; a contact still linked or listed as an interviewer cannot be deleted, `409`) and interview rounds per application (`POST /applications/{id}/interviews`: `kind` recruiter_screen/phone/technical/take_home/onsite/panel/final/other, `round`, `starts_at` stored in UTC plus an IANA `timezone` — a naive start is wall-clock time in that zone, spring-forward gaps are `422 local_time_nonexistent`, repeated hours resolve to the first occurrence — `duration_minutes`, `location`, http(s)-only `meeting_url`, interviewers from the contacts book, `status` scheduled/rescheduled/completed/cancelled/no_show and a consistent `outcome` pending/advanced/rejected/offer). `GET /interviews` lists `when=upcoming|past|all` with a window of `days` counted as calendar days of any `timezone` (correct across daylight-saving changes; `X-Window-Start` / `X-Window-End`), status/kind/outcome/application/interviewer filters and paging; `GET /interviews/export?format=csv|json` is CSV-injection safe; `GET /interviews/calendar.ics` is an RFC 5545 feed (UTC times, stable UIDs, `SEQUENCE` per recorded revision, cancelled rounds as `STATUS:CANCELLED`, folded and escaped lines; never notes, e-mail addresses or phone numbers). Every change appends `interview_scheduled` / `interview_updated` / `interview_deleted` / `contact_linked` / `contact_updated` / `contact_unlinked` to the application's timeline with the tracker's lost-race `409`. Scheduling never moves a stage: interviews carry a `stage_suggestion` (legal `path` from the state machine) the user applies. Read-only MCP tools `list_interviews` and `list_contacts`. Gap vs JobSync (job stages with interviewers, contacts linked to jobs), Huntr and Teal (contacts and interviews per job). Real demo GIF `assets/demo/interviews-contacts.gif`; see `docs/guides/INTERVIEWS_AND_CONTACTS_GUIDE.md`.
- Added a [key-free discovery replay](docs/guides/PORTFOLIO_WALKTHROUGH.md#replay-the-offline-shortlist) that runs a synthetic JSON-LD board through the API and worker and saves the ranked jobs, resume matches and ordered events for inspection.
- Fixed JSON-LD `url` lists and `{"@id": ...}` references falling back to the board URL, which caused the worker to silently discard distinct jobs during per-run URL deduplication.
- **Pay transparency** (`services/compensation.py`, Alembic `e5b8c2a7f913`): discovery captures the pay range a posting states as a typed `Compensation` (`min_amount`, `max_amount`, ISO 4217 `currency`, `interval` hour/day/week/month/year, `annual_min`/`annual_max` with hour ×2080, day ×260, week ×52, month ×12, `source` structured/description, `snippet`), stored in `raw.compensation` and four nullable indexed columns (`salary_min_annual`, `salary_max_annual`, `salary_currency`, `salary_interval`). The `jsonld` adapter reads schema.org `baseSalary` (falling back to `salaryCurrency`), else the description text; the deterministic text extractor handles `$120,000 - $150,000`, `$120k–$150k`, `USD 120,000 to 150,000`, `$45/hr`, `£50,000–£60,000`, `€60.000`, `CA$90K` and rejects funding/revenue (`$5M Series A`, `$1B revenue`), stipends, bonuses, 401(k), years, one-sided and mixed-currency figures; several ranges give their widest envelope; unknown pay stays `null`. `GET /jobs`, `/jobs/export`, `/jobs/feed.atom`, `POST /jobs/match` and MCP `search_jobs` / `match_resume_to_jobs` take `min_salary` / `max_salary` (annualized overlap), `salary_currency`, `has_salary`; `sort=salary` (highest first, keyset-paged); pay comparisons require `salary_currency` (`422` otherwise, never converted). CSV export appends seven pay columns, Atom summaries add `Pay: ...`, MCP job records add `pay`. Informational only: never scored or used to decide. Gap vs JobSpy (`min_amount`/`max_amount`/`interval`/`salary_source`, `enforce_annual_salary`) and Google JobPosting `baseSalary`. Existing databases: `alembic upgrade head`; older jobs get pay when re-captured (no backfill). See `docs/guides/PAY_TRANSPARENCY_GUIDE.md` and `assets/demo/pay-transparency.gif`.
- **Run schedules** (`/schedules`, `services/cron.py`, `services/schedules.py`, `services/scheduler.py`, Alembic `f5c8a2d71b39`): recurring discovery runs so the feed stays fresh without an external cron job. A schedule stores the run parameters of `POST /runs` (validated by the same fields) plus a cadence: `interval_minutes` (15–43,200, anchored at `start_at`) or a five-field `cron` (lists, ranges, steps, names, macros, crontab(5) day-of-month OR day-of-week rule) evaluated in an IANA `timezone` with an in-house, stdlib-only parser (nonexistent DST times skipped, repeated ones fire once). The in-process `RunScheduler` (`ENABLE_SCHEDULER`, `SCHEDULER_TICK_SECONDS`, injectable clock) claims each due fire with one conditional `UPDATE` in the transaction that queues its run (through `services/runs.enqueue_run`, now shared with `POST /runs`), so ticks, processes and manual triggers never double-fire. Overlap policies `skip` / `buffer_one`, missed fires coalesced into one run (no catch-up storm), pause with a note, resume without catch-up, trigger now (honours the overlap policy), deterministic jitter (≤ 600 s), append-only history (`fired`, `coalesced_misfire`, `triggered`, `buffered`, `skipped_overlap`, `paused`, `resumed`) and `GET /schedules/preview` to dry-run an expression; invalid expressions are FastAPI-shaped `422`s. MCP: read-only `list_schedules` / `get_schedule`. Schedules only discover and score jobs. Guide: [docs/guides/RUN_SCHEDULES_GUIDE.md](docs/guides/RUN_SCHEDULES_GUIDE.md) with a real demo GIF.
- **Application tracker** (`/applications`, `services/application_tracker.py`, `services/application_export.py`, Alembic `d3a9f1c4b7e2`): persistent pipeline over captured jobs in new `applications` and append-only `application_events` tables. Stage moves (`saved → applied → interview → offer → accepted / rejected`) use the transition rules of `services/application_stages.py` as the single state machine (illegal moves `409`, nothing changes). `POST /applications` (`404` unknown job, `409` already tracked or same posting URL), `GET /applications` (stage, company, q, overdue/due follow-ups, archived, sort, paging), `GET /applications/board`, `GET`/`PATCH /applications/{id}`, `GET /applications/{id}/events`, archive/unarchive, `GET /applications/export?format=csv|jsonl` (CSV-injection safe) and a read-only iCalendar follow-up feed `GET /applications/calendar.ics`. Read-only MCP tools `list_applications` and `get_application`. Boundary validation (stage enum, dates, text sizes, control characters, SQLite integer range). Gap vs JobSync, Huntr and Teal job trackers. Local bookkeeping only: never submits applications or contacts employers. See `docs/guides/APPLICATION_TRACKER_GUIDE.md` and `assets/demo/application-tracker.gif`.
- **Read-only MCP server** (`src/autoapply_agent/mcp/`, console script `career-search-mcp`, `python -m autoapply_agent.mcp`): AI assistants (Claude Desktop, Claude Code, VS Code, Cursor) can search and explain the persisted job feed over stdio. Stdlib-only, dual-era Model Context Protocol: stateless `2026-07-28` (`server/discover`, `_meta` versioning, `-32022` for unsupported versions) plus the legacy `2025-11-25` / `2025-06-18` `initialize` handshake. Six read-only tools reuse the existing services: `search_jobs` (the `GET /jobs` filters, sort, dedupe and paging, `limit` ≤ 50), `get_job` (score + full decision trace), `explain_job_score` (plain-language scorer breakdown, no LLM), `list_runs`, `get_run` (recent events) and `list_sources`. No write tools by design (HITL); SQLite connections run `PRAGMA query_only`; STDOUT is protocol-only, logs go to STDERR without arguments, results or SQL; optional `--audit-log` JSONL holds tool name, per-process HMAC of the arguments, result count and duration. Gap vs JobSpy-wrapper and browser-session job-board MCP servers that re-scrape live boards on every call. Shared helpers keep HTTP and MCP on one code path: `DeterministicScoringService.breakdown()`, `priority_tier_for_score()`, `capture_window_start()`, `services/read_queries.py`. Offline demo data through the real worker: `scripts/seed_mcp_demo.py`; scripted client: `scripts/mcp_demo_session.py`; `scripts/generate_demo_gif.py` renders real transcripts (`--only`). See `docs/guides/MCP_SERVER_GUIDE.md`.
- **Breaking:** platform-neutral naming for networking channels and the headline scorer. `ProfileHeadlineKeywordScorer` / `ProfileHeadlineReport` now live in `services/profile_headline.py` (see `docs/guides/PROFILE_HEADLINE_KEYWORD_SCORER_GUIDE.md`). `RecruiterOutreachDraftService`, `ReferralIntroDraftService` and `ThankYouNoteOutlinePlanner` accept `channel="email"` or `channel="dm"` (direct message) and reject the previous platform-specific value; `ApplicationFollowUpCadencePlanner` now defaults to `["email", "dm"]`. Docs, docstrings and test fixtures use platform-neutral wording.
- `NeonatalIcuLeaveGapAdvisor` (`services/neonatal_icu_leave_gap.py`): offline HITL neonatal ICU leave day coverage bands (never auto-approves). Gap vs Rippling/Workday/Lattice neonatal-ICU parental leave planners. Distinct from `ParentalBondingLeaveGapAdvisor` / `ParentalLeaveGapAdvisor`. Optional later polish via GPT-6.1 / Claude Sonnet 5.5 / Gemini 3.x / Kimi K3. See `docs/guides/NEONATAL_ICU_LEAVE_GAP_ADVISOR_GUIDE.md`.
- `MiscarriageLeaveGapAdvisor` (`services/miscarriage_leave_gap.py`): offline HITL miscarriage leave day coverage bands (never auto-approves). Gap vs Rippling/Workday/BambooHR miscarriage / pregnancy-loss leave planners. Distinct from `BereavementLeaveGapAdvisor` / `ParentalLeaveGapAdvisor`. Optional later polish via GPT-6.1 / Claude Sonnet 5.5 / Gemini 3.x / Kimi K3. See `docs/guides/MISCARRIAGE_LEAVE_GAP_ADVISOR_GUIDE.md`.
- `QsehraAllowanceGapAdvisor` (`services/qsehra_allowance_gap.py`): offline HITL QSEHRA allowance coverage bands (never auto-approves). Gap vs Take Command/PeopleKeep/WiserAdvise QSEHRA allowance planners. Distinct from `HsaEmployerSeedGapAdvisor` / `HsaContributionGapAdvisor`. Optional later polish via GPT-6.1 / Claude Sonnet 5.5 / Gemini 3.x / Kimi K3. See `docs/guides/QSEHRA_ALLOWANCE_GAP_ADVISOR_GUIDE.md`.
- `VisionInsuranceBuyupGapAdvisor` (`services/vision_insurance_buyup_gap.py`): offline HITL `offered_usd` vs `needed_usd` coverage bands (never auto-approves). Gap vs VSP/EyeMed/Davis Vision buy-up allowance planners. Distinct from `DisabilityInsuranceBuyupGapAdvisor` / `LifeInsuranceCoverageGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/VISION_INSURANCE_BUYUP_GAP_ADVISOR_GUIDE.md`.
- `CommuterStipendRolloverGapAdvisor` (`services/commuter_stipend_rollover_gap.py`): offline HITL `offered_usd` vs `needed_usd` coverage bands (never auto-approves). Gap vs WageWorks/Edenred/CommuterBenefits.com year-end rollover planners. Distinct from `TransitCommuteBenefitGapAdvisor` / `ClimateCommuteOffsetGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/COMMUTER_STIPEND_ROLLOVER_GAP_ADVISOR_GUIDE.md`.
- `FertilityEggFreezingStorageGapAdvisor` (`services/fertility_egg_freezing_storage_gap.py`): offline HITL `offered_usd` vs `needed_usd` coverage bands (never auto-approves). Gap vs Carrot/Progyny/Maven egg-freezing annual storage-fee planners. Distinct from `FertilityIvfCycleGapAdvisor` / `FertilityBenefitGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/FERTILITY_EGG_FREEZING_STORAGE_GAP_ADVISOR_GUIDE.md`.
- `CriticalIllnessInsuranceGapAdvisor` (`services/critical_illness_insurance_gap.py`): offline HITL `offered_usd` vs `needed_usd` coverage bands (never auto-approves). Gap vs Unum/Aflac/MetLife critical-illness insurance planners. Distinct from `LtdDisabilityGapAdvisor` / `LifeInsuranceCoverageGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/CRITICAL_ILLNESS_INSURANCE_GAP_ADVISOR_GUIDE.md`.


- `HsaEmployerSeedGapAdvisor` (`services/hsa_employer_seed_gap.py`): offline HITL `offered_usd` vs `needed_usd` coverage bands (never auto-approves). Gap vs WageWorks/Optum/Fidelity HSA employer-seed planners. Distinct from `HsaContributionGapAdvisor` / `DependentCareFsaGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/HSA_EMPLOYER_SEED_GAP_ADVISOR_GUIDE.md`.


- `MentalHealthSessionCapGapAdvisor` (`services/mental_health_session_cap_gap.py`): offline HITL `offered_sessions` vs `needed_sessions` coverage bands (never auto-approves). Gap vs Lyra/Spring Health/Modern Health mental-health session-cap planners. Distinct from `MentalHealthEapSessionGapAdvisor` / `WellnessStipendGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/MENTAL_HEALTH_SESSION_CAP_GAP_ADVISOR_GUIDE.md`.


- `RemoteStipendClawbackGapAdvisor` (`services/remote_stipend_clawback_gap.py`): offline HITL `offered_usd` vs `needed_usd` coverage bands (never auto-approves). Gap vs Deel/Remote.com/Rippling remote stipend clawback planners. Distinct from `HomeOfficeStipendGapAdvisor` / `RelocationPackageGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/REMOTE_STIPEND_CLAWBACK_GAP_ADVISOR_GUIDE.md`.

- `WellnessStipendRolloverGapAdvisor` (`services/wellness_stipend_rollover_gap.py`): offline HITL `offered_usd` vs `needed_usd` coverage bands (never auto-approves). Gap vs Rippling/Lattice/Wellhub wellness stipend year-end rollover planners. Distinct from `WellnessStipendGapAdvisor` / `GymMembershipGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/WELLNESS_STIPEND_ROLLOVER_GAP_ADVISOR_GUIDE.md`.

- `ClimateCommuteOffsetGapAdvisor` (`services/climate_commute_offset_gap.py`): offline HITL `offered_usd` vs `needed_usd` coverage bands (never auto-approves). Gap vs Watershed/Normative/Sweep climate commute-carbon offset planners. Distinct from `ClimateResilienceLeaveGapAdvisor` / `TransitCommuteBenefitGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/CLIMATE_COMMUTE_OFFSET_GAP_ADVISOR_GUIDE.md`.

- `EmergencyBackupChildcareGapAdvisor` (`services/emergency_backup_childcare_gap.py`): offline HITL `offered_usd` vs `needed_usd` coverage bands (never auto-approves). Gap vs Bright Horizons/Care.com/Rippling emergency backup-childcare planners. Distinct from `ChildcareSubsidyGapAdvisor` / `ParentalBondingLeaveGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/EMERGENCY_BACKUP_CHILDCARE_GAP_ADVISOR_GUIDE.md`.

- `SabbaticalTravelStipendGapAdvisor` (`services/sabbatical_travel_stipend_gap.py`): offline HITL `offered_usd` vs `needed_usd` coverage bands (never auto-approves). Gap vs Notion/Rippling/Deel sabbatical-travel stipend planners. Distinct from `SabbaticalAccrualGapAdvisor` / `SabbaticalPayRateGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/SABBATICAL_TRAVEL_STIPEND_GAP_ADVISOR_GUIDE.md`.

- `Q4BonusCliffGapAdvisor` (`services/q4_bonus_cliff_gap.py`): offline HITL `offered_usd` vs `needed_usd` coverage bands (never auto-approves). Gap vs Rippling/Lattice/BambooHR Q4 bonus-cliff planners. Distinct from `RetentionBonusCliffAdvisor` / `YearEndBonusProrataGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/Q4_BONUS_CLIFF_GAP_ADVISOR_GUIDE.md`.

- `FertilityIvfCycleGapAdvisor` (`services/fertility_ivf_cycle_gap.py`): offline HITL `offered_usd` vs `needed_usd` coverage bands (never auto-approves). Gap vs Carrot/Progyny/Maven IVF cycle-coverage planners. Distinct from `FertilityBenefitGapAdvisor` / `FertilityMedicationCoverageGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/FERTILITY_IVF_CYCLE_GAP_ADVISOR_GUIDE.md`.
- `CybersecurityStipendGapAdvisor` (`services/cybersecurity_stipend_gap.py`): offline HITL `offered_usd` vs `needed_usd` coverage bands (never auto-approves). Gap vs Notion/Rippling/Deel cybersecurity / hardware-security stipend planners. Distinct from `HomeOfficeStipendGapAdvisor` / `CellPhoneStipendGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/CYBERSECURITY_STIPEND_GAP_ADVISOR_GUIDE.md`.
- `PetAdoptionStipendGapAdvisor` (`services/pet_adoption_stipend_gap.py`): offline HITL `offered_usd` vs `needed_usd` coverage bands (never auto-approves). Gap vs Rippling/Lattice/BambooHR pet-adoption stipend planners. Distinct from `PetInsuranceGapAdvisor` / `PetBereavementLeaveGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/PET_ADOPTION_STIPEND_GAP_ADVISOR_GUIDE.md`.
- `BereavementTravelGapAdvisor` (`services/bereavement_travel_gap.py`): offline HITL `offered_usd` vs `needed_usd` coverage bands (never auto-approves). Gap vs Rippling/Workday/BambooHR bereavement-travel stipend planners. Distinct from `BereavementLeaveGapAdvisor` / `PetBereavementLeaveGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/BEREAVEMENT_TRAVEL_GAP_ADVISOR_GUIDE.md`.
- `HousingStipendColaGapAdvisor` (`services/housing_stipend_cola_gap.py`): offline HITL `offered_usd` vs `needed_usd` coverage bands (never auto-approves). Gap vs Rippling/Deel/Remote.com housing stipend COLA planners. Distinct from `HousingAllowanceGapAdvisor` / `HomeOfficeStipendGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/HOUSING_STIPEND_COLA_GAP_ADVISOR_GUIDE.md`.
- `StockOptionReloadGapAdvisor` (`services/stock_option_reload_gap.py`): offline HITL `offered_usd` vs `needed_usd` coverage bands (never auto-approves). Gap vs Carta/Pulley/Shareworks stock-option reload planners. Distinct from `StockOptionExerciseWindowAdvisor` / `EquityRefreshGrantGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/STOCK_OPTION_RELOAD_GAP_ADVISOR_GUIDE.md`.
- `EquityRefreshGrantGapAdvisor` (`services/equity_refresh_grant_gap.py`): offline HITL `offered_usd` vs `needed_usd` coverage bands (never auto-approves). Gap vs Carta/Pulley/Shareworks equity-refresh grant planners. Distinct from `PhantomEquityLiquidityGapAdvisor` / `RsuSupplementalWithholdingGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/EQUITY_REFRESH_GRANT_GAP_ADVISOR_GUIDE.md`.
- `SabbaticalPayRateGapAdvisor` (`services/sabbatical_pay_rate_gap.py`): offline HITL `offered_pct` vs `needed_pct` coverage bands (never auto-approves). Gap vs Lattice/Culture Amp/Workday sabbatical pay-rate planners. Distinct from `SabbaticalAccrualGapAdvisor` / `UnlimitedPtoUtilizationGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/SABBATICAL_PAY_RATE_GAP_ADVISOR_GUIDE.md`.
- `AdoptionTravelGapAdvisor` (`services/adoption_travel_gap.py`): offline HITL `offered_usd` vs `needed_usd` coverage bands (never auto-approves). Gap vs Carrot/Progyny/Maven adoption-travel stipend planners. Distinct from `AdoptionAssistanceGapAdvisor` / `AdoptionLeaveTopUpGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/ADOPTION_TRAVEL_GAP_ADVISOR_GUIDE.md`.
- `PhantomEquityLiquidityGapAdvisor` (`services/phantom_equity_liquidity_gap.py`): offline HITL `offered_usd` vs `needed_usd` coverage bands (never auto-approves). Gap vs Carta/Pulley/Shareworks phantom-equity liquidity planners. Distinct from `EsppContributionGapAdvisor` / `IpoLockupReleaseGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/PHANTOM_EQUITY_LIQUIDITY_GAP_ADVISOR_GUIDE.md`.
- `DisabilityInsuranceBuyupGapAdvisor` (`services/disability_insurance_buyup_gap.py`): offline HITL `offered_pct` vs `needed_pct` coverage bands (never auto-approves). Gap vs Unum/Lincoln Financial/MetLife disability insurance buy-up planners. Distinct from `LtdDisabilityGapAdvisor` / `CobraContinuationGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/DISABILITY_INSURANCE_BUYUP_GAP_ADVISOR_GUIDE.md`.
- `LongTermCareInsuranceGapAdvisor` (`services/long_term_care_insurance_gap.py`): offline HITL `offered_usd` vs `needed_usd` coverage bands (never auto-approves). Gap vs Unum/Guardian/Colonial Life long-term-care insurance planners. Distinct from `LtdDisabilityGapAdvisor` / `LifeInsuranceCoverageGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/LONG_TERM_CARE_INSURANCE_GAP_ADVISOR_GUIDE.md`.
- `RelocationLumpSumTaxGrossUpGapAdvisor` (`services/relocation_lump_sum_tax_gross_up_gap.py`): offline HITL `offered_usd` vs `needed_usd` coverage bands (never auto-approves). Gap vs Remote.com/Deel/Rippling relocation lump-sum tax gross-up planners. Distinct from `RemoteWorkStipendTaxGapAdvisor` / `TaxEqualizationGrossUpAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/RELOCATION_LUMP_SUM_TAX_GROSS_UP_GAP_ADVISOR_GUIDE.md`.
- `EsppContributionGapAdvisor` (`services/espp_contribution_gap.py`): offline HITL `offered_pct` vs `needed_pct` coverage bands (never auto-approves). Gap vs Carta/Shareworks/E*TRADE ESPP contribution planners. Distinct from `EsppLookbackGapAdvisor` / `RsuSupplementalWithholdingGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/ESPP_CONTRIBUTION_GAP_ADVISOR_GUIDE.md`.
- `StudentLoanForgivenessMatchGapAdvisor` (`services/student_loan_forgiveness_match_gap.py`): offline HITL `offered_usd` vs `needed_usd` coverage bands (never auto-approves). Gap vs Peanut Butter/Goodly/Gradifi student-loan forgiveness match planners. Distinct from `StudentLoanRepaymentGapAdvisor` / `TuitionReimbursementCapGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/STUDENT_LOAN_FORGIVENESS_MATCH_GAP_ADVISOR_GUIDE.md`.
### Added
- **Resume-to-job match** (`POST /jobs/match` in `api/routes_match.py`, MCP tool `match_resume_to_jobs`, `services/skill_extraction.py`, `services/resume_match.py`): rank the captured feed against resume text. Deterministic skill extraction with a curated 254-skill lexicon of technical and business skills (aliases such as `k8s` → `kubernetes`, `Postgres` → `postgresql`, `JS` → `javascript`, `ML` → `machine learning`; symbol-aware boundaries for `C++`, `C#`, `.NET`, `Node.js`, `CI/CD`; case-sensitive ambiguous words with context rules so `Go above and beyond`, `R&D`, `Series C` or `Excel at` are not skills; resume-side implied skills such as `postgresql` → `sql`). `match_score` is the share of a posting's skills on the resume (coverage math shared with `AtsKeywordCoverageScorer` via the new `keyword_coverage()`), with `matched_skills`, `missing_skills`, optional `extra_skills` and a one-line `explanation`; `sort=match|blend` (0.7 × match + 0.3 × deterministic score) with deterministic tie-breaks; the `GET /jobs` filters through `job_search.iter_jobs` (`dedupe` on by default); `?format=csv` through the export's OWASP CSV-injection hardening. Privacy: the body is read and capped by the route (1 MiB → `413`, `resume_text` ≤ 50,000 characters → `422`, non-JSON → `415`), validation errors never echo input, and the resume is never persisted or logged (one log line with its SHA-256 digest; the MCP audit log keeps its keyed argument hash). `scripts/seed_demo_jobs.py` now gives demo jobs a short `raw.description`; synthetic sample resume `docs/guides/RESUME_JOB_MATCH_SAMPLE_RESUME.txt`; demo GIF rendered from a real terminal transcript. Gap vs Resume-Matcher (tailors a resume to one pasted job description) and JobSpy (scrapes, no matching). See `docs/guides/RESUME_JOB_MATCH_GUIDE.md`.
- **Job search, export & feed API** (`api/routes_jobs.py`, `services/job_search.py`,
  `services/job_export.py`), inspired by JobSpy's unified filters and one-call CSV
  export: `GET /jobs` gains `q`, `company`, `location`, `remote`, `min_score`,
  `source_config_id`, `created_after`, `hours_old`, `sort=newest|score`, `dedupe`
  and `offset` (total in `X-Total-Count`; defaults unchanged), plus
  `GET /jobs/{job_id}`, streamed `GET /jobs/export?format=csv|jsonl` (OWASP
  CSV-injection hardening, http(s)-only links) and an RFC 4287
  `GET /jobs/feed.atom` with entry ids that stay stable across re-captures, board
  mirrors and time windows. New composite indexes `ix_jobs_created_at_id` and
  `ix_jobs_score_created_at_id` (Alembic `c41f2a7d9e60`) back the orderings and keyset
  export batches. `scripts/seed_demo_jobs.py` seeds demo data. See
  `docs/guides/JOB_SEARCH_EXPORT_GUIDE.md`.
- `ProfessionalDevelopmentStipendGapAdvisor` (`services/professional_development_stipend_gap.py`): offline HITL `offered_usd` vs `needed_usd` coverage bands (never auto-approves). Gap vs Guild/Workday professional-development stipend planners. Distinct from `LearningStipendGapAdvisor` / `TuitionReimbursementCapGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/PROFESSIONAL_DEVELOPMENT_STIPEND_GAP_ADVISOR_GUIDE.md`.
- `CaregivingLeaveTopUpGapAdvisor` (`services/caregiving_leave_top_up_gap.py`): offline HITL `offered_days` vs `needed_days` coverage bands (never auto-approves). Gap vs Wellthy/Cariloop/Torchlight caregiving leave top-up planners. Distinct from `CaregiverBackupCareGapAdvisor` / `CaregiverRespiteGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/CAREGIVING_LEAVE_TOP_UP_GAP_ADVISOR_GUIDE.md`.
- `ClimateResilienceLeaveGapAdvisor` (`services/climate_resilience_leave_gap.py`): offline HITL `offered_days` vs `needed_days` coverage bands (never auto-approves). Gap vs Rippling/Workday/BambooHR climate-resilience leave planners. Distinct from `DisasterReliefLeaveGapAdvisor` / `CaregiverRespiteGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/CLIMATE_RESILIENCE_LEAVE_GAP_ADVISOR_GUIDE.md`.
- Security: bump locked deps so `pip-audit` is clean on main (pillow>=13.0.0, anyio>=4.14.2, certifi>=2026.10.23, soupsieve>=2.9).
- `TuitionReimbursementCapGapAdvisor` (`services/tuition_reimbursement_cap_gap.py`): offline HITL `offered_usd` vs `needed_usd` coverage bands (never auto-approves). Gap vs Guild/EdAssist/Workday tuition reimbursement annual-cap planners. Distinct from `TuitionReimbursementGapAdvisor` / `LearningStipendGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/TUITION_REIMBURSEMENT_CAP_GAP_ADVISOR_GUIDE.md`.
- `FamilyBuildingLeaveGapAdvisor` (`services/family_building_leave_gap.py`): offline HITL `offered_days` vs `needed_days` coverage bands (never auto-approves). Gap vs Carrot/Progyny/Maven family-building leave planners. Distinct from `FertilityBenefitGapAdvisor` / `SurrogacyBenefitGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/FAMILY_BUILDING_LEAVE_GAP_ADVISOR_GUIDE.md`.
- `AdoptionLeaveTopUpGapAdvisor` (`services/adoption_leave_top_up_gap.py`): offline HITL `offered_days` vs `needed_days` coverage bands (never auto-approves). Gap vs Rippling/Workday/BambooHR adoption leave top-up planners. Distinct from `AdoptionAssistanceGapAdvisor` / `ParentalBondingLeaveGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/ADOPTION_LEAVE_TOP_UP_GAP_ADVISOR_GUIDE.md`.
- `CellPhoneStipendGapAdvisor` (`services/cell_phone_stipend_gap.py`): offline HITL `offered_usd` vs `needed_usd` coverage bands (never auto-approves). Gap vs Rippling/Gusto/BambooHR cell-phone stipend planners. Distinct from `InternetStipendGapAdvisor` / `HomeOfficeStipendGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/CELL_PHONE_STIPEND_GAP_ADVISOR_GUIDE.md`.
- `CoworkingStipendGapAdvisor` (`services/coworking_stipend_gap.py`): offline HITL `offered_usd` vs `needed_usd` coverage bands (never auto-approves). Gap vs WeWork/Industrious/Deskpass coworking stipend planners. Distinct from `HomeOfficeStipendGapAdvisor` / `RemoteWorkEquipmentGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/COWORKING_STIPEND_GAP_ADVISOR_GUIDE.md`.
- `InternetStipendGapAdvisor` (`services/internet_stipend_gap.py`): offline HITL `offered_usd` vs `needed_usd` coverage bands (never auto-approves). Gap vs Rippling/Deel/Remote.com internet stipend planners. Distinct from `HomeOfficeStipendGapAdvisor` / `CommuteStipendGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/INTERNET_STIPEND_GAP_ADVISOR_GUIDE.md`.
- `EldercareFsaGapAdvisor` (`services/eldercare_fsa_gap.py`): offline HITL `offered_usd` vs `needed_usd` coverage bands (never auto-approves). Gap vs WageWorks/BenefitWallet/Optum eldercare FSA planners. Distinct from `DependentCareFsaGapAdvisor` / `EldercareLeaveDaysGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/ELDERCARE_FSA_GAP_ADVISOR_GUIDE.md`.
- `VolunteerPtoGapAdvisor` (`services/volunteer_pto_gap.py`): offline HITL `offered_days` vs `needed_days` coverage bands (never auto-approves). Gap vs Benevity/YourCause/DoubletheDonation volunteer PTO planners. Distinct from `EmployeeVolunteerHoursGapAdvisor` / `ElectionDayPtoGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/VOLUNTEER_PTO_GAP_ADVISOR_GUIDE.md`.
- `RemoteWorkEquipmentGapAdvisor` (`services/remote_work_equipment_gap.py`): offline HITL `offered_usd` vs `needed_usd` coverage bands (never auto-approves). Gap vs Rippling/Deel/Remote.com remote-work equipment stipend planners. Distinct from `HomeOfficeStipendGapAdvisor` / `RemoteWorkStipendTaxGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/REMOTE_WORK_EQUIPMENT_GAP_ADVISOR_GUIDE.md`.
- `CommuteStipendGapAdvisor` (`services/commute_stipend_gap.py`): offline HITL `offered_usd` vs `needed_usd` coverage bands (never auto-approves). Gap vs Edenred/WageWorks/CommuterBenefits commute stipend planners. Distinct from `RemoteWorkStipendTaxGapAdvisor` / `WellnessStipendGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/COMMUTE_STIPEND_GAP_ADVISOR_GUIDE.md`.
- `CaregiverRespiteGapAdvisor` (`services/caregiver_respite_gap.py`): offline HITL `offered_days` vs `needed_days` coverage bands (never auto-approves). Gap vs Wellthy/Cariloop/Torchlight caregiver respite planners. Distinct from `CaregiverBackupCareGapAdvisor` / `ParentalBondingLeaveGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/CAREGIVER_RESPITE_GAP_ADVISOR_GUIDE.md`.
- `StudentLoanRefinanceStipendGapAdvisor` (`services/student_loan_refinance_stipend_gap.py`): offline HITL `offered_usd` vs `needed_usd` coverage bands (never auto-approves). Gap vs SoFi/CommonBond/Gradifi student-loan refinance stipend planners. Distinct from `StudentLoanRepaymentGapAdvisor` / `TuitionReimbursementGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/STUDENT_LOAN_REFINANCE_STIPEND_GAP_ADVISOR_GUIDE.md`.
- `FertilityMedicationCoverageGapAdvisor` (`services/fertility_medication_coverage_gap.py`): offline HITL `offered_usd` vs `needed_usd` coverage bands (never auto-approves). Gap vs Progyny/Carrot/Maven fertility medication coverage planners. Distinct from `FertilityBenefitGapAdvisor` / `FertilityTravelStipendGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/FERTILITY_MEDICATION_COVERAGE_GAP_ADVISOR_GUIDE.md`.
- `ParentalBondingLeaveGapAdvisor` (`services/parental_bonding_leave_gap.py`): offline HITL `offered_days` vs `needed_days` coverage bands (never auto-approves). Gap vs Rippling/Workday/BambooHR parental bonding-leave planners. Distinct from `ParentalLeaveGapAdvisor` / `CaregiverBackupCareGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/PARENTAL_BONDING_LEAVE_GAP_ADVISOR_GUIDE.md`.
- `SabbaticalAccrualGapAdvisor` (`services/sabbatical_accrual_gap.py`): offline HITL `offered_months` vs `needed_months` coverage bands (never auto-approves). Gap vs Lattice/Workday/BambooHR sabbatical accrual planners. Distinct from `SabbaticalEligibilityAdvisor` / `PtoCarryoverCapGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/SABBATICAL_ACCRUAL_GAP_ADVISOR_GUIDE.md`.
- `OutplacementServiceGapAdvisor` (`services/outplacement_service_gap.py`): offline HITL `offered_days` vs `needed_days` coverage bands (never auto-approves). Gap vs Right Management/RiseSmart/CareerBuilder outplacement planners. Distinct from `SeverancePackageGapAdvisor` / `SeveranceCobraTopupGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/OUTPLACEMENT_SERVICE_GAP_ADVISOR_GUIDE.md`.
- `MilitaryLeaveDifferentialGapAdvisor` (`services/military_leave_differential_gap.py`): offline HITL `offered_days` vs `needed_days` coverage bands (never auto-approves). Gap vs Rippling/Workday/BambooHR military-leave differential planners. Distinct from `JuryDutyPayGapAdvisor` / `OrganDonorLeaveGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/MILITARY_LEAVE_DIFFERENTIAL_GAP_ADVISOR_GUIDE.md`.
- `SurrogacyBenefitGapAdvisor` (`services/surrogacy_benefit_gap.py`): offline HITL `offered_days` vs `needed_days` coverage bands (never auto-approves). Gap vs Carrot/Progyny/Kindbody surrogacy benefit planners. Distinct from `EggFreezingBenefitGapAdvisor` / `FertilityTravelStipendGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/SURROGACY_BENEFIT_GAP_ADVISOR_GUIDE.md`.
- `EggFreezingBenefitGapAdvisor` (`services/egg_freezing_benefit_gap.py`): offline HITL `offered_days` vs `needed_days` coverage bands (never auto-approves). Gap vs Progyny/Carrot/Maven egg-freezing benefit planners. Distinct from `FertilityTravelStipendGapAdvisor` / `GenderAffirmingCareGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/EGG_FREEZING_BENEFIT_GAP_ADVISOR_GUIDE.md`.
- `ElectionDayPtoGapAdvisor` (`services/election_day_pto_gap.py`): offline HITL `offered_days` vs `needed_days` coverage bands (never auto-approves). Gap vs BambooHR/Workday/Rippling election-day / civic-leave PTO planners. Distinct from `JuryDutyPayGapAdvisor` / `OrganDonorLeaveGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/ELECTION_DAY_PTO_GAP_ADVISOR_GUIDE.md`.
- `CaregiverBackupCareGapAdvisor` (`services/caregiver_backup_care_gap.py`): offline HITL `offered_days` vs `needed_days` coverage bands (never auto-approves). Gap vs BrightHorizons/Care.com/Workplace Options caregiver backup-care planners. Distinct from `AdoptionAssistanceGapAdvisor` / `DisasterReliefLeaveGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/CAREGIVER_BACKUP_CARE_GAP_ADVISOR_GUIDE.md`.
- `GenderAffirmingCareGapAdvisor` (`services/gender_affirming_care_gap.py`): offline HITL `offered_days` vs `needed_days` coverage bands (never auto-approves). Gap vs Folx/Plume/Progyny gender-affirming care benefit planners. Distinct from `FertilityTravelStipendGapAdvisor` / `MenopauseBenefitGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/GENDER_AFFIRMING_CARE_GAP_ADVISOR_GUIDE.md`.
- `JsonLdAdapter` left the location unset for remote-only postings that expressed
- `GreenhouseAdapter` fallback anchor matching accepted any href containing the
- `LeverAdapter` fallback anchor matching (used when the primary `div.posting`
- `JsonLdAdapter` (`source_type: jsonld`): a vendor-neutral source adapter that
- `AshbyAdapter` (`source_type: ashby`): a dedicated adapter for public Ashby
- `WorkableAdapter` (`source_type: workable`): a dedicated adapter for public
- `RecruiteeAdapter` (`source_type: recruitee`): a dedicated adapter for public
- `SmartRecruitersAdapter` (`source_type: smartrecruiters`): a dedicated adapter
- `TeamtailorAdapter` (`source_type: teamtailor`): a dedicated adapter for public
- `PersonioAdapter` (`source_type: personio`): a dedicated adapter for public
- `BambooHrAdapter` (`source_type: bamboohr`): the package's first structured-JSON
- `JsonLdAdapter`: distinct `JobPosting` blocks that omit their own `url` no
- `JsonLdAdapter`: `JobPosting` blocks whose `@type` is a fully-qualified IRI
- `JsonLdAdapter`: a `hiringOrganization` expressed as a (possibly
- `JsonLdAdapter`: a `Place.address` expressed as a (possibly single-element)
- `JsonLdAdapter`: `jobLocationType` values expressed as IRIs
- `SmartRecruitersAdapter`: posting hrefs whose optional title slug uses
- `JobviteAdapter`: empty-text posting anchors that expose the role name on the
- `JobviteAdapter` (`source_type: jobvite`): a dedicated adapter for public
- `IcimsAdapter` (`source_type: icims`): a dedicated adapter for public iCIMS
- `WorkdayAdapter` (`source_type: workday`): a structured-JSON adapter for public
- `OracleTaleoAdapter` (`source_type: oracle_taleo`): a dedicated adapter for
- `SuccessFactorsAdapter` (`source_type: successfactors`): a dedicated adapter
- `BreezyHrAdapter` (`source_type: breezyhr`): a dedicated adapter for public
- `ZohoRecruitAdapter` (`source_type: zoho_recruit`): a dedicated adapter for
- `FountainAdapter` (`source_type: fountain`): public Fountain careers boards
- `PinpointAdapter` (`source_type: pinpoint`): public Pinpoint HR careers boards
- `RipplingAdapter` (`source_type: rippling`): public Rippling careers boards
- `PhenomPeopleAdapter` (`source_type: phenom`): a dedicated adapter for public
- `ComeetAdapter` (`source_type: comeet`): public Comeet careers boards
- `GemAdapter` (`source_type: gem`): public Gem careers boards
- `AvatureAdapter` (`source_type: avature`): public Avature careers portals.
- `EightfoldAdapter` (`source_type: eightfold`): public Eightfold AI careers
- `JobScoreAdapter` (`source_type: jobscore`): public JobScore careers boards
- `HomerunAdapter` (`source_type: homerun`): public Homerun careers boards
- `DayforceAdapter` (`source_type: dayforce`): public Dayforce (Ceridian) careers
- `HireologyAdapter` (`source_type: hireology`): public Hireology careers boards
- `RecruiterflowAdapter` (`source_type: recruiterflow`): public Recruiterflow
- `AppliedAdapter` (`source_type: applied`): public Applied careers boards
- `ClearCompanyAdapter` (`source_type: clearcompany`): public ClearCompany careers
- `SoftgardenAdapter` (`source_type: softgarden`): public Softgarden careers boards
- `JoinAdapter` (`source_type: join`): public Join careers boards (`join.com`).
- `ManatalAdapter` (`source_type: manatal`): public Manatal careers boards
- `FactorialAdapter` (`source_type: factorial`): public Factorial HR careers boards
- `BullhornAdapter` (`source_type: bullhorn`): public Bullhorn careers boards
- `PaylocityAdapter` (`source_type: paylocity`): public Paylocity careers boards
- `HibobAdapter` (`source_type: hibob`): public HiBob (Bob) careers boards
- `LoxoAdapter` (`source_type: loxo`): public Loxo careers boards
- `PolymerAdapter` (`source_type: polymer`): public Polymer careers boards
- `DoverAdapter` (`source_type: dover`): public Dover careers boards
- `JobAdderAdapter` (`source_type: jobadder`): public JobAdder careers boards
- `JobylonAdapter` (`source_type: jobylon`): public Jobylon careers boards
- `CeipalAdapter` (`source_type: ceipal`): public Ceipal careers boards
- `PageUpAdapter` (`source_type: pageup`): public PageUp careers boards
- `TalentLyftAdapter` (`source_type: talentlyft`): public TalentLyft careers boards
- `ApplicantStackAdapter` (`source_type: applicantstack`): public ApplicantStack
- `TrackerRmsAdapter` (`source_type: trackerrms`): public TrackerRMS careers
- `CareerPlugAdapter` (`source_type: careerplug`): public CareerPlug careers
- `RecruitCrmAdapter` (`source_type: recruitcrm`): public RecruitCRM careers
- `VincereAdapter` (`source_type: vincere`): public Vincere careers
- `TribepadAdapter` (`source_type: tribepad`): public Tribepad careers
- `CrelateAdapter` (`source_type: crelate`): public Crelate careers
- `JobDivaAdapter` (`source_type: jobdiva`): public JobDiva careers
- `PCRecruiterAdapter` (`source_type: pcrecruiter`): public PCRecruiter careers
- `CornerstoneAdapter` (`source_type: cornerstone`): public Cornerstone OnDemand careers
- `BeameryAdapter` (`source_type: beamery`): public Beamery careers
- `EployAdapter` (`source_type: eploy`): public Eploy careers
- `BrassringAdapter` (`source_type: brassring`): public IBM Kenexa BrassRing
- `ApplicantProAdapter` (`source_type: applicantpro`): public ApplicantPro
- `CatsoneAdapter` (`source_type: catsone`): public CATS careers boards
- `ParadoxAdapter` (`source_type: paradox`): public Paradox Olivia careers
- `AdpAdapter` (`source_type: adp`): public ADP Recruiting boards
- `SilkRoadAdapter` (`source_type: silkroad`): public SilkRoad Recruiting boards
- `RadancyAdapter` (`source_type: radancy`): public Radancy careers boards
- `JibeAdapter` (`source_type: jibe`): public Jibe careers boards
- `HireVueAdapter` (`source_type: hirevue`): public HireVue careers boards.
- `PaycomAdapter` (`source_type: paycom`): public Paycom careers boards.
- `YelloAdapter` (`source_type: yello`): public Yello careers boards. Postings
- `OrganDonorLeaveGapAdvisor` (`services/organ_donor_leave_gap.py`): offline HITL `offered_days` vs `needed_days` coverage bands (never auto-approves). Gap vs Rippling/BambooHR/Workday organ-donor leave planners. Distinct from `JuryDutyPayGapAdvisor` / `DisasterReliefLeaveGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/ORGAN_DONOR_LEAVE_GAP_ADVISOR_GUIDE.md`.
- `JsonLdAdapter` left the location unset for remote-only postings that expressed
- `GreenhouseAdapter` fallback anchor matching accepted any href containing the
- `LeverAdapter` fallback anchor matching (used when the primary `div.posting`
- `JsonLdAdapter` (`source_type: jsonld`): a vendor-neutral source adapter that
- `AshbyAdapter` (`source_type: ashby`): a dedicated adapter for public Ashby
- `WorkableAdapter` (`source_type: workable`): a dedicated adapter for public
- `RecruiteeAdapter` (`source_type: recruitee`): a dedicated adapter for public
- `SmartRecruitersAdapter` (`source_type: smartrecruiters`): a dedicated adapter
- `TeamtailorAdapter` (`source_type: teamtailor`): a dedicated adapter for public
- `PersonioAdapter` (`source_type: personio`): a dedicated adapter for public
- `BambooHrAdapter` (`source_type: bamboohr`): the package's first structured-JSON
- `JsonLdAdapter`: distinct `JobPosting` blocks that omit their own `url` no
- `JsonLdAdapter`: `JobPosting` blocks whose `@type` is a fully-qualified IRI
- `JsonLdAdapter`: a `hiringOrganization` expressed as a (possibly
- `JsonLdAdapter`: a `Place.address` expressed as a (possibly single-element)
- `JsonLdAdapter`: `jobLocationType` values expressed as IRIs
- `SmartRecruitersAdapter`: posting hrefs whose optional title slug uses
- `JobviteAdapter`: empty-text posting anchors that expose the role name on the
- `JobviteAdapter` (`source_type: jobvite`): a dedicated adapter for public
- `IcimsAdapter` (`source_type: icims`): a dedicated adapter for public iCIMS
- `WorkdayAdapter` (`source_type: workday`): a structured-JSON adapter for public
- `OracleTaleoAdapter` (`source_type: oracle_taleo`): a dedicated adapter for
- `SuccessFactorsAdapter` (`source_type: successfactors`): a dedicated adapter
- `BreezyHrAdapter` (`source_type: breezyhr`): a dedicated adapter for public
- `ZohoRecruitAdapter` (`source_type: zoho_recruit`): a dedicated adapter for
- `FountainAdapter` (`source_type: fountain`): public Fountain careers boards
- `PinpointAdapter` (`source_type: pinpoint`): public Pinpoint HR careers boards
- `RipplingAdapter` (`source_type: rippling`): public Rippling careers boards
- `PhenomPeopleAdapter` (`source_type: phenom`): a dedicated adapter for public
- `ComeetAdapter` (`source_type: comeet`): public Comeet careers boards
- `GemAdapter` (`source_type: gem`): public Gem careers boards
- `AvatureAdapter` (`source_type: avature`): public Avature careers portals.
- `EightfoldAdapter` (`source_type: eightfold`): public Eightfold AI careers
- `JobScoreAdapter` (`source_type: jobscore`): public JobScore careers boards
- `HomerunAdapter` (`source_type: homerun`): public Homerun careers boards
- `DayforceAdapter` (`source_type: dayforce`): public Dayforce (Ceridian) careers
- `HireologyAdapter` (`source_type: hireology`): public Hireology careers boards
- `RecruiterflowAdapter` (`source_type: recruiterflow`): public Recruiterflow
- `AppliedAdapter` (`source_type: applied`): public Applied careers boards
- `ClearCompanyAdapter` (`source_type: clearcompany`): public ClearCompany careers
- `SoftgardenAdapter` (`source_type: softgarden`): public Softgarden careers boards
- `JoinAdapter` (`source_type: join`): public Join careers boards (`join.com`).
- `ManatalAdapter` (`source_type: manatal`): public Manatal careers boards
- `FactorialAdapter` (`source_type: factorial`): public Factorial HR careers boards
- `BullhornAdapter` (`source_type: bullhorn`): public Bullhorn careers boards
- `PaylocityAdapter` (`source_type: paylocity`): public Paylocity careers boards
- `HibobAdapter` (`source_type: hibob`): public HiBob (Bob) careers boards
- `LoxoAdapter` (`source_type: loxo`): public Loxo careers boards
- `PolymerAdapter` (`source_type: polymer`): public Polymer careers boards
- `DoverAdapter` (`source_type: dover`): public Dover careers boards
- `JobAdderAdapter` (`source_type: jobadder`): public JobAdder careers boards
- `JobylonAdapter` (`source_type: jobylon`): public Jobylon careers boards
- `CeipalAdapter` (`source_type: ceipal`): public Ceipal careers boards
- `PageUpAdapter` (`source_type: pageup`): public PageUp careers boards
- `TalentLyftAdapter` (`source_type: talentlyft`): public TalentLyft careers boards
- `ApplicantStackAdapter` (`source_type: applicantstack`): public ApplicantStack
- `TrackerRmsAdapter` (`source_type: trackerrms`): public TrackerRMS careers
- `CareerPlugAdapter` (`source_type: careerplug`): public CareerPlug careers
- `RecruitCrmAdapter` (`source_type: recruitcrm`): public RecruitCRM careers
- `VincereAdapter` (`source_type: vincere`): public Vincere careers
- `TribepadAdapter` (`source_type: tribepad`): public Tribepad careers
- `CrelateAdapter` (`source_type: crelate`): public Crelate careers
- `JobDivaAdapter` (`source_type: jobdiva`): public JobDiva careers
- `PCRecruiterAdapter` (`source_type: pcrecruiter`): public PCRecruiter careers
- `CornerstoneAdapter` (`source_type: cornerstone`): public Cornerstone OnDemand careers
- `BeameryAdapter` (`source_type: beamery`): public Beamery careers
- `EployAdapter` (`source_type: eploy`): public Eploy careers
- `BrassringAdapter` (`source_type: brassring`): public IBM Kenexa BrassRing
- `ApplicantProAdapter` (`source_type: applicantpro`): public ApplicantPro
- `CatsoneAdapter` (`source_type: catsone`): public CATS careers boards
- `ParadoxAdapter` (`source_type: paradox`): public Paradox Olivia careers
- `AdpAdapter` (`source_type: adp`): public ADP Recruiting boards
- `SilkRoadAdapter` (`source_type: silkroad`): public SilkRoad Recruiting boards
- `RadancyAdapter` (`source_type: radancy`): public Radancy careers boards
- `JibeAdapter` (`source_type: jibe`): public Jibe careers boards
- `HireVueAdapter` (`source_type: hirevue`): public HireVue careers boards.
- `PaycomAdapter` (`source_type: paycom`): public Paycom careers boards.
- `YelloAdapter` (`source_type: yello`): public Yello careers boards. Postings
- `College529MatchGapAdvisor` (`services/college_529_match_gap.py`): offline HITL `offered_days` vs `needed_days` coverage bands (never auto-approves). Gap vs Fidelity/Vanguard/Schwab employer 529 match planners. Distinct from `StudentLoanRepaymentGapAdvisor` / `TuitionReimbursementGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/COLLEGE_529_MATCH_GAP_ADVISOR_GUIDE.md`.
- `DisasterReliefLeaveGapAdvisor` (`services/disaster_relief_leave_gap.py`): offline HITL `offered_days` vs `needed_days` coverage bands (never auto-approves). Gap vs Benevity/YourCause/Rippling disaster-relief leave planners. Distinct from `EldercareLeaveDaysGapAdvisor` / `BackupCareDaysGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/DISASTER_RELIEF_LEAVE_GAP_ADVISOR_GUIDE.md`.
- `JuryDutyPayGapAdvisor` (`services/jury_duty_pay_gap.py`): offline HITL `offered_days` vs `needed_days` coverage bands (never auto-approves). Gap vs Rippling/Gusto/BambooHR jury-duty pay planners. Distinct from `BereavementLeaveGapAdvisor` / `FloatingHolidayGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/JURY_DUTY_PAY_GAP_ADVISOR_GUIDE.md`.
- `MenopauseBenefitGapAdvisor` (`services/menopause_benefit_gap.py`): offline HITL `offered_usd` vs `needed_usd` coverage bands (never auto-enrolls). Gap vs Maven/Carrot/Progyny menopause-benefit planners. Distinct from `FertilityBenefitGapAdvisor` / `FertilityTravelStipendGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/MENOPAUSE_BENEFIT_GAP_ADVISOR_GUIDE.md`.
- `FertilityTravelStipendGapAdvisor` (`services/fertility_travel_stipend_gap.py`): offline HITL `offered_usd` vs `needed_usd` coverage bands (never auto-enrolls). Gap vs Progyny/Carrot/Maven fertility-travel stipend planners. Distinct from `FertilityBenefitGapAdvisor` / `RelocationPackageGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/FERTILITY_TRAVEL_STIPEND_GAP_ADVISOR_GUIDE.md`.
- `LifestyleSpendingAllowanceGapAdvisor` (`services/lifestyle_spending_allowance_gap.py`): offline HITL `offered_usd` vs `needed_usd` coverage bands (never auto-enrolls). Gap vs Rippling/Culture Amp/Total Rewards LSA planners. Distinct from `WellnessStipendGapAdvisor` / `MealStipendGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/LIFESTYLE_SPENDING_ALLOWANCE_GAP_ADVISOR_GUIDE.md`.
- `CharitableMatchGapAdvisor` (`services/charitable_match_gap.py`): offline HITL `match_usd` vs `donation_usd` coverage bands (never auto-enrolls). Gap vs Benevity/YourCause/CyberGrants charitable-match planners. Distinct from `EmployeeVolunteerHoursGapAdvisor` / `WellnessStipendGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/CHARITABLE_MATCH_GAP_ADVISOR_GUIDE.md`.
- `PetBereavementLeaveGapAdvisor` (`services/pet_bereavement_leave_gap.py`): offline HITL `offered_days` vs `needed_days` coverage bands (never auto-approves). Gap vs Lattice/Rippling/BambooHR pet-bereavement leave planners. Distinct from `BereavementLeaveGapAdvisor` / `EldercareLeaveDaysGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/PET_BEREAVEMENT_LEAVE_GAP_ADVISOR_GUIDE.md`.
- `GymMembershipGapAdvisor` (`services/gym_membership_gap.py`): offline HITL `offered_usd` vs `needed_usd` coverage bands (never auto-enrolls). Gap vs Rippling/WellnessLiving/Levels.fyi gym-membership planners. Distinct from `MealStipendGapAdvisor` / `HomeOfficeStipendGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/GYM_MEMBERSHIP_GAP_ADVISOR_GUIDE.md`.
- `LearningStipendGapAdvisor` (`services/learning_stipend_gap.py`): offline HITL `offered_usd` vs `needed_usd` coverage bands (never auto-enrolls). Gap vs Rippling/Guild/Levels.fyi learning-stipend planners. Distinct from `MealStipendGapAdvisor` / `ConferenceBudgetGapAdvisor`. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/LEARNING_STIPEND_GAP_ADVISOR_GUIDE.md`.
- `FloatingHolidayGapAdvisor` (`services/floating_holiday_gap.py`): offline HITL offered_days vs needed_days coverage bands (never auto-enrolls). Gap vs Rippling/Gusto/BambooHR floating-holiday planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/FLOATING_HOLIDAY_GAP_ADVISOR_GUIDE.md`.
- `SummerFridayGapAdvisor` (`services/summer_friday_gap.py`): offline HITL offered_fridays vs peer_median_fridays coverage bands (never auto-enrolls). Gap vs Levels.fyi/Blind/Rippling summer-Friday planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/SUMMER_FRIDAY_GAP_ADVISOR_GUIDE.md`.
- `ConferenceBudgetGapAdvisor` (`services/conference_budget_gap.py`): offline HITL offered_budget_usd vs needed_budget_usd coverage bands (never auto-enrolls). Gap vs Rippling/Culture Amp/Lattice conference-budget planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/CONFERENCE_BUDGET_GAP_ADVISOR_GUIDE.md`.
- `UnlimitedPtoUtilizationGapAdvisor` (`services/unlimited_pto_utilization_gap.py`): offline HITL days_taken vs peer_median_days coverage bands (never auto-enrolls). Gap vs Levels.fyi/Blind/Rippling unlimited-PTO utilization planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/UNLIMITED_PTO_UTILIZATION_GAP_ADVISOR_GUIDE.md`.
- `ChildcareSubsidyGapAdvisor` (`services/childcare_subsidy_gap.py`): offline HITL offered_subsidy_usd vs needed_subsidy_usd coverage bands (never auto-enrolls). Gap vs Rippling/Gusto/Care.com childcare-subsidy planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/CHILDCARE_SUBSIDY_GAP_ADVISOR_GUIDE.md`.
- `Four01kMatchTrueUpGapAdvisor` (`services/four01k_match_true_up.py`): offline HITL true_up_credited_usd vs true_up_owed_usd coverage bands (never auto-enrolls). Gap vs Fidelity/Vanguard/Rippling 401(k) match true-up planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/FOUR01K_MATCH_TRUE_UP_GAP_ADVISOR_GUIDE.md`.
- `ParkingStipendGapAdvisor` (`services/parking_stipend_gap.py`): offline HITL offered_parking_usd vs needed_parking_usd coverage bands (never auto-enrolls). Gap vs Rippling/Gusto/Levels.fyi parking-stipend planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/PARKING_STIPEND_GAP_ADVISOR_GUIDE.md`.
- `EquityForfeitureOnPipGapAdvisor` (`services/equity_forfeiture_on_pip_gap.py`): offline HITL protected_equity_usd vs unvested_equity_usd coverage bands (never auto-enrolls). Gap vs Carta/Pulley/Levels.fyi equity forfeiture-on-PIP planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/EQUITY_FORFEITURE_ON_PIP_GAP_ADVISOR_GUIDE.md`.
- `IpoLockupReleaseGapAdvisor` (`services/ipo_lockup_release_gap.py`): offline HITL days_to_lockup_end vs needed_liquidity_days coverage bands (never auto-enrolls). Gap vs Carta/Pulley/Levels.fyi IPO lockup-release planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/IPO_LOCKUP_RELEASE_GAP_ADVISOR_GUIDE.md`.
- `YearEndBonusProrataGapAdvisor` (`services/year_end_bonus_prorata_gap.py`): offline HITL prorata_pct vs target_pct coverage bands (never auto-enrolls). Gap vs Levels.fyi/Blind/Rippling year-end bonus pro-rata planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/YEAR_END_BONUS_PRORATA_GAP_ADVISOR_GUIDE.md`.
- `PtoCarryoverCapGapAdvisor` (`services/pto_carryover_cap_gap.py`): offline HITL carryover_hours vs needed_hours coverage bands (never auto-enrolls). Gap vs Rippling/Gusto/Levels.fyi PTO carryover-cap planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/PTO_CARRYOVER_CAP_GAP_ADVISOR_GUIDE.md`.
- `SignOnClawbackGapAdvisor` (`services/sign_on_clawback_gap.py`): offline HITL clawback_months vs needed_months coverage bands (never auto-enrolls). Gap vs Levels.fyi/Blind/Rippling sign-on clawback planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/SIGN_ON_CLAWBACK_GAP_ADVISOR_GUIDE.md`.
- `RsuSupplementalWithholdingGapAdvisor` (`services/rsu_supplemental_withholding_gap.py`): offline HITL withheld_rate vs marginal_rate coverage bands (never auto-enrolls). Gap vs Carta/Schwab/Fidelity RSU supplemental-withholding gap planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/RSU_SUPPLEMENTAL_WITHHOLDING_GAP_ADVISOR_GUIDE.md`.
- `IsoEarlyExerciseAmtLadderAdvisor` (`services/iso_early_exercise_amt_ladder.py`): offline HITL ladder_years vs needed_years coverage bands (never auto-enrolls). Gap vs Carta/Pulley/Levels.fyi ISO early-exercise AMT ladder planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/ISO_EARLY_EXERCISE_AMT_LADDER_ADVISOR_GUIDE.md`.
- `NoticePeriodBuyoutGapAdvisor` (`services/notice_period_buyout_gap.py`): offline HITL buyout_weeks vs needed_weeks coverage bands (never auto-enrolls). Gap vs Clerky/Blind/Levels.fyi notice-period buyout planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/NOTICE_PERIOD_BUYOUT_GAP_ADVISOR_GUIDE.md`.
- `SeveranceCobraTopupGapAdvisor` (`services/severance_cobra_topup_gap.py`): offline HITL topup_months vs needed_months coverage bands (never auto-enrolls). Gap vs NerdWallet/Levels.fyi/Blind severance COBRA top-up planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/SEVERANCE_COBRA_TOPUP_GAP_ADVISOR_GUIDE.md`.
- `PtoAccrualCliffAdvisor` (`services/pto_accrual_cliff.py`): offline HITL accrued_hours vs cliff_hours coverage bands (never auto-enrolls). Gap vs Rippling/Gusto/Levels.fyi PTO accrual-cliff planners (distinct from PTO cash-out value). Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/PTO_ACCRUAL_CLIFF_ADVISOR_GUIDE.md`.
- `EsppLookbackGapAdvisor` (`services/espp_lookback_gap.py`): offline HITL lookback_discount_pct vs target_discount_pct coverage bands (never auto-enrolls). Gap vs Fidelity/Schwab/Carta ESPP lookback-discount planners (distinct from flat ESPP discount value). Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/ESPP_LOOKBACK_GAP_ADVISOR_GUIDE.md`.
- `CommuteTimeValueAdvisor` (`services/commute_time_value.py`): offline HITL weekly commute hours × hourly opportunity-cost bands (never auto-accepts). Gap vs Remotive/Levels.fyi/Blind commute time-value planners (distinct from dollar commute-cost tradeoff). Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/COMMUTE_TIME_VALUE_ADVISOR_GUIDE.md`.
- `RsuRefreshCliffAdvisor` (`services/rsu_refresh_cliff.py`): offline HITL months_to_refresh_cliff vs target_buffer_months coverage bands (never auto-resigns near a refresh cliff). Gap vs Carta/Pulley/Levels.fyi RSU refresh-cliff planners (distinct from cadence). Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/RSU_REFRESH_CLIFF_ADVISOR_GUIDE.md`.
- `EquityBlackoutWindowAdvisor` (`services/equity_blackout_window.py`): offline HITL blackout_days_remaining vs planned_liquidity_days coverage bands (never auto-trades through blackouts). Gap vs Carta/Pulley/SEC Rule 10b5-1 equity blackout-window planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/EQUITY_BLACKOUT_WINDOW_ADVISOR_GUIDE.md`.
- `RetentionBonusCliffAdvisor` (`services/retention_bonus_cliff.py`): offline HITL months_to_cliff vs target_buffer_months coverage bands (never auto-resigns near a cliff). Gap vs Levels.fyi/Blind/Rippling retention-bonus cliff planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/RETENTION_BONUS_CLIFF_ADVISOR_GUIDE.md`.
- `GardenLeaveGapAdvisor` (`services/garden_leave_gap.py`): offline HITL garden_leave_days vs needed_transition_days coverage bands (never auto-accepts garden leave). Gap vs Clerky/Blind/Levels.fyi garden-leave planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/GARDEN_LEAVE_GAP_ADVISOR_GUIDE.md`.
- `HousingAllowanceGapAdvisor` (`services/housing_allowance_gap.py`): offline HITL housing allowance vs rent/mortgage coverage bands (never auto-claims). Gap vs NerdWallet/Levels.fyi/Blind housing allowance planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/HOUSING_ALLOWANCE_GAP_ADVISOR_GUIDE.md`.
- `MealStipendGapAdvisor` (`services/meal_stipend_gap.py`): offline HITL meal stipend vs food-cost coverage bands (never auto-claims). Gap vs Levels.fyi/Blind/Rippling meal stipend planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/MEAL_STIPEND_GAP_ADVISOR_GUIDE.md`.
- `EldercareLeaveDaysGapAdvisor` (`services/eldercare_leave_days_gap.py`): offline HITL offered vs needed eldercare-days coverage bands (never auto-approves). Gap vs Lattice/Rippling/Justworks eldercare leave planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/ELDERCARE_LEAVE_DAYS_GAP_ADVISOR_GUIDE.md`.
- `ColAdjustedOfferAdvisor` (`services/col_adjusted_offer.py`): offline HITL offer vs COL-adjusted target coverage bands (never auto-accepts). Gap vs Levels.fyi/NerdWallet/Blind COL-adjusted offer planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/COL_ADJUSTED_OFFER_ADVISOR_GUIDE.md`.
- `Four01kMatchVestingCliffAdvisor` (`services/four01k_match_vesting_cliff.py`): offline HITL vested-match vs target coverage bands (never auto-enrolls). Gap vs Fidelity/Vanguard/Schwab/Levels.fyi 401k match vesting-cliff planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/FOUR01K_MATCH_VESTING_CLIFF_ADVISOR_GUIDE.md`.
- `NonCompeteGeoScopeAdvisor` (`services/noncompete_geo_scope.py`): offline HITL restricted vs acceptable radius coverage bands (never auto-signs). Gap vs Clerky/Blind/Levels.fyi non-compete geographic-scope planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/NON_COMPETE_GEO_SCOPE_ADVISOR_GUIDE.md`.
- `SideProjectIpAssignmentAdvisor` (`services/side_project_ip_assignment.py`): offline HITL retained vs target side-project IP coverage bands (never auto-assigns). Gap vs Clerky/Carta/Blind side-project IP assignment planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/SIDE_PROJECT_IP_ASSIGNMENT_ADVISOR_GUIDE.md`.
- `PaidFamilyLeaveStateGapAdvisor` (`services/paid_family_leave_state_gap.py`): offline HITL employer vs state-mandated PFL week coverage bands (never auto-approves). Gap vs Rippling/Gusto/Levels.fyi paid-family-leave state-mandate planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/PAID_FAMILY_LEAVE_STATE_GAP_ADVISOR_GUIDE.md`.
- `GreenCardSponsorshipTimelineAdvisor` (`services/green_card_sponsorship_timeline.py`): offline HITL sponsored-months vs green-card wait-months coverage bands (never auto-files). Gap vs Boundless/MyVisaJobs/Trackitt green-card sponsorship timeline planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/GREEN_CARD_SPONSORSHIP_TIMELINE_ADVISOR_GUIDE.md`.
- `TaxEqualizationGrossUpAdvisor` (`services/tax_equalization_gross_up.py`): offline HITL gross-up vs tax-delta coverage bands (never auto-grosses-up). Gap vs Mercer/PwC/Levels.fyi tax-equalization planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/TAX_EQUALIZATION_GROSS_UP_ADVISOR_GUIDE.md`.
- `ChangeOfControlAccelerationAdvisor` (`services/change_of_control_acceleration.py`): offline HITL accelerated vs target acceleration coverage bands (never auto-accelerates). Gap vs Carta/Levels.fyi/Blind change-of-control / double-trigger planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/CHANGE_OF_CONTROL_ACCELERATION_ADVISOR_GUIDE.md`.
- `StockOptionExerciseWindowAdvisor` (`services/stock_option_exercise_window.py`): offline HITL days-remaining vs min exercise-window coverage bands (never auto-exercises). Gap vs Carta/Pulley/Levels.fyi post-termination option exercise-window planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/STOCK_OPTION_EXERCISE_WINDOW_ADVISOR_GUIDE.md`.
- `InterviewTravelStipendGapAdvisor` (`services/interview_travel_stipend_gap.py`): offline HITL interview stipend vs travel-cost coverage bands (never auto-books). Gap vs Levels.fyi/Blind/Rippling interview travel stipend planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/INTERVIEW_TRAVEL_STIPEND_GAP_ADVISOR_GUIDE.md`.
- `OfferExpirationUrgencyAdvisor` (`services/offer_expiration_urgency.py`): offline HITL days-until-expire vs decision-buffer coverage bands (never auto-declines). Gap vs Levels.fyi/Blind/Candor offer-expiration planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/OFFER_EXPIRATION_URGENCY_ADVISOR_GUIDE.md`.
- `H1bLotteryOddsAdvisor` (`services/h1b_lottery_odds.py`): offline HITL selected vs target H-1B registration coverage bands (never auto-registers). Gap vs MyVisaJobs/H1BGrader/Boundless lottery odds planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/H1B_LOTTERY_ODDS_ADVISOR_GUIDE.md`.
- `RemoteWorkStipendTaxGapAdvisor` (`services/remote_work_stipend_tax_gap.py`): offline HITL remote stipend vs estimated tax-withholding coverage bands (never auto-withholds). Gap vs Rippling/Gusto/Levels.fyi remote-stipend tax planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/REMOTE_WORK_STIPEND_TAX_GAP_ADVISOR_GUIDE.md`.
- `EmergencyFundRunwayAdvisor` (`services/emergency_fund_runway.py`): offline HITL liquid savings vs monthly burn runway-month bands (never auto-transfers). Gap vs YNAB/Mint/Levels.fyi emergency-fund planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/EMERGENCY_FUND_RUNWAY_ADVISOR_GUIDE.md`.
- `VisaTimelineGapAdvisor` (`services/visa_timeline_gap.py`): offline HITL days-to-start vs estimated visa-processing coverage bands (never auto-applies). Gap vs MyVisaJobs/Levels.fyi/Boundless visa timeline planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/VISA_TIMELINE_GAP_ADVISOR_GUIDE.md`.
- `LifeInsuranceCoverageGapAdvisor` (`services/life_insurance_coverage_gap.py`): offline HITL income-replacement need vs employer life-insurance coverage bands (never auto-enrolls). Gap vs MetLife/Guardian/Prudential/Levels.fyi planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/LIFE_INSURANCE_COVERAGE_GAP_ADVISOR_GUIDE.md`.
- `MentalHealthEapSessionGapAdvisor` (`services/mental_health_eap_session_gap.py`): offline HITL needed vs employer EAP/therapy session-cap coverage bands (never auto-books). Gap vs Lyra/Spring Health/Modern Health/Levels.fyi planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/MENTAL_HEALTH_EAP_SESSION_GAP_ADVISOR_GUIDE.md`.
- `EmployeeVolunteerHoursGapAdvisor` (`services/employee_volunteer_hours_gap.py`): offline HITL needed vs employer volunteer-hours / volunteer-PTO coverage bands (never auto-logs hours). Gap vs Benevity/VolunteerMatch/Levels.fyi/Blind planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/EMPLOYEE_VOLUNTEER_HOURS_GAP_ADVISOR_GUIDE.md`.
- `TransitCommuteBenefitGapAdvisor` (`services/transit_commute_benefit_gap.py`): offline HITL monthly transit need vs employer transit-benefit coverage bands (never auto-enrolls). Gap vs WageWorks/CommuterBenefits/TransitChek/Levels.fyi planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/TRANSIT_COMMUTE_BENEFIT_GAP_ADVISOR_GUIDE.md`.
- `AdoptionAssistanceGapAdvisor` (`services/adoption_assistance_gap.py`): offline HITL adoption cost vs employer assistance coverage bands (never auto-claims). Gap vs Carrot/Progyny/Maven/Levels.fyi adoption planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/ADOPTION_ASSISTANCE_GAP_ADVISOR_GUIDE.md`.
- `LtdDisabilityGapAdvisor` (`services/ltd_disability_gap.py`): offline HITL income-replacement need vs employer LTD coverage bands (never auto-enrolls). Gap vs Unum/MetLife/Guardian/Levels.fyi LTD planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/LTD_DISABILITY_GAP_ADVISOR_GUIDE.md`.
- `IdentityTheftProtectionGapAdvisor` (`services/identity_theft_protection_gap.py`): offline HITL household identity-risk budget vs employer benefit coverage bands (never auto-enrolls). Gap vs Norton/LifeLock/Aura/Levels.fyi identity-theft planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/IDENTITY_THEFT_PROTECTION_GAP_ADVISOR_GUIDE.md`.
- `BackupCareDaysGapAdvisor` (`services/backup_care_days_gap.py`): offline HITL needed vs employer backup-care day coverage bands (never auto-books). Gap vs Bright Horizons/Care.com/Levels.fyi backup-care planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/BACKUP_CARE_DAYS_GAP_ADVISOR_GUIDE.md`.
- `LegalInsuranceGapAdvisor` (`services/legal_insurance_gap.py`): offline HITL annual legal-service need vs employer legal-plan value coverage bands (never auto-enrolls). Gap vs LegalShield/ARAG/Levels.fyi/Blind legal-plan planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/LEGAL_INSURANCE_GAP_ADVISOR_GUIDE.md`.
- `DependentCareFsaGapAdvisor` (`services/dependent_care_fsa_gap.py`): offline HITL annual daycare cost vs Dependent Care FSA contribution-limit coverage bands (never auto-enrolls). Gap vs WageWorks/Fidelity/Levels.fyi DCFSA planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/DEPENDENT_CARE_FSA_GAP_ADVISOR_GUIDE.md`.
- `WellnessStipendGapAdvisor` (`services/wellness_stipend_gap.py`): offline HITL annual wellness spend vs employer wellness-stipend coverage bands (never auto-claims). Gap vs Ladder/Wellhub/Levels.fyi/Blind wellness-stipend planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/WELLNESS_STIPEND_GAP_ADVISOR_GUIDE.md`.
- `PetInsuranceGapAdvisor` (`services/pet_insurance_gap.py`): offline HITL annual vet cost vs employer pet-insurance stipend coverage bands (never auto-claims). Gap vs Figo/Trupanion/Levels.fyi/Blind pet-insurance planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/PET_INSURANCE_GAP_ADVISOR_GUIDE.md`.
- `FertilityBenefitGapAdvisor` (`services/fertility_benefit_gap.py`): offline HITL fertility treatment cost vs employer benefit-cap coverage bands (never auto-claims). Gap vs Levels.fyi/Blind/Carrot/Progyny fertility planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/FERTILITY_BENEFIT_GAP_ADVISOR_GUIDE.md`.
- `StudentLoanRepaymentGapAdvisor` (`services/student_loan_repayment_gap.py`): offline HITL monthly payment vs employer SLPRP contribution coverage bands (never auto-enrolls). Gap vs Student Loan Hero/Rippling/Levels.fyi SLPRP planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/STUDENT_LOAN_REPAYMENT_GAP_ADVISOR_GUIDE.md`.
- `BereavementLeaveGapAdvisor` (`services/bereavement_leave_gap.py`): offline HITL offered vs needed bereavement-day coverage bands (never auto-approves). Gap vs Lattice/Workday/Levels.fyi bereavement planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/BEREAVEMENT_LEAVE_GAP_ADVISOR_GUIDE.md`.
- `TuitionReimbursementGapAdvisor` (`services/tuition_reimbursement_gap.py`): offline HITL tuition cost vs employer reimbursement-cap coverage bands (never auto-claims). Gap vs Levels.fyi/Blind/Candor tuition planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/TUITION_REIMBURSEMENT_GAP_ADVISOR_GUIDE.md`.
- `NqdcDeferralCliffAdvisor` (`services/nqdc_deferral_cliff.py`): offline HITL NQDC deferral cliff timing/tax-delta bands (never auto-elects). Gap vs Fidelity/Carta/Levels.fyi deferred-comp planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/NQDC_DEFERRAL_CLIFF_ADVISOR_GUIDE.md`.
- `CobraContinuationGapAdvisor` (`services/cobra_continuation_gap.py`): offline HITL COBRA premium runway vs bridge-month coverage bands (never auto-enrolls). Gap vs Fidelity/HealthEquity/Levels.fyi COBRA planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/COBRA_CONTINUATION_GAP_ADVISOR_GUIDE.md`.
- `SabbaticalEligibilityAdvisor` (`services/sabbatical_eligibility.py`): offline HITL sabbatical tenure/weeks eligibility bands (never auto-approves). Gap vs Levels.fyi/Blind/Candor sabbatical planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/SABBATICAL_ELIGIBILITY_ADVISOR_GUIDE.md`.
- `IsoAmtExposureAdvisor` (`services/iso_amt_exposure.py`): offline HITL ISO bargain-element AMT exposure bands (never auto-exercises). Gap vs Carta/Pulley/Levels.fyi AMT calculators. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/ISO_AMT_EXPOSURE_ADVISOR_GUIDE.md`.
- `HsaContributionGapAdvisor` (`services/hsa_contribution_gap.py`): offline HITL HSA YTD vs IRS-limit remaining-room bands (never auto-enrolls). Gap vs Fidelity/HealthEquity/Levels.fyi HSA planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/HSA_CONTRIBUTION_GAP_ADVISOR_GUIDE.md`.
- `OnCallStipendGapAdvisor` (`services/oncall_stipend_gap.py`): offline HITL on-call stipend vs load value bands (never auto-accepts). Gap vs Levels.fyi/Blind/Candor on-call calculators. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/ONCALL_STIPEND_GAP_ADVISOR_GUIDE.md`.
- `PerformanceBonusTargetGapAdvisor` (`services/performance_bonus_target_gap.py`): offline HITL offered vs market performance-bonus target % bands (never auto-accepts). Gap vs Levels.fyi/Candor/Blind bonus calculators. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/PERFORMANCE_BONUS_TARGET_GAP_ADVISOR_GUIDE.md`.
- `HomeOfficeStipendGapAdvisor` (`services/home_office_stipend_gap.py`): offline HITL home-office stipend vs setup-cost coverage bands (never auto-accepts). Gap vs Rippling/Levels.fyi/Candor stipend calculators. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/HOME_OFFICE_STIPEND_GAP_ADVISOR_GUIDE.md`.
- `CommuteCostTradeoffAdvisor` (`services/commute_cost_tradeoff.py`): offline HITL commute vs remote-stipend tradeoff bands (never auto-accepts). Gap vs Blind/Levels.fyi/RemoteOK commute math. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/COMMUTE_COST_TRADEOFF_ADVISOR_GUIDE.md`.
- `PtoCashOutValueAdvisor` (`services/pto_cash_out_value.py`): offline HITL unused-PTO cash-out value bands (never auto-cashes). Gap vs Rippling/Gusto/Candor PTO payout calculators. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/PTO_CASH_OUT_VALUE_ADVISOR_GUIDE.md`.
- `FourOhOneKMatchGapAdvisor` (`services/four01k_match_gap.py`): offline HITL 401(k) employer-match gap bands from offered vs market match % (never auto-enrolls). Gap vs Levels.fyi/Fidelity/Candor match calculators. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/FOUR01K_MATCH_GAP_ADVISOR_GUIDE.md`.
- `CounterOfferLeverageAdvisor` (`services/counter_offer_leverage.py`): offline HITL counter-offer leverage bands from competing offer delta (never auto-sends). Gap vs Huntr/Teal/Levels.fyi negotiation tools. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/COUNTER_OFFER_LEVERAGE_ADVISOR_GUIDE.md`.
- `EsppDiscountValueAdvisor` (`services/espp_discount_value.py`): offline HITL ESPP discount contribution value bands (never auto-enrolls). Gap vs Levels.fyi/Carta/Candor ESPP calculators. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/ESPP_DISCOUNT_VALUE_ADVISOR_GUIDE.md`.
- `ParentalLeaveGapAdvisor` (`services/parental_leave_gap.py`): offline HITL parental-leave weeks vs market coverage bands (never auto-accepts). Gap vs Levels.fyi/Blind/Candor leave planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/PARENTAL_LEAVE_GAP_ADVISOR_GUIDE.md`.
- `RsuRefreshCadenceAdvisor` (`services/rsu_refresh_cadence.py`): offline HITL RSU refresh cadence bands from years since last grant (never auto-accepts). Gap vs Levels.fyi/Carta/Candor refresh planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/RSU_REFRESH_CADENCE_ADVISOR_GUIDE.md`.
- `NoticePeriodConflictFlagger` (`services/notice_period_conflict.py`): offline HITL notice weeks vs preferred-start conflict bands (never auto-accepts). Gap vs Huntr/Teal/Greenhouse start-date planners. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/NOTICE_PERIOD_CONFLICT_FLAGGER_GUIDE.md`.
- `SeverancePackageGapAdvisor` (`services/severance_package_gap.py`): offline HITL severance weeks vs tenure-scaled expectation bands (never auto-accepts). Gap vs Levels.fyi/Blind/Candor severance calculators. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/SEVERANCE_PACKAGE_GAP_ADVISOR_GUIDE.md`.
- `SigningBonusClawbackAdvisor` (`services/signing_bonus_clawback.py`): offline HITL signing-bonus clawback liability bands (never auto-accepts). Gap vs Levels.fyi/Candor/Blind clawback calculators. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/SIGNING_BONUS_CLAWBACK_ADVISOR_GUIDE.md`.
- `RelocationPackageGapAdvisor` (`services/relocation_package_gap.py`): offline HITL relocation stipend vs move-cost coverage bands (never auto-accepts). Gap vs Huntr/Teal/Levels.fyi relocation math. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/RELOCATION_PACKAGE_GAP_ADVISOR_GUIDE.md`.
- `NonCompeteRestrictivenessFlagger` (`services/noncompete_flagger.py`): offline HITL non-compete duration/geography/garden-leave restrictiveness bands (never auto-accepts). Gap vs Blind/Levels.fyi/Candor offer reviews. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/NONCOMPETE_RESTRICTIVENESS_FLAGGER_GUIDE.md`.
- `EquityVestingCliffAdvisor` (`services/equity_vesting.py`): offline HITL cliff + linear vesting progress for a grant (never auto-accepts). Gap vs Levels.fyi/Candor/Carta vesting calculators. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/EQUITY_VESTING_CLIFF_ADVISOR_GUIDE.md`.
- `InterviewRoundProgressTracker` (`services/interview_rounds.py`): offline HITL multi-round interview progress with allowed transitions (never auto-advances). Gap vs Huntr/Teal/Jobtracker round boards. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/INTERVIEW_ROUND_PROGRESS_TRACKER_GUIDE.md`.
- `RemoteTimezoneOverlapAdvisor` (`services/timezone_overlap.py`): offline HITL weekday timezone-overlap bands vs team core hours (never auto-applies). Gap vs RemoteOK/FlexJobs/WWR timezone filters. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/REMOTE_TIMEZONE_OVERLAP_ADVISOR_GUIDE.md`.
- `GhostJobSignalFlagger` (`services/ghost_job.py`): offline HITL ghost/evergreen JD risk cues (never auto-applies). Gap vs Teal/Simplify/Huntr ghost detectors. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/GHOST_JOB_SIGNAL_FLAGGER_GUIDE.md`.
- `ApplicationPacketCompletenessGate` (`services/packet_completeness.py`): offline HITL resume/cover/portfolio completeness gate (never auto-submits). Gap vs Teal/Huntr/Simplify packet checklists. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/APPLICATION_PACKET_COMPLETENESS_GATE_GUIDE.md`.
- `StarBehavioralStoryMatcher` (`services/star_story.py`): offline HITL STAR story↔JD competency matcher (never auto-sends). Gap vs Interviewing.io/Exponent/Teal behavioral banks. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/STAR_BEHAVIORAL_STORY_MATCHER_GUIDE.md`.
- `PhoneScreenAgendaPlanner` (`services/phone_screen_agenda.py`): offline HITL phone-screen agenda from JD cues (never auto-books). Gap vs Interviewing.io/Exponent/Teal prep UIs. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/PHONE_SCREEN_AGENDA_PLANNER_GUIDE.md`.
- `ProfileHeadlineKeywordScorer` (`services/profile_headline.py`): offline HITL profile headline keyword coverage vs target role keywords (never auto-posts). Gap vs Careerflow/Taplio/premium profile-headline graders. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/PROFILE_HEADLINE_KEYWORD_SCORER_GUIDE.md`.
- `CoverLetterToneAligner` (`services/cover_letter_tone.py`): offline HITL cover-letter tone alignment vs JD culture/pace cues (never auto-sends). Gap vs Teal/Rezi/Kickresume tone matchers. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/COVER_LETTER_TONE_ALIGNER_GUIDE.md`.
- `RecruiterReplyIntentClassifier` (`services/reply_intent.py`): offline HITL recruiter-reply intent classification (interested/scheduling/rejection/nurture; never auto-sends). Gap vs Teal/Huntr/Superhuman inbox labels. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/RECRUITER_REPLY_INTENT_CLASSIFIER_GUIDE.md`.
- `ResumeBulletImpactScorer` (`services/bullet_impact.py`): offline HITL quantified-impact scoring for resume bullets (never auto-rewrites). Gap vs Teal Insights / Jobscan / Resume Worded locked in closed UIs. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/RESUME_BULLET_IMPACT_SCORER_GUIDE.md`.
- `VisaSponsorshipSignalExtractor` (`services/visa_sponsorship.py`): offline HITL visa/work-auth cue extraction from JD text (sponsors/citizenship-only/no-sponsor/transfer; never auto-applies). Gap vs Simplify/Teal and large job-board sponsorship filters locked behind login walls. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/VISA_SPONSORSHIP_SIGNAL_EXTRACTOR_GUIDE.md`.
- `RejectionPatternAnalyzer` (`services/rejection_pattern.py`): offline HITL clustering of rejection reasons into actionable themes (never auto-rewrites resumes). Gap vs Teal Insights / Huntr analytics locked in closed dashboards. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/REJECTION_PATTERN_ANALYZER_GUIDE.md`.
- `JdCultureSignalExtractor` (`services/jd_culture_signals.py`): offline HITL culture-signal extraction from JD text (pace/collaboration/oncall cues; never auto-applies). Gap vs Teal and large job-board JD insights locked in closed UIs. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/JD_CULTURE_SIGNAL_EXTRACTOR_GUIDE.md`.
- `ApplicationFollowUpCadencePlanner` (`services/followup_cadence.py`): offline HITL follow-up day schedule after apply (never auto-nudges). Gap vs Teal/Huntr CRM follow-up reminders locked in closed UIs. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/APPLICATION_FOLLOWUP_CADENCE_GUIDE.md`.
- `InterviewDebriefChecklist` (`services/interview_debrief.py`): offline post-interview HITL debrief checklist (what went well / gaps / follow-ups; never auto-sends). Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/INTERVIEW_DEBRIEF_CHECKLIST_GUIDE.md`.
- `SkillGapLearningPathPlanner` (`services/skill_gap_learning.py`): offline ordered learning milestones for missing skills (HITL; never enrolls courses). Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/SKILL_GAP_LEARNING_PATH_PLANNER_GUIDE.md`.
- `JobPostingFreshnessScorer` (`services/job_freshness.py`): offline job posting freshness bands from age_days (HITL; never auto-applies). Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/JOB_POSTING_FRESHNESS_SCORER_GUIDE.md`.
- `WeeklyApplicationPaceAdvisor` (`services/weekly_pace.py`): offline weekly application pace bands + HITL guidance (never auto-submits). Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/WEEKLY_APPLICATION_PACE_ADVISOR_GUIDE.md`.
- `ApplicationGhostingDetector` (`services/application_ghosting.py`): offline stalled-application urgency + HITL follow-up suggestions (never auto-nudges). Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/APPLICATION_GHOSTING_DETECTOR_GUIDE.md`.
- `ThankYouNoteOutlinePlanner` (`services/thank_you_outline.py`): offline post-interview thank-you email/DM outlines (HITL; never auto-sends). Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/THANK_YOU_NOTE_OUTLINE_PLANNER_GUIDE.md`.
- `InterviewScheduleConflictGuard` (`services/interview_schedule_conflict.py`): offline interview slot overlap advisory (HITL; never writes calendars). Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/INTERVIEW_SCHEDULE_CONFLICT_GUARD_GUIDE.md`.
- `PortfolioProjectMatcher` (`services/portfolio_matcher.py`): offline portfolio bullet ↔ JD theme token-overlap matching (HITL; distinct from ATS keyword coverage / skills fit). Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/PORTFOLIO_PROJECT_MATCHER_GUIDE.md`.
- `OfferDeadlineTracker` (`services/offer_deadline.py`): offline offer deadline countdown + HITL reminders (never auto-declines). Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/OFFER_DEADLINE_TRACKER_GUIDE.md`.
- `InterviewFeedbackSynthesizer` (`services/interview_feedback.py`): offline post-interview notes → HITL debrief (strengths/gaps/follow-ups; never contacts recruiters). Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/INTERVIEW_FEEDBACK_SYNTH_GUIDE.md`.
- `NegotiationTalkingPointsService` (`services/negotiation_talking.py`): offline total-comp counter-offer talking points (never auto-sends). Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/NEGOTIATION_TALKING_POINTS_GUIDE.md`.
- `ReferralIntroDraftService` (`services/referral_intro.py`): HITL warm-intro email + DM drafts (never auto-send; no network). Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/REFERRAL_INTRO_DRAFT_GUIDE.md`.
- `LocationRemoteFitScorer` (`services/location_remote_fit.py`): score candidate geo/remote prefs vs posting location + remote policy (`fit_score` in [0,1] + reasons). Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/LOCATION_REMOTE_FIT_GUIDE.md`.
- `OfferCompareMatrix` (`services/offer_compare.py`): offline multi-offer side-by-side ranking by cash+equity heuristic (never auto-accepts). Optional later narrative polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/OFFER_COMPARE_MATRIX_GUIDE.md`.
- `RecruiterOutreachDraftService` (`services/recruiter_outreach.py`): HITL email + DM outreach drafts (never auto-send; no network). Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/RECRUITER_OUTREACH_DRAFT_GUIDE.md`.
- `CompanyResearchBriefService` (`services/company_research.py`): deterministic offline HITL company briefs (talking points, JD signals, open questions). Never auto-outreach. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/COMPANY_RESEARCH_BRIEF_GUIDE.md`.
- `AtsKeywordCoverageScorer` (`services/ats_keyword_coverage.py`): ATS-style resume↔JD keyword coverage (distinct from skills-list fit). Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/ATS_KEYWORD_COVERAGE_GUIDE.md`.
- `CrossSourceJobDeduper` (`services/cross_source_dedup.py`): fuzzy title+company clustering after exact-URL pass for cross-board near-duplicates (stdlib ``difflib``). Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/CROSS_SOURCE_JOB_DEDUP_GUIDE.md`.
- `InterviewPrepBriefService` (`services/interview_prep.py`): deterministic HITL interview-prep briefs with likely questions, STAR prompts, and focus gaps from job title/company/description. Never contacts recruiters. Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/INTERVIEW_PREP_BRIEF_GUIDE.md`.
- `SalaryBandEstimator` (`services/salary_band.py`): deterministic USD low/mid/high band from seniority + location/remote heuristics (non-authoritative). Optional later narrative polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/SALARY_BAND_ESTIMATOR_GUIDE.md`.
- `ApplicationStageTracker` (`services/application_stages.py`): in-memory CRM-lite pipeline (`saved→applied→interview→offer→accepted|rejected`) with explicit allowed transitions. Never auto-submits. Optional later note polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/APPLICATION_STAGE_TRACKER_GUIDE.md`.
- `SkillsProfileFitScorer` (`services/skills_fit.py`): pure-function skills fit scorer returning `fit_score` in [0.0, 1.0] plus matched/missing skills (case-insensitive; no DB). Optional later LLM skill extraction via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/SKILLS_PROFILE_FIT_GUIDE.md`.
- `ApplicationDraftService` (`services/application_drafts.py`): deterministic HITL draft generator for resume bullets + cover-note templates from job title/company/query. Never auto-submits (SAFETY-aligned). Optional later polish via GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x / Kimi K2. See `docs/guides/APPLICATION_DRAFT_SERVICE_GUIDE.md`.
- `TotaljobsAdapter` (`source_type: totaljobs`): public Totaljobs careers boards (www.totaljobs.com). Postings are recognised by /job/{id}, /jobs/{id}, /job-vacancy/{id}, /details/{id}, /uk/job/{id} URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-194 and `docs/guides/TOTALJOBS_SOURCE_GUIDE.md`.
- `NaukriAdapter` (`source_type: naukri`): public Naukri careers boards (www.naukri.com). Postings are recognised by /job-listings/{id}, /jobdetail/{id}, /jobs/{id}, /job-description/{id}, /recruiters/job/{id} URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-193 and `docs/guides/NAUKRI_SOURCE_GUIDE.md`.
- `SeekAdapter` (`source_type: seek`): public Seek careers boards (www.seek.com.au). Postings are recognised by /job/{id}, /jobs/{id}, /listed-job/{id}, /jobsearch/{id}, /au/job/{id} URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-192 and `docs/guides/SEEK_SOURCE_GUIDE.md`.
- `HandshakeAdapter` (`source_type: handshake`): public Handshake careers boards (joinhandshake.com). Postings are recognised by /jobs/{id}, /job-search/{id}, /postings/{id}, /edu/jobs/{id}, /internship/{id} URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-191 and `docs/guides/HANDSHAKE_SOURCE_GUIDE.md`.
- `CareerbuilderAdapter` (`source_type: careerbuilder`): public CareerBuilder careers boards (www.careerbuilder.com). Postings are recognised by /job/{id}, /jobs/{id}, /jobseeker/jobs/{id}, /share/job/{id}, /career-jobs/{id} URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-190 and `docs/guides/CAREERBUILDER_SOURCE_GUIDE.md`.
- `MonsterAdapter` (`source_type: monster`): public Monster careers boards (www.monster.com). Postings are recognised by /jobs/job/{id}, /job-openings/{id}, /jobs/{id}, /career/{id}, /m/job/{id} URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-189 and `docs/guides/MONSTER_SOURCE_GUIDE.md`.
- `IndeedAdapter` (`source_type: indeed`): public Indeed careers boards (www.indeed.com). Postings are recognised by /viewjob/{id}, /jobs/{id}, /job/{id}, /rc/clk/{id}, /m/jobs/{id} URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-188 and `docs/guides/INDEED_SOURCE_GUIDE.md`.
- `AngellistAdapter` (`source_type: angellist`): public AngelList careers boards (angel.co). Postings are recognised by /jobs/{id}, /startups/{id}, /startup-jobs/{id}, /roles/{id}, /positions/{id} URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-187 and `docs/guides/ANGELLIST_SOURCE_GUIDE.md`.
- `GlassdoorAdapter` (`source_type: glassdoor`): public Glassdoor careers boards (www.glassdoor.com). Postings are recognised by /reviews/{id}, /jobs/{id}, /job-listing/{id}, /positions/{id}, /openings/{id} URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-186 and `docs/guides/GLASSDOOR_SOURCE_GUIDE.md`.
- `ThemuseAdapter` (`source_type: themuse`): public The Muse careers boards (www.themuse.com). Postings are recognised by /jobs/{id}, /job/{id}, /positions/{id}, /openings/{id}, /roles/{id} URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-185 and `docs/guides/THEMUSE_SOURCE_GUIDE.md`.
- `ReedAdapter` (`source_type: reed`): public Reed careers boards (www.reed.co.uk). Postings are recognised by /jobs/{id}, /job/{id}, /details/{id}, /vacancies/{id}, /listings/{id} URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-184 and `docs/guides/REED_SOURCE_GUIDE.md`.
- `ZiprecruiterAdapter` (`source_type: ziprecruiter`): public ZipRecruiter careers boards (www.ziprecruiter.com). Postings are recognised by /jobs/{id}, /job/{id}, /listings/{id}, /openings/{id}, /positions/{id} URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-183 and `docs/guides/ZIPRECRUITER_SOURCE_GUIDE.md`.
- `JoobleAdapter` (`source_type: jooble`): public Jooble careers boards (jooble.org). Postings are recognised by /jobs/{id}, /job/{id}, /vacancy/{id}, /vacancies/{id}, /listings/{id} URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-182 and `docs/guides/JOOBLE_SOURCE_GUIDE.md`.
- `SimplyhiredAdapter` (`source_type: simplyhired`): public SimplyHired careers boards (simplyhired.com). Postings are recognised by /job/{id}, /jobs/{id}, /listings/{id}, /positions/{id}, /openings/{id} URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-181 and `docs/guides/SIMPLYHIRED_SOURCE_GUIDE.md`.
- `PythonjobsAdapter` (`source_type: pythonjobs`): public Python Jobs careers boards (python.org/jobs). Postings are recognised by /python-jobs/{id}, /listings/{id}, /positions/{id}, /jobs/{id}, /job/{id} URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-180 and `docs/guides/PYTHONJOBS_SOURCE_GUIDE.md`.
- `DiceAdapter` (`source_type: dice`): public Dice careers boards. Postings are recognised by /positions/{id}, /jobs/{id}, /job/{id}, /listings/{id}, /tech-jobs/{id} URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-177 and `docs/guides/DICE_SOURCE_GUIDE.md`.
- `WorkintheopenAdapter` (`source_type: workintheopen`): public Work in the Open careers boards. Postings are recognised by /jobs/{id}, /job/{id}, /roles/{id}, /openings/{id}, /positions/{id} URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-179 and `docs/guides/WORKINTHEOPEN_SOURCE_GUIDE.md`.
- `LevelsfyiAdapter` (`source_type: levelsfyi`): public Levels.fyi careers boards (levels.fyi). Postings are recognised by /jobs/{id}, /job/{id}, /roles/{id}, /openings/{id}, /levels/{id} URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-178 and `docs/guides/LEVELSFYI_SOURCE_GUIDE.md`.
- `NofluffjobsAdapter` (`source_type: nofluffjobs`): public No Fluff Jobs careers boards (nofluffjobs.com). Postings are recognised by /pl/{id}, /job/{id}, /offers/{id}, /positions/{id}, /jobs/{id} URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-176 and `docs/guides/NOFLUFFJOBS_SOURCE_GUIDE.md`.
- `CryptojobsAdapter` (`source_type: cryptojobs`): public Crypto Jobs careers boards (cryptojobslist.com). Postings are recognised by /crypto-jobs/{id}, /web3/{id}, /positions/{id}, /jobs/{id}, /job/{id} URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-175 and `docs/guides/CRYPTOJOBS_SOURCE_GUIDE.md`.
- `WorkatastartupAdapter` (`source_type: workatastartup`): public Work at a Startup careers boards (workatastartup.com (YC)). Postings are recognised by /companies/{id}, /startups/{id}, /roles/{id}, /jobs/{id}, /job/{id} URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-174 and `docs/guides/WORKATASTARTUP_SOURCE_GUIDE.md`.
- `PowertoflyAdapter` (`source_type: powertofly`): public PowerToFly careers boards (powertofly.com). Postings are recognised by /opportunities/{id}, /women-tech/{id}, /positions/{id}, /jobs/{id}, /job/{id} URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-173 and `docs/guides/POWERTOFLY_SOURCE_GUIDE.md`.
- `AijobsAdapter` (`source_type: aijobs`): public AI Jobs careers boards (ai-jobs.net). Postings are recognised by /ai-jobs/{id}, /roles/{id}, /openings/{id}, /jobs/{id}, /job/{id} URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-172 and `docs/guides/AIJOBS_SOURCE_GUIDE.md`.
- `FourdayweekAdapter` (`source_type: fourdayweek`): public 4 Day Week careers boards (4dayweek.io). Postings are recognised by /four-day/{id}, /listings/{id}, /positions/{id}, /jobs/{id}, /job/{id} URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-171 and `docs/guides/FOURDAYWEEK_SOURCE_GUIDE.md`.
- `RemoteleafAdapter` (`source_type: remoteleaf`): public RemoteLeaf careers boards (remoteleaf.com). Postings are recognised by /remote/{id}, /leaf-jobs/{id}, /positions/{id}, /jobs/{id}, /job/{id} URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-170 and `docs/guides/REMOTELEAF_SOURCE_GUIDE.md`.
- `PangianAdapter` (`source_type: pangian`): public Pangian careers boards (pangian.com). Postings are recognised by /remote-jobs/{id}, /listings/{id}, /positions/{id}, /jobs/{id}, /job/{id} URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-169 and `docs/guides/PANGIAN_SOURCE_GUIDE.md`.
- `JobgetherAdapter` (`source_type: jobgether`): public Jobgether careers boards (jobgether.com). Postings are recognised by /roles/{id}, /openings/{id}, /positions/{id}, /jobs/{id}, /job/{id} URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-168 and `docs/guides/JOBGETHER_SOURCE_GUIDE.md`.
- `EurotechjobsAdapter` (`source_type: eurotechjobs`): public EuroTechJobs careers boards (eurotechjobs.com). Postings are recognised by /vacancies/{id}, /offers/{id}, /tech-jobs/{id}, /jobs/{id}, /job/{id} URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-167 and `docs/guides/EUROTECHJOBS_SOURCE_GUIDE.md`.
- `AuthenticjobsAdapter` (`source_type: authenticjobs`): public Authentic Jobs careers boards (authenticjobs.com). Postings are recognised by /postings/{id}, /listing/{id}, /opportunities/{id}, /jobs/{id}, /job/{id} URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-166 and `docs/guides/AUTHENTICJOBS_SOURCE_GUIDE.md`.
- `FlexjobsAdapter` (`source_type: flexjobs`): public FlexJobs careers boards (flexjobs.com). Postings are recognised by /search/{id}, /flex-jobs/{id}, /remote-job/{id}, /jobs/{id}, /job/{id} URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-165 and `docs/guides/FLEXJOBS_SOURCE_GUIDE.md`.
- `ArcdevAdapter` (`source_type: arcdev`): public Arc.dev careers boards (arc.dev). Postings are recognised by /jobs/{id}, /job/{id}, /roles/{id}, /positions/{id}, /openings/{id} URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-164 and `docs/guides/ARCDEV_SOURCE_GUIDE.md`.
- `RemotecoAdapter` (`source_type: remoteco`): public Remote.co careers boards (remote.co). Postings are recognised by /remote-jobs/{id}, /jobs/{id}, /job/{id}, /positions/{id}, /careers/{id} URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-163 and `docs/guides/REMOTECO_SOURCE_GUIDE.md`.
- `DynamitejobsAdapter` (`source_type: dynamitejobs`): public Dynamite Jobs careers boards (dynamitejobs.com). Postings are recognised by /jobs/{id}, /job/{id}, /remote-jobs/{id}, /positions/{id}, /listings/{id} URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-162 and `docs/guides/DYNAMITEJOBS_SOURCE_GUIDE.md`.
- `JobspressoAdapter` (`source_type: jobspresso`): public Jobspresso careers boards (jobspresso.co). Postings are recognised by /jobs/{id}, /job/{id}, /remote-jobs/{id}, /postings/{id}, /openings/{id} URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-161 and `docs/guides/JOBSPRESSO_SOURCE_GUIDE.md`.
- `NodeskAdapter` (`source_type: nodesk`): public NoDesk careers boards (nodesk.co). Postings are recognised by /jobs/{id}, /job/{id}, /remote/{id}, /positions/{id}, /careers/{id} URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-160 and `docs/guides/NODESK_SOURCE_GUIDE.md`.
- `JustremoteAdapter` (`source_type: justremote`): public JustRemote careers boards (justremote.co). Postings are recognised by /remote-jobs/{id}, /jobs/{id}, /job/{id}, /listings/{id}, /listing/{id} URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-159 and `docs/guides/JUSTREMOTE_SOURCE_GUIDE.md`.
- `WorkingnomadsAdapter` (`source_type: workingnomads`): public Working Nomads careers boards. Postings are recognised by `/jobs/{id}`, `/job/{id}`, `/remote-jobs/{id}`, `/positions/{id}`, `/position/{id}` URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-158 and `docs/guides/WORKINGNOMADS_SOURCE_GUIDE.md`.
- `HimalayasAdapter` (`source_type: himalayas`): public Himalayas careers boards (himalayas.app). Postings are recognised by `/jobs/{id}`, `/job/{id}`, `/companies/{slug}/jobs/{id}`, `/remote-jobs/{id}`, `/roles/{id}` URL shapes; board indexes, bare company pages, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-157 and `docs/guides/HIMALAYAS_SOURCE_GUIDE.md`.
- `RemotiveAdapter` (`source_type: remotive`): public Remotive careers boards (remotive.com). Postings are recognised by `/remote-jobs/{id}`, `/remote-job/{id}`, `/jobs/{id}`, `/job/{id}`, `/positions/{id}` URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-156 and `docs/guides/REMOTIVE_SOURCE_GUIDE.md`.
- `WelcometothejungleAdapter` (`source_type: welcometothejungle`): public Welcome to the Jungle careers boards (welcometothejungle.com). Postings are recognised by `/jobs/{id}`, `/job/{id}`, `/companies/{slug}/jobs/{id}`, `/offers/{id}`, `/offer/{id}` URL shapes; board indexes, bare company pages, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-155 and `docs/guides/WELCOMETOTHEJUNGLE_SOURCE_GUIDE.md`.
- `WeworkremotelyAdapter` (`source_type: weworkremotely`): public WeWorkRemotely careers boards (weworkremotely.com). Postings are recognised by `/remote-jobs/{id}`, `/jobs/{id}`, `/job/{id}`, `/listings/{id}`, `/listing/{id}` URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-154 and `docs/guides/WEWORKREMOTELY_SOURCE_GUIDE.md`.
- `RemoteokAdapter` (`source_type: remoteok`): public RemoteOK careers boards (remoteok.com). Postings are recognised by `/remote-jobs/{id}`, `/remote-job/{id}`, `/jobs/{id}`, `/job/{id}` URL shapes; board indexes, apply/login/signin/about/index steps, and navigation links are ignored. See ADR-153 and `docs/guides/REMOTEOK_SOURCE_GUIDE.md`.

- `BuiltinAdapter` (`source_type: builtin`): public Built In careers boards (builtin.com / builtinnyc.com / builtinchicago.com). Postings are recognised by `/job/{id}`, `/jobs/{id}`, `/company-jobs/{id}`, `/careers/job/{id}`, `/role/{id}` URL shapes; board indexes, apply/login/signin/about steps, and navigation links are ignored. See ADR-152 and `docs/guides/BUILTIN_SOURCE_GUIDE.md`.

- `OttaAdapter` (`source_type: otta`): public Otta careers boards (otta.com). Postings are recognised by `/jobs/{id}`, `/job/{id}`, `/roles/{id}`, `/role/{id}`, `/openings/{id}` URL shapes; board indexes, apply/login/signin/about steps, and navigation links are ignored. See ADR-151 and `docs/guides/OTTA_SOURCE_GUIDE.md`.

- `WellfoundAdapter` (`source_type: wellfound`): public Wellfound careers boards (wellfound.com / angel.co). Postings are recognised by `/jobs/{id}`, `/job/{id}`, `/role/{id}`, `/roles/{id}`, `/startup-jobs/{id}` URL shapes; board indexes, apply/login/signin/about steps, and navigation links are ignored. See ADR-150 and `docs/guides/WELLFOUND_SOURCE_GUIDE.md`.

- `YelloAdapter` (`source_type: yello`): public Yello careers boards. Postings
  are recognised by `/jobs/{id}`, `/job/{id}`, `/position/{id}`,
  `/positions/{id}`, and `/opening/{id}` URL shapes; board indexes,
  apply/login/signin/about steps, and navigation links are ignored. See ADR-149
  and `docs/guides/YELLO_SOURCE_GUIDE.md`.

- `PaycomAdapter` (`source_type: paycom`): public Paycom careers boards.
  Postings are recognised by `/jobs/{id}`, `/job/{id}`, `/posting/{id}`,
  `/postings/{id}`, and `/opportunity/{id}` URL shapes; board indexes,
  apply/login/signin/about steps, and navigation links are ignored. See ADR-148
  and `docs/guides/PAYCOM_SOURCE_GUIDE.md`.

- `HireVueAdapter` (`source_type: hirevue`): public HireVue careers boards.
  Postings are recognised by `/jobs/{id}`, `/job/{id}`, `/careers/{id}`,
  `/careers/job/{id}`, and `/requisition/{id}` URL shapes; board indexes,
  apply/login/signin/about steps, and navigation links are ignored. See ADR-147
  and `docs/guides/HIREVUE_SOURCE_GUIDE.md`.

- `JibeAdapter` (`source_type: jibe`): public Jibe careers boards
  (`*.jibe.com`). Postings are recognised by `/jobs/{id}`, `/job/{id}`,
  `/position/{id}`, `/positions/{id}`, and `/requisition/{id}` URL shapes;
  board indexes, apply/login/signin/about steps, and navigation links are
  ignored. See ADR-146 and `docs/guides/JIBE_SOURCE_GUIDE.md`.

- `RadancyAdapter` (`source_type: radancy`): public Radancy careers boards
  (`*.radancy.com`, `*.jobs.net`). Postings are recognised by `/jobs/{id}`,
  `/job/{id}`, `/search/job/{id}`, `/careers/{id}`, and `/careers/job/{id}`
  URL shapes; board indexes, apply/login/signin/about steps, and navigation
  links are ignored. See ADR-145 and `docs/guides/RADANCY_SOURCE_GUIDE.md`.

- `SilkRoadAdapter` (`source_type: silkroad`): public SilkRoad Recruiting boards
  (`*.silkroad.com`). Postings are recognised by `/jobs/{id}`, `/job/{id}`,
  `/posting/{id}`, `/postings/{id}`, and `/opportunity/{id}` URL shapes;
  board indexes, apply/login/signin/about steps, and navigation links are
  ignored. See ADR-144 and `docs/guides/SILKROAD_SOURCE_GUIDE.md`.

- `AdpAdapter` (`source_type: adp`): public ADP Recruiting boards
  (`*.adp.com`). Postings are recognised by `/jobs/{id}`, `/job/{id}`,
  `/careers/{id}`, `/careers/job/{id}`, and `/requisitions/{id}` URL shapes;
  board indexes, apply/login/signin/about steps, and navigation links are
  ignored. See ADR-143 and `docs/guides/ADP_SOURCE_GUIDE.md`.

- `ParadoxAdapter` (`source_type: paradox`): public Paradox Olivia careers
  boards (`*.paradox.ai`). Postings are recognised by `/jobs/{id}`, `/job/{id}`,
  `/careers/{id}`, `/careers/job/{id}`, and `/opportunities/{id}` URL shapes;
  board indexes, apply/login/signin/about steps, and navigation links are
  ignored. See ADR-142 and `docs/guides/PARADOX_SOURCE_GUIDE.md`.

- `CatsoneAdapter` (`source_type: catsone`): public CATS careers boards
  (`*.catsone.com`). Postings are recognised by `/jobs/{id}`, `/job/{id}`,
  `/careers/{id}`, `/careers/job/{id}`, and `/postings/{id}` URL shapes; board
  indexes, apply/login/signin/about steps, and navigation links are ignored. See
  ADR-141 and `docs/guides/CATSONE_SOURCE_GUIDE.md`.
- `ApplicantProAdapter` (`source_type: applicantpro`): public ApplicantPro
  careers boards (`*.applicantpro.com`). Postings are recognised by
  `/jobs/{id}`, `/job/{id}`, `/careers/{id}`, `/careers/job/{id}`, and
  `/openings/{id}` URL shapes; board indexes, apply/login/signin/about steps,
  and navigation links are ignored. See ADR-140 and
  `docs/guides/APPLICANTPRO_SOURCE_GUIDE.md`.
- `BrassringAdapter` (`source_type: brassring`): public IBM Kenexa BrassRing
  careers boards (`*.brassring.com`). Postings are recognised by
  `/jobs/{id}`, `/job/{id}`, `/jobdetail/{id}`, `/FgJobDetail/{id}`, and
  `/careers/{id}` URL shapes; board indexes, apply/login/signin/about steps,
  and navigation links are ignored. See ADR-139 and
  `docs/guides/BRASSRING_SOURCE_GUIDE.md`.
- `HireezAdapter` (`source_type: hireez`): public HireEZ / Hiretual careers
  boards (`*.hireez.com`). Postings are recognised by
  `/jobs/{id}`, `/job/{id}`, `/careers/{id}`, `/careers/job/{id}`, and
  `/positions/{id}` URL shapes; board indexes, apply/login/signin/about steps,
  and navigation links are ignored. See ADR-138 and
  `docs/guides/HIREEZ_SOURCE_GUIDE.md`.
- `EployAdapter` (`source_type: eploy`): public Eploy careers
  boards (`*.eploy.net`). Postings are recognised by
  `/jobs/{id}`, `/job/{id}`, `/careers/{id}`, `/careers/job/{id}`, and
  `/role/{id}` URL shapes; board indexes, apply/login/signin/about steps,
  and navigation links are ignored. See ADR-137 and
  `docs/guides/EPLOY_SOURCE_GUIDE.md`.
- `BeameryAdapter` (`source_type: beamery`): public Beamery careers
  boards (`*.beamery.com`). Postings are recognised by
  `/jobs/{id}`, `/job/{id}`, `/careers/{id}`, `/careers/job/{id}`, and
  `/campaign/{id}` URL shapes; board indexes, apply/login/signin/about steps,
  and navigation links are ignored. See ADR-136 and
  `docs/guides/BEAMERY_SOURCE_GUIDE.md`.
- `CornerstoneAdapter` (`source_type: cornerstone`): public Cornerstone OnDemand careers
  boards (`*.csod.com`). Postings are recognised by
  `/jobs/{id}`, `/job/{id}`, `/careers/{id}`, `/careers/job/{id}`, and
  `/opening/{id}` URL shapes; board indexes, apply/login/signin/about steps,
  and navigation links are ignored. See ADR-135 and
  `docs/guides/CORNERSTONE_SOURCE_GUIDE.md`.
- `PCRecruiterAdapter` (`source_type: pcrecruiter`): public PCRecruiter careers
  boards (`*.pcrecruiter.com`). Postings are recognised by
  `/jobs/{id}`, `/job/{id}`, `/careers/{id}`, `/careers/job/{id}`, and
  `/requisition/{id}` URL shapes; board indexes, apply/login/signin/about steps,
  and navigation links are ignored. See ADR-134 and
  `docs/guides/PCRECRUITER_SOURCE_GUIDE.md`.
- `JobDivaAdapter` (`source_type: jobdiva`): public JobDiva careers
  boards (`*.jobdiva.com`). Postings are recognised by
  `/jobs/{id}`, `/job/{id}`, `/careers/{id}`, `/careers/job/{id}`, and
  `/jd/{id}` URL shapes; board indexes, apply/login/signin/about steps,
  and navigation links are ignored. See ADR-133 and
  `docs/guides/JOBDIVA_SOURCE_GUIDE.md`.
- `CrelateAdapter` (`source_type: crelate`): public Crelate careers
  boards (`*.crelate.com`). Postings are recognised by
  `/jobs/{id}`, `/job/{id}`, `/careers/{id}`, `/careers/job/{id}`, and
  `/opportunity/{id}` URL shapes; board indexes, apply/login/signin/about steps,
  and navigation links are ignored. See ADR-132 and
  `docs/guides/CRELATE_SOURCE_GUIDE.md`.
- `TribepadAdapter` (`source_type: tribepad`): public Tribepad careers
  boards (`*.tribepad.com`). Postings are recognised by
  `/jobs/{id}`, `/job/{id}`, `/careers/{id}`, `/careers/job/{id}`, and
  `/vacancy/{id}` URL shapes; board indexes, apply/login/signin/about steps,
  and navigation links are ignored. See ADR-131 and
  `docs/guides/TRIBEPAD_SOURCE_GUIDE.md`.
- `VincereAdapter` (`source_type: vincere`): public Vincere careers
  boards (`*.vincere.io`). Postings are recognised by
  `/jobs/{id}`, `/job/{id}`, `/careers/{id}`, `/careers/job/{id}`, and
  `/job-detail/{id}` URL shapes; board indexes, apply/login/signin/about steps,
  and navigation links are ignored. See ADR-130 and
  `docs/guides/VINCERE_SOURCE_GUIDE.md`.
- `RecruitCrmAdapter` (`source_type: recruitcrm`): public RecruitCRM careers
  boards (`*.recruitcrm.io`). Postings are recognised by
  `/jobs/{id}`, `/job/{id}`, `/careers/{id}`, `/careers/job/{id}`, and
  `/opening/{id}` URL shapes; board indexes, apply/login/signin/about steps,
  and navigation links are ignored. See ADR-129 and
  `docs/guides/RECRUITCRM_SOURCE_GUIDE.md`.
- `CareerPlugAdapter` (`source_type: careerplug`): public CareerPlug careers
- `TrackerRmsAdapter` (`source_type: trackerrms`): public TrackerRMS careers
- `ApplicantStackAdapter` (`source_type: applicantstack`): public ApplicantStack
  careers boards (`*.applicantstack.com`). Postings are recognised by
  `/jobs/{id}`, `/job/{id}`, `/careers/{id}`, `/careers/job/{id}`, and
  `/postings/{id}` URL shapes; board indexes, apply/login/signin/about steps,
  and navigation links are ignored. See ADR-126 and
  `docs/guides/APPLICANTSTACK_SOURCE_GUIDE.md`.
- `TalentLyftAdapter` (`source_type: talentlyft`): public TalentLyft careers boards
  (`apply.talentlyft.com`). Postings are recognised by `/jobs/{id}`, `/job/{id}`,
  `/careers/{id}`, `/careers/job/{id}`, and
  `/openings/{id}` URL shapes; board indexes, apply/login/signin/about steps,
  and navigation links are ignored. See ADR-125 and
  `docs/guides/TALENTLYFT_SOURCE_GUIDE.md`.
- `PageUpAdapter` (`source_type: pageup`): public PageUp careers boards
  (`careers.pageuppeople.com`). Postings are recognised by `/jobs/{id}`, `/job/{id}`,
  `/careers/{id}`, `/careers/job/{id}`, and
  `/opportunities/{id}` URL shapes; board indexes, apply/login/signin/about steps,
  and navigation links are ignored. See ADR-123 and
  `docs/guides/PAGEUP_SOURCE_GUIDE.md`.
- `CeipalAdapter` (`source_type: ceipal`): public Ceipal careers boards
  (`jobs.ceipal.com`). Postings are recognised by `/jobs/{id}`, `/job/{id}`,
  `/careers/{id}`, `/careers/job/{id}`, and
  `/requisitions/{id}` URL shapes; board indexes, apply/login/signin/about steps,
  and navigation links are ignored. See ADR-124 and
  `docs/guides/CEIPAL_SOURCE_GUIDE.md`.
- `JobylonAdapter` (`source_type: jobylon`): public Jobylon careers boards
  (`jobs.jobylon.com`). Postings are recognised by `/jobs/{id}`, `/job/{id}`,
  `/careers/{id}`, `/careers/job/{id}`, `/positions/{id}`, and
  `/vacancies/{id}` URL shapes; board indexes, apply/login/signin/about steps,
  and navigation links are ignored. See ADR-122 and
  `docs/guides/JOBYLON_SOURCE_GUIDE.md`.
- `JobAdderAdapter` (`source_type: jobadder`): public JobAdder careers boards
- `DoverAdapter` (`source_type: dover`): public Dover careers boards
- `PolymerAdapter` (`source_type: polymer`): public Polymer careers boards
- `LoxoAdapter` (`source_type: loxo`): public Loxo careers boards
- `HibobAdapter` (`source_type: hibob`): public HiBob (Bob) careers boards
  (`*.hibob.com`). Postings are recognised by `/jobs/{id}`, `/job/{id}`,
  `/careers/{id}`, `/careers/job/{id}`, and `/positions/{id}` URL shapes; board
  indexes, apply/login/signin/about steps, and navigation links are ignored. See
  ADR-118 and `docs/guides/HIBOB_SOURCE_GUIDE.md`.

- `PaylocityAdapter` (`source_type: paylocity`): public Paylocity careers boards
  (`*.paylocity.com`). Postings are recognised by `/jobs/{id}`, `/JobDetails/{id}`,
  `/careers/{id}`, `/careers/job/{id}`, and `/openings/{id}` URL shapes; board
  indexes, apply/login/signin/about steps, and navigation links are ignored. See
  ADR-116 and `docs/guides/PAYLOCITY_SOURCE_GUIDE.md`.
- `BullhornAdapter` (`source_type: bullhorn`): public Bullhorn careers boards
  (`*.bullhornstaffing.com`). Postings are recognised by `/jobs/{id}`, `/Job/{id}`,
  `/careers/{id}`, `/careers/job/{id}`, and `/position/{id}` URL shapes; board
  indexes, apply/login/signin/about steps, and navigation links are ignored. See
  ADR-115 and `docs/guides/BULLHORN_SOURCE_GUIDE.md`.
- `UkgAdapter` (`source_type: ukg`): public UKG/UltiPro careers boards
  (`*.ultipro.com` / `*.ukg.net`). Postings are recognised by `/jobs/{id}`, `/job/{id}`,
  `/opportunities/{id}`, `/opportunity/{id}`, and `/careers/job/{id}` URL shapes; board
  indexes, apply/login/signin/about steps, and navigation links are ignored. See
  ADR-114 and `docs/guides/UKG_SOURCE_GUIDE.md`.
- `FactorialAdapter` (`source_type: factorial`): public Factorial HR careers boards
  (`*.factorialhr.com`). Postings are recognised by `/jobs/{id}`, `/job/{id}`,
  `/careers/{id}`, `/careers/job/{id}`, and `/open-positions/{id}` URL shapes; board
  indexes, apply/login/signin/about steps, and navigation links are ignored. See
  ADR-113 and `docs/guides/FACTORIAL_SOURCE_GUIDE.md`.
- `ManatalAdapter` (`source_type: manatal`): public Manatal careers boards
  (`*.manatal.com`). Postings are recognised by `/jobs/{id}`, `/job/{id}`,
  `/careers/{id}`, `/careers/job/{id}`, and `/openings/{id}` URL shapes; board
  indexes, apply/login/signin/about steps, and navigation links are ignored. See
  ADR-110 and `docs/guides/MANATAL_SOURCE_GUIDE.md`.
- `JoinAdapter` (`source_type: join`): public Join careers boards (`join.com`).
  Postings are recognised by `/companies/{slug}/jobs/{id}`, `/jobs/{id}`,
  `/job/{id}`, and `/positions/{id}` URL shapes; board indexes, apply/login/signin/about
  steps, and navigation links are ignored. See ADR-112 and
  `docs/guides/JOIN_SOURCE_GUIDE.md`.
- `SoftgardenAdapter` (`source_type: softgarden`): public Softgarden careers boards
  (`*.softgarden.io`). Postings are recognised by `/job/{id}`, `/jobs/{id}`,
  `/vacancies/{id}`, `/vacancy/{id}`, and `/position/{id}` URL shapes; board
  indexes, apply/login/signin/about steps, and navigation links are ignored. See
  ADR-111 and `docs/guides/SOFTGARDEN_SOURCE_GUIDE.md`.
- `ClearCompanyAdapter` (`source_type: clearcompany`): public ClearCompany careers
  boards (`*.clearcompany.com`). Postings are recognised by `/careers/job/{id}`,
  `/careers/{id}`, `/jobs/{id}`, `/job/{id}-{slug}`, and `/position/{id}` URL
  shapes; board indexes, apply/login/signin/about steps, and navigation links are
  ignored. See ADR-107 and `docs/guides/CLEARCOMPANY_SOURCE_GUIDE.md`.
- `AppliedAdapter` (`source_type: applied`): public Applied careers boards
  (`*.applied.co`). Postings are recognised by `/jobs/{id}`, `/j/{id}`,
  `/role/{id}`, `/roles/{id}`, and `/job/{id}` URL shapes; board indexes,
  apply/login/signin/about steps, and navigation links are ignored. See ADR-108
  and `docs/guides/APPLIED_SOURCE_GUIDE.md`.- `HireologyAdapter` (`source_type: hireology`): public Hireology careers boards
- `RecruiterflowAdapter` (`source_type: recruiterflow`): public Recruiterflow
  careers boards (`*.recruiterflow.com`). Postings are recognised by
  `/jobs/{id}`, `/job/{id}`, `/careers/job/{id}`, `/openings/{id}`, and
  `/opening/{id}` URL shapes; board indexes, apply/login/signin/about steps,
  and navigation links are ignored. See ADR-109 and
  `docs/guides/RECRUITERFLOW_SOURCE_GUIDE.md`.
- `HireologyAdapter` (`source_type: hireology`): public Hireology careers boards
  (`careers.hireology.com`). Postings are recognised by `/jobs/{id}`,
  `/careers/job/{id}`, and `/job/{id}/{slug}` URL shapes; board indexes,
  apply/login/signin steps, and navigation links are ignored. See ADR-104 and
  `docs/guides/HIREOLOGY_SOURCE_GUIDE.md`.
- `DayforceAdapter` (`source_type: dayforce`): public Dayforce (Ceridian) careers
  boards (`*.dayforcehcm.com`). Postings are recognised by `/JobDetail/{id}`,
  `/careers/job/{id}`, `/MyCareer/JobDetail?jobId={id}`, and `/positions/{id}`
  URL shapes; board indexes, apply/login/signin steps, and navigation links are
  ignored. See ADR-105 and `docs/guides/DAYFORCE_SOURCE_GUIDE.md`.
- `HomerunAdapter` (`source_type: homerun`): public Homerun careers boards
  (`*.homerun.co`). Postings are recognised by `/jobs/{id}-{slug}`, `/o/{id}`,
  and `/vacancies/{id}` URL shapes; board indexes, apply/login/signin/about
  steps, and navigation links are ignored. See ADR-106 and
  `docs/guides/HOMERUN_SOURCE_GUIDE.md`.
- `JobScoreAdapter` (`source_type: jobscore`): public JobScore careers boards
  (`careers.jobscore.com` / `*.jobscore.com`). Postings are recognised by
  `/careers/{company}/jobs/{slug}-{id}`, `/careers/{company}/jobs/{id}`,
  `/jobs/{id}`, `/jobs/{slug}/{id}`, and `/position(s)/{id}` URL shapes;
  board indexes, apply/login/signin steps, and navigation links are ignored.
  See ADR-101 and `docs/guides/JOBSCORE_SOURCE_GUIDE.md`.
- `EightfoldAdapter` (`source_type: eightfold`): public Eightfold AI careers
  boards (`{company}.eightfold.ai`). Postings are recognised by
  `/careers/job/{id}`, `/careers/job/{id}/{slug}`, `/career_detail/{id}`,
  `/position/{id}`, and `/jobs/{id}` URL shapes; board indexes, apply/login
  steps, search facets, and navigation links are ignored. See ADR-102 and
  `docs/guides/EIGHTFOLD_SOURCE_GUIDE.md`.
- `AvatureAdapter` (`source_type: avature`): public Avature careers portals.
  Postings are recognised by `/JobDetail/{id}`, `/JobDetail.aspx?JobId={id}`,
  `/careers/{id}`, `/careers/job/{id}`, `/careers/VacancyDetail/{id}`,
  `/Vacancy/{id}`, and `/vacancies/{id}` URL shapes; board indexes,
  apply/login/RegisterCandidate/about links are ignored. See ADR-103 and
  `docs/guides/AVATURE_SOURCE_GUIDE.md`.
- `GemAdapter` (`source_type: gem`): public Gem careers boards
  (`jobs.gem.com` / `{company}.gem.com`). Postings are recognised by
  `/{company}/{jobId}`, `/jobs/{jobId}`, `/openings/{id}`, and
  `/careers/...` vanity URL shapes; board indexes, apply/login steps, and
  navigation links are ignored. See ADR-100 and
  `docs/guides/GEM_SOURCE_GUIDE.md`.
- `ComeetAdapter` (`source_type: comeet`): public Comeet careers boards
  (`www.comeet.co` / `www.comeet.com`). Postings are recognised by
  `/jobs/{company}/{companyId}/{jobSlug}/{jobId}` URL shapes; board indexes,
  apply/login steps, and navigation links are ignored. See ADR-098 and
  `docs/guides/COMEET_SOURCE_GUIDE.md`.
- `PhenomPeopleAdapter` (`source_type: phenom`): a dedicated adapter for public
  Phenom People careers sites. Postings are recognised by `/job/{id}/{slug}` or
  `/jobs/{id}` path shapes, while list/index/search/login/apply-step links are
  ignored. See ADR-095 and `docs/guides/PHENOM_SOURCE_GUIDE.md`.
- `RipplingAdapter` (`source_type: rippling`): public Rippling careers boards
  (`*.rippling.com`, especially `ats.rippling.com`). Postings are recognised by
  terminal `/jobs/{uuid}` detail paths; board indexes, application subpaths,
  generic navigation, and absolute non-Rippling links are ignored. See ADR-096
  and `docs/guides/RIPPLING_SOURCE_GUIDE.md`.
  ignored. See ADR-097 and `docs/guides/PHENOM_SOURCE_GUIDE.md`.
- `PinpointAdapter` (`source_type: pinpoint`): public Pinpoint HR careers boards
  (`{org}.pinpointhq.com`). Postings are recognised by `/postings/{uuid}`
  (optional locale prefix) or `/jobs/{jobId}` URL shapes; apply/login steps and
  board navigation links are ignored. See ADR-097 and
  `docs/guides/PINPOINT_SOURCE_GUIDE.md`.
- `FountainAdapter` (`source_type: fountain`): public Fountain careers boards
  (`{org}.fountain.com`, `web.fountain.com`). Postings are recognised by
  `/apply/{company}/{positionId}`, tenant `/apply/{slug}`, or `/jobs/{jobId}`,
  `/openings/{id}`, and `/positions/{id}` URL shapes; apply confirmation/login
  steps and board navigation links are ignored. See ADR-099 and
  `docs/guides/FOUNTAIN_SOURCE_GUIDE.md`.
- `ZohoRecruitAdapter` (`source_type: zoho_recruit`): a dedicated adapter for
  public Zoho Recruit (`*.zohorecruit.com`) careers portals and vanity-domain
  proxies. Postings are recognised by `jobId` / `jid` / `job_id` query ids or
  terminal `/job/{id}` / `/jobs/{id}` / `/careers/{id}` /
  `/Jobs/Careers/{id}` path shapes; apply/login steps and `source=apply` /
  `mode=apply` links are ignored. See ADR-093 and
  `docs/guides/ZOHO_RECRUIT_SOURCE_GUIDE.md`.
- `BreezyHrAdapter` (`source_type: breezyhr`): a dedicated adapter for public
  Breezy HR careers sites (`{company}.breezy.hr`). Postings are recognised
  by their terminal `/p/{positionId}` URL shape (optional hyphenated title
  slug). See ADR-091 and `docs/guides/BREEZYHR_SOURCE_GUIDE.md`.
- `FreshteamAdapter` (`source_type: freshteam`): public Freshteam careers boards. See ADR-094 and `docs/guides/FRESHTEAM_SOURCE_GUIDE.md`.
- `SuccessFactorsAdapter` (`source_type: successfactors`): a dedicated adapter
  for public SAP SuccessFactors (`*.successfactors.com` / `*.successfactors.eu`)
  careers portals. Postings are recognised by `jobId` / `career_job_req_id`
  query requisitions or terminal `/job/{id}` / `/jobs/{id}` path shapes;
  apply/login steps are ignored. See ADR-090 and
  `docs/guides/SUCCESSFACTORS_SOURCE_GUIDE.md`.
- `OracleTaleoAdapter` (`source_type: oracle_taleo`): a dedicated adapter for
  public Oracle Taleo (`*.taleo.net`) and Oracle Cloud HCM careers portals.
  Postings are recognised by `job=` / `jobId` query requisitions or terminal
  `/job/{id}` / `/jobs/{id}` path shapes; apply/login steps are ignored. See
  ADR-089 and `docs/guides/ORACLE_TALEO_SOURCE_GUIDE.md`.
- `WorkdayAdapter` (`source_type: workday`): a structured-JSON adapter for public
  Workday careers boards (`{tenant}.wd{N}.myworkdayjobs.com`). The listing page
  is a client-rendered SPA, so the adapter POSTs to the public CXS endpoint
  `/wday/cxs/{tenant}/{site}/jobs` (hard page size 20), maps each
  `jobPostings[]` entry onto `{origin}/{locale}/{site}{externalPath}`, and
  captures the trailing `JR…` / `R-…` requisition token as `external_id`. See
  ADR-088 and `docs/guides/WORKDAY_SOURCE_GUIDE.md`.
- `IcimsAdapter` (`source_type: icims`): a dedicated adapter for public iCIMS
  careers portals (`careers-{tenant}.icims.com`, plus vanity-domain proxies).
  Postings are recognised purely by their `/jobs/{jobId}/{slug}/job` URL shape
  (terminal literal `job`, numeric id, slug optional) — so the `/jobs/search`
  grid, the application step, and navigation links are ignored and the numeric
  id is captured as the `external_id`. Titles fall back to the anchor `title`
  attribute when the anchor text is empty. See ADR-087.
- `JobviteAdapter` (`source_type: jobvite`): a dedicated adapter for public
  Jobvite careers sites (`jobs.jobvite.com/{company}`). Postings are recognised
  purely by their terminal *singular* `/job/{jobId}` URL shape (also matched
  under a `/careers/{company}` prefix), where `jobId` is a mixed-case
  alphanumeric id — so the plural `/jobs` list page, the `/job/{jobId}/apply`
  step, and navigation links are ignored and the id is captured as the
  `external_id`. See ADR-086.

### Changed
- Model lifecycle refresh (2026-12-06, verified on the Google, Anthropic and Moonshot
  pages): Gemini 4 Argon (`gemini-4-argon`) is no longer presented as a current model.
  Google deprecated it on 2026-12-01 and, from 2026-12-15, serves every request with
  `gemini-4-carbon` at Carbon rates (same schema, rate limits and $4 / $20 Standard
  price). README, `CONFIGURATION.md`, `.env.example` and `docs/TROUBLESHOOTING.md` now
  offer `gemini-4-carbon` (direct replacement) or `gemini-4-neon` (faster) instead, and
  a new *Model lifecycle* table in `CONFIGURATION.md` records Argon, the `gemini-2.5-pro`
  / `gemini-2.5-flash` routing to `gemini-3.8-flash` / `gemini-3.5-flash-lite`
  (2026-12-01), the Claude Sonnet 4.5 retirement (2026-11-30), Claude Opus 4.5
  (retiring 2027-01-22), Kimi K2.6 / K2.7 Code (retiring at the end of December 2026), the
  end of the Carbon introductory price and timeout advice for Carbon's longer thinking.
  The optional-enrichment phrase in 354 guides and module docstrings now reads "GPT-6.2
  Astra / Claude Opus 5.5 / Gemini 4 Carbon / Kimi K3.1 Pro" (one reviewed `perl`
  replacement), and the model-stack doc guard flags Gemini 4 Argon outside deprecation
  notices and also scans `.env.example`. Defaults are unchanged (`gemini-3.8-flash`,
  `claude-haiku-5-5`, `gpt-6-luna`, `kimi-k3.1-pro`); `gemini-4-argon` stays accepted
  and keeps the Gemini 4 request shape.
- LLM enrichment docs follow the model line-ups verified on 2026-11-19 on the OpenAI and
  Google model pages (Anthropic and Moonshot are unchanged). README, `CONFIGURATION.md`,
  `docs/CONFIGURATION.md`, `.env.example`, `ARCHITECTURE.md`, `docs/TROUBLESHOOTING.md`
  and the use-case catalog add `gpt-6.2-sol` (OpenAI's everyday model, released
  2026-11-17, superseding `gpt-6.1-sol` at the same price), `gpt-6.2-astra` (flagship,
  superseding `gpt-6-astra` at 20% lower input and output prices) and `gemini-4-neon` (GA
  2026-11-18, between Gemini 4 Hydrogen and Carbon, paid tier only). A new
  *Newest models* table in `CONFIGURATION.md` records their context windows, prices
  (including cached input, cache writes and the GPT-6.2 surcharge above 272K input
  tokens) and request shape, and the troubleshooting table covers Gemini 4 Neon on a
  free-tier key and GPT aliases that hide the model id. Defaults are unchanged
  (`gpt-6-luna`, `gemini-3.8-flash`), and the Gemini 4 request test now also pins
  `gemini-4-neon` (`thinkingLevel: LOW`, Google's default output limit, no sampling
  parameters).
- LLM enrichment docs follow the model line-ups verified on 2026-11-12 on the OpenAI,
  Anthropic, Google and Moonshot model pages. README, `CONFIGURATION.md`,
  `.env.example` and `docs/TROUBLESHOOTING.md` add `claude-fable-5-2` (Anthropic's new
  model for demanding reasoning; needs 30-day data retention), `gemini-4-hydrogen`
  (released 2026-11-12; Google's recommended upgrade from Gemini 3.8 Flash),
  `gemini-4-carbon`, `gemini-3.5-flash-lite` and `gpt-6.1-terra` as options, and date
  the Kimi K2 retirement: closed to new users on 2026-10-31, retiring by the end of
  December 2026. Defaults are unchanged; `gemini-3.8-flash` stays the Gemini default at
  half the price of `gemini-4-hydrogen` through 2026-12-31. The Claude request test now
  also covers `claude-fable-5-2`, and the model-stack doc guard flags the superseded
  Claude Fable 5.1.
- Guides, the use-case catalog, and module docstrings no longer name the retired "GPT-5.5 / Claude Sonnet 4.6 / Gemini 3.x (or 2.5) / Kimi K2" stack for optional LLM enrichment (407 changed lines across 356 files). They now name the provider flagships verified on 2026-11-07: GPT-6 Astra, Claude Opus 5.5, Gemini 4 Argon, and Kimi K3.1 Pro. Architecture decision records keep their original wording because they record the context of past decisions. `tests/unit/test_docs_model_stack_current.py` now fails if retired names (GPT-5.x, GPT-4o, Claude Sonnet/Opus 4.x, Kimi K2, Gemini 2.5) reappear in README/docs or `src`/`scripts`, except on lines announcing a retirement.
- README restructured into a focused product page: pitch, hero demo, why, architecture
  diagram, 60-second quickstart (offline seed and live boards), feature map, current
  model stack, API overview and docs map. The demo gallery, use-case/advisor tables and
  engineering notes moved verbatim to `docs/USE_CASE_CATALOG.md`, and the source-adapter
  table to `docs/SUPPORTED_SOURCES.md`; CONTRIBUTING now routes new advisor entries to
  the catalog. Added `docs/guides/PORTFOLIO_WALKTHROUGH.md`, an end-to-end search
  recorded live against public Greenhouse and Lever boards.
- LLM enrichment defaults move to the current model line-ups: `gpt-6-luna`
  (`OPENAI_REASONING_EFFORT=none`), `claude-haiku-5-5` (`CLAUDE_EFFORT=low`),
  `gemini-3.8-flash` and `kimi-k3.1-pro` on `https://api.moonshot.ai/v1`. Requests
  allow 1,024 output tokens because reasoning tokens count toward the cap, and only send
  sampling parameters where the provider accepts them: Kimi K3 rejects any
  `temperature` other than 1.0, Claude 5.5 returns 400 for custom sampling values,
  Gemini 3.6+ ignores them, and OpenAI accepts `temperature` only with
  `reasoning_effort: none`.

### Fixed
- Run schedules: `GET /schedules/preview` no longer answers `500` for an `after` on the
  first or last day of the calendar. `CronExpression.iter_fires` / `next_fire` started
  their search on the day before `after`'s local date, which raised `OverflowError` when
  that date was 0001-01-01 (any time zone at `0001-01-01T00:00:00Z`, the instant Go's
  zero `time.Time` and .NET's `DateTime.MinValue` serialize to) or when the zone's wall
  clock was already past 9999-12-31 (`after=9999-12-31T23:00:00Z` in `Asia/Tokyo`); an
  inclusive search at the first instant overflowed too. The search now starts no earlier
  than 0001-01-01 and skips local times before 0001-01-01 00:00 UTC, so the preview lists
  the first fires of the calendar, and near the end of year 9999 it returns the fires
  that are left (possibly none) as it already did in UTC. Schedules themselves were not
  affected: their `start_at` is 1970 or later.
- Application tracker: writes that lose a race to another request are now the documented
  `409 application was changed by another request; retry` and change nothing. Each
  event's sequence was read inside the writer's own transaction, after its `UPDATE` had
  waited for the other writer's commit, so two simultaneous stage moves both returned
  `200`: the second was validated against a stage that was gone (a `rejected`, final
  application could end up `applied`, with `saved → rejected` then `saved → applied` in
  its timeline), and a racing archive recorded a second `archived` event. Races that did
  collide on the unique constraints were `500`s, because the constraint fails when the
  write is flushed, before the commit the routes guarded: two timeline notes at once, or a
  double-submitted `POST /applications` (now the usual `409` with `Location`). The event
  now takes one past the revision read before the application is reloaded and validated,
  and the routes map the collision to `409` wherever it is raised.
- LLM enrichment: GPT models that always reason no longer receive
  `reasoning_effort: none`. With `OPENAI_MODEL` set to `gpt-6.2-sol` or `gpt-6.2-astra`
  (released 2026-11-17), or to `gpt-6.1-sol` or `gpt-6-astra`, the default
  `OPENAI_REASONING_EFFORT=none` (meant for `gpt-6-luna`) was sent together with
  `temperature: 0.2`. These models only accept efforts from `low` up (OpenAI's GPT-6.2
  pages say the API rejects `none`), so every enrichment call failed and runs silently
  fell back to deterministic-only output. Their requests now send `none` and `minimal`
  as `low` (OpenAI's GPT-6.2 migration advice) and never send `temperature`; gateway ids
  such as `openai/gpt-6.2-sol` are recognised too. Other efforts pass through unchanged,
  and `gpt-6-luna` / `gpt-6.1-terra`, which accept `none`, keep `none` with `temperature`.
- Dedupe: postings whose titles differ only in a `+` or `#` that ends a word are no
  longer merged. The posting identity (normalized title + company + location) dropped
  every symbol, so `Senior C++ Engineer`, `Senior C# Engineer` and `Senior C Engineer`
  at the same company and location were one posting and only the first capture
  survived: `GET /jobs?dedupe=true`, `GET /jobs/export?dedupe=true`, the Atom feed
  (always deduplicated), `POST /jobs/match` (dedupe on by default) and the MCP
  `search_jobs` / `match_resume_to_jobs` tools silently dropped the other roles, so a
  C# resume was ranked only against the C++ job (match score 0). Word-final `+`/`#`
  (`C++`, `C#`, `F#`, `A+`) now stay in the key; mirrors still collapse across case,
  punctuation, spacing and legal suffixes, and a `+` between two words
  (`Python+Django`) is still punctuation.
- `JsonLdAdapter`: schema.org `JobPosting` roles that can be done fully remotely are now
  reported as remote even when they also list an office. Google's work-from-home markup
  pairs an office `jobLocation` with `jobLocationType: TELECOMMUTE` ("at the Detroit
  office or from home in the US") and still accepts the older
  `jobLocation.additionalProperty` `TELECOMMUTE` flag, but only TELECOMMUTE postings
  without an office became `Remote`; the rest kept the bare office location, so
  `GET /jobs?remote=true`, the Atom feed and MCP `search_jobs` dropped them,
  `remote=false` returned them, and the CSV `remote` column and feed summary said they
  were on-site. They now become `Remote - <office>`, followed by the remote-eligible
  regions from `applicantLocationRequirements`
  (`Remote - Detroit, MI, US / Michigan, USA / Texas, USA`, or `Remote - USA` without
  an office). Regions alone, with no `jobLocation` and no `jobLocationType` (schema.org's
  example), also mark a role remote. Postings without `TELECOMMUTE` (on-site, hybrid)
  keep their office location.
- Dependencies: bump the transitive `soupsieve` (CSS selectors for `beautifulsoup4`) from 3.0.4 to 4.1 to fix CVE-2026-126190 / GHSA-mmhr-3c5m-f64f, a polynomial-time denial of service in the descendant combinator that affects every release before 4.0.0 and made the `Security Scan` workflow (`pip-audit`) fail on `main`. `[tool.uv] constraint-dependencies` now pins `soupsieve>=4.0` on Python >= 3.11.5 so a future `uv lock` cannot resolve a vulnerable version. soupsieve 4.x requires Python 3.11.5+, so installs on Python 3.11.0-3.11.4 still resolve 2.10 (no fixed release exists there); use Python 3.11.5 or newer. The adapters only run constant `a[href]` selectors, so practical exposure was low.
- Worker: with LLM enrichment enabled, a run can be cancelled while a provider call is
  in flight. The worker awaited each provider call (up to `LLM_TIMEOUT_SECONDS`) inside
  the write transaction it holds from a source's first job to its last, so on SQLite
  every API write waited for the whole source: `POST /runs/{run_id}/cancel` failed with
  HTTP 500 (`database is locked`) after SQLite's 5 s busy timeout, the cancel was lost
  and the run kept calling the provider until it completed. The worker now commits
  before each provider call, so the cancel is accepted at once and the run stops at the
  next job (the job being enriched is kept; no further provider call is made). Each job
  is now inserted before its events, so their sequence numbers are read under the write
  lock and cannot collide with a `run.cancel_requested` committed during the call.
- LLM enrichment on Gemini 4 (`gemini-4-hydrogen`, `gemini-4-carbon`, `gemini-4-argon`)
  no longer sends the 1,024-token `maxOutputTokens` cap. The cap covers thinking and
  reply together, and Google's thinking guide warns that a small cap can end the turn
  with `finishReason: MAX_TOKENS` and empty output while the thinking tokens are still
  billed, so a summary could silently come back empty. Gemini 4 requests now keep
  Google's default output limit and steer cost with `thinkingLevel: LOW` (required on
  Gemini 4). Gemini 3.x requests, including the default `gemini-3.8-flash`, are
  unchanged.
- `LeverAdapter`: remote postings on live Lever boards are now reported as remote.
  Boards render each posting's workplace type (the postings API's `workplaceType`) as
  a `Remote —` / `Hybrid —` / `On-site —` label beside the location rather than in it,
  and the adapter kept only the location, so remote roles such as Spotify's
  `London / Stockholm` (29 of 85 postings on jobs.lever.co/spotify) failed the remote
  rule: `GET /jobs?remote=true` and the Atom feed dropped them, `remote=false`
  returned them, and the CSV `remote` column and the feed summary said they were not
  remote. A `Remote` label is now folded into the location (`Remote - London /
  Stockholm`, `Remote` without one; a location that already says remote is kept).
  `Hybrid` and `On-site` postings stay non-remote and keep their location.
- `POST /runs/{run_id}/cancel`: a cancel sent while a run was ingesting its last source
  no longer leaves the finished run stuck in `cancel_requested`. On SQLite the cancel's
  write waits for the worker's ingestion transaction, and the worker completes the run
  as soon as that transaction commits; the handler then wrote the status it had derived
  from its earlier read, turning the `completed` run into `cancel_requested` (events
  `run.completed`, `run.cancel_requested`) — a non-terminal status the finished worker
  never leaves, so clients polling for a terminal status waited forever. The run is now
  flagged with one conditional `UPDATE` that only matches a run that has not finished,
  and the response is decided on the row as re-read after it: a run that finished
  meanwhile keeps its final status and gets `run.cancel_ignored`, like any finished run.
- API: integers outside SQLite's signed 64-bit `INTEGER` range no longer crash
  requests with `OverflowError` (HTTP 500). `GET /jobs` `offset` and
  `source_config_id` (also on `/jobs/export` and `/jobs/feed.atom`), the `job_id` and
  `source_config_id` path ids and the `POST /runs` `source_config_ids` items are
  bounded (ids `1`–`2^63-1`, `offset` `0`–`2^63-1`) and return `422` instead. Such a
  run was previously accepted with `201` and then failed in the worker. Non-positive
  ids, which can never exist, now also return `422` instead of `404`.
- `LeverAdapter`: on live Lever boards the per-posting Apply button links to the
  posting URL itself and precedes the title anchor, so URL de-duplication kept it and
  every job was titled `Apply`; title anchors now win and the title is the
  `posting-name` heading rather than the whole anchor (which also wraps workplace,
  commitment and location labels).
- `GreenhouseAdapter`: current `job-boards.greenhouse.io` boards render
  `tr.job-post` rows whose anchor holds the title and the location as sibling
  paragraphs; they were parsed as one title (`Director, Support (Bengaluru) Bangalore,
  India`) with no location. Both are now split.
- `GreenhouseAdapter` / `LeverAdapter`: jobs from hosted boards were attributed to
  the ATS host (`company: boards.greenhouse.io`, `jobs.lever.co`); they now carry the
  board token (`gitlab` for `boards.greenhouse.io/gitlab`,
  `job-boards.greenhouse.io/gitlab` or `…/embed/job_board?for=gitlab`; `palantir`
  for `jobs.lever.co/palantir`). Self-hosted career sites keep the host-based value.
- `cross_source_dedup.normalize_title` / `normalize_company`: letters and digits of
  non-Latin scripts are kept (NFKC + case-folding) instead of being stripped, so
  postings such as `エンジニア` at `トヨタ` and at `ソニー` no longer collapse into one
  empty key. ASCII output is unchanged.
- `InProcessWorker`: `POST /runs/{id}/cancel` now stops a run that is already
  `running`. The cancellation check re-reads the run row
  (`populate_existing=True`) instead of trusting the long-lived worker session's
  identity map, which never saw the API's commit, so the run used to ingest every
  remaining job/source and finish as `completed`. The source loop now also exits
  as soon as a source cancels the run, so exactly one `run.cancelled` event is
  written.
- `InProcessWorker`: a cancel committed while the final source is fetching is no
  longer lost when that fetch returns no jobs or raises `SourceAdapterError`
  (neither path reaches the per-job check). The worker now re-checks the
  persisted cancellation flag right after resolving sources and after every
  source, so a cancel committed during source resolution also skips the first
  fetch (or the `run.no_sources` completion) and no run is marked `completed`
  after an acknowledged cancel.
- `TeamtailorAdapter`: mixed-case / Title-Case optional title slugs in
  `/jobs/{jobId}-{Slug}` posting URLs are now accepted.

- `JobviteAdapter`: empty-text posting anchors that expose the role name on the
  `title` attribute are now kept (mirrors iCIMS `_anchor_title`), instead of
  being dropped because only visible anchor text was considered.
- `SmartRecruitersAdapter`: posting hrefs whose optional title slug uses
  mixed/Title Case (e.g. `744000123456789-Senior-Backend-Engineer`) are
  recognised again. The previous `_JOB_ID_PATTERN` required a strictly
  lowercase slug, so `_is_posting_href` silently dropped those openings.
- `JsonLdAdapter`: `jobLocationType` values expressed as IRIs
  (`https://schema.org/Telecommute`) or CURIEs (`schema:Telecommute`) now
  resolve to `location="Remote"` via the same `_type_term` local-term reduction
  already used for `@type`, instead of requiring the exact bare string
  `TELECOMMUTE`.
- `JsonLdAdapter`: a `Place.address` expressed as a (possibly single-element)
  JSON-LD array of `PostalAddress` objects now yields a location string instead
  of being silently dropped. `jobLocation` already handled a list of Places and
  `hiringOrganization` handled a list of orgs, but `_place_to_string` required
  `address` to be a string or dict — leaving `location=None` for otherwise
  complete postings.
- `JsonLdAdapter`: a `hiringOrganization` expressed as a (possibly
  single-element) JSON-LD array now yields its company name instead of being
  silently dropped. `jobLocation` already handled the array form, but
  `hiringOrganization` did not, so a wrapped organization name was lost and the
  company fell back to the host-derived token.
- `JsonLdAdapter`: `JobPosting` blocks whose `@type` is a fully-qualified IRI
  (`https://schema.org/JobPosting`) or a context-prefixed CURIE
  (`schema:JobPosting`) are now recognised. Only the bare `JobPosting` term was
  matched previously, silently dropping every posting emitted with an IRI/CURIE
  type. Type matching now compares the local term after the final `/` or `:`.
- `JsonLdAdapter`: distinct `JobPosting` blocks that omit their own `url` no
  longer collapse into a single candidate. Such postings previously all fell
  back to `base_url` and were discarded after the first by URL deduplication;
  dedup now keys explicit-url postings by URL and url-less postings by title.
- Bumped the `pillow` dev-dependency floor to `>=12.3.0` so the scheduled
  Security Scan (`pip-audit`) no longer fails on the five advisories
  (PYSEC-2026-2253..2257) affecting the previously resolved 12.2.0.
- Docs: 96 source guides (ADP, AI Jobs, AngelList, … ZipRecruiter) embedded a
  1×1-pixel, 34–43-byte placeholder GIF (six did not even decode), so readers saw
  nothing where the guide promised a demo. The same `assets/demo/{slug}-source.gif`
  paths now hold real demos (800–840 × 390–542 px, 13–18 KB): terminal transcripts
  of each adapter's real `fetch_jobs` run over its recorded unit-test fixture
  (`*_SAMPLE_HTML`) served through an `httpx.MockTransport` (no network), showing the
  guide's source config and the normalized jobs it returns (title, company,
  location, remote flag, URL). `scripts/render_source_demos.py` re-renders them
  reproducibly; `tests/unit/test_demo_gifs_real.py` fails if a GIF embedded in
  README/docs is missing, not a GIF, smaller than 200×100 px or under 2 KB, and
  `tests/unit/test_render_source_demos.py` keeps every demo replayable offline.
- Docs: the AngelList, CareerBuilder, Glassdoor, Handshake, Indeed, Monster, Naukri,
  Seek and Totaljobs guides passed `"max_jobs": 50` to `POST /source-configs`, a key the
  API silently drops; they now say the cap is the global `MAX_JOBS_PER_SOURCE`.

### Added
- `BambooHrAdapter` (`source_type: bamboohr`): the package's first structured-JSON
  source adapter, for public BambooHR hosted careers boards
  (`{tenant}.bamboohr.com`). BambooHR careers pages are client-rendered, so the
  adapter reads the tenant's public `/careers/list` JSON endpoint directly and
  maps each opening to `/careers/{id}`. Handles object and string locations plus
  the `isRemote` flag, and skips blank-id rows that would otherwise collapse
  distinct postings under URL dedup. See ADR-085.
- `PersonioAdapter` (`source_type: personio`): a dedicated adapter for public
  Personio careers sites (`{tenant}.jobs.personio.de` / `.com`), the dominant
  ATS across DACH/EU employers. Postings are recognised purely by their terminal
  *singular* `/job/{jobId}` URL shape (an optional hyphenated title slug may
  trail the id), so the plural `/jobs` list page, the `/job/{jobId}/apply`
  application step, and navigation links are ignored and the numeric posting id
  is captured as the `external_id`. See ADR-084.
- `TeamtailorAdapter` (`source_type: teamtailor`): a dedicated adapter for public
  Teamtailor careers sites (`{company}.teamtailor.com`). Postings are recognised
  purely by their terminal `/jobs/{jobId}-{slug}` URL shape (also matched under a
  custom-domain `/careers` prefix), so the jobs list page, application forms, and
  navigation links are ignored and the numeric posting id is captured as the
  `external_id`. See ADR-083.
- `SmartRecruitersAdapter` (`source_type: smartrecruiters`): a dedicated adapter
  for public SmartRecruiters careers sites (`jobs.smartrecruiters.com/{company}`).
  Postings are recognised purely by their `/{company}/{jobId}-{slug}` URL shape,
  so careers-site navigation and legal links are ignored and the numeric posting
  id is captured as the `external_id`. See ADR-082.
- `RecruiteeAdapter` (`source_type: recruitee`): a dedicated adapter for public
  Recruitee careers sites (`{company}.recruitee.com`). Postings are recognised
  purely by their `/o/{slug}` URL shape, so careers-site navigation and legal
  links are ignored and the posting slug is captured as the `external_id`.
  See ADR-081.
- `WorkableAdapter` (`source_type: workable`): a dedicated adapter for public
  Workable job boards (`apply.workable.com/{company}`). Postings are recognised
  purely by their `/{company}/j/{shortcode}` URL shape, so board navigation and
  legal links are ignored and the posting shortcode is captured as the
  `external_id`. See ADR-080.
- `AshbyAdapter` (`source_type: ashby`): a dedicated adapter for public Ashby
  job boards (`jobs.ashbyhq.com/{org}`). Postings are recognised purely by their
  `/{org}/{uuid}` URL shape, so board navigation and legal links are ignored and
  the posting UUID is captured as the `external_id`. See ADR-079.
- `JsonLdAdapter` (`source_type: jsonld`): a vendor-neutral source adapter that
  extracts `schema.org/JobPosting` structured data from embedded JSON-LD, so any
  board publishing Google-Jobs data (SmartRecruiters, Workable, custom career
  sites) is supported without a bespoke scraper. See ADR-078.

### Fixed
- Posting location resolution misread a `relocation` badge as the posting's
  location. The shared lookup selected any element whose `class` merely
  *contained* the substring `location` (`[class*=location]`), so a posting
  advertising relocation assistance surfaced that text as its location even when
  no real location element was present. Location is now resolved only from a
  `class` token that *is* `location` (optionally hyphen/underscore-delimited,
  e.g. `job-location`), via a shared `find_location_text` helper reused by the
  Ashby, Workable, Recruitee, SmartRecruiters, and Teamtailor adapters.
- `LeverAdapter` fallback anchor matching (used when the primary `div.posting`
  selector is absent, e.g. alternative or client-rendered board markup) searched
  for a `/jobs/` path segment that real Lever posting URLs
  (`jobs.lever.co/{company}/{uuid}`) never contain, so every posting was silently
  dropped. The fallback now recognises the true trailing-UUID posting shape while
  still accepting a whole `jobs` path segment used by some embedded board variants.
- `GreenhouseAdapter` fallback anchor matching accepted any href containing the
  bare substring `/job`, so careers navigation links such as `/job_alerts` or
  `/jobseekers/faq` surfaced as phantom job candidates on boards that omit
  `.opening` containers. Matching now requires a whole `jobs` path segment (or a
  `gh_jid` query parameter), keeping only genuine postings.
- `JsonLdAdapter` left the location unset for remote-only postings that expressed
  `jobLocationType` as a single-element list (`["TELECOMMUTE"]`) rather than the
  bare string. JSON-LD permits any property to be an array, so both forms are
  now recognised and resolve to `Remote`.
- LLM enrichment silently dropped summaries when an OpenAI-compatible gateway
  (LiteLLM, vLLM, OpenRouter) returned `choices[0].message.content` as a list of
  structured content parts (`[{"type": "text", "text": ...}]`) instead of a bare
  string. The normalizer now extracts and joins the `text` of each part.
- Greenhouse adapter collapsed word boundaries when a title or location
  contained nested inline markup (e.g. `Senior <span>Backend</span> Engineer`
  became `SeniorBackendEngineer`); text is now joined with a space, matching the
  Lever adapter.

## [v0.4.12] — 2025-09-12

### Added
- Extended crawler module with improved error handling
- Added structured logging for application operations
- New unit tests covering edge cases in workflow pipeline

### Changed
- Refactored retry logic to use exponential backoff with jitter
- Improved type annotations across core modules
- Updated dependency pins to latest stable versions

### Fixed
- Resolved race condition in async crawler handler
- Fixed incorrect application timeout calculation

## [v0.1.0] — 2025-08-22

### Added
- Initial project scaffold with job search automation core
- Basic autoapply_agent implementation
- README and setup documentation
