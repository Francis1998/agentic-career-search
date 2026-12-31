# SAFETY

## Scope and Safety Boundaries

- Discovery is intended for public career pages and board APIs. Source URLs are
  supplied by the operator, not checked against a public-site allowlist; restrict
  who can configure your API. The [offline demo](docs/guides/PORTFOLIO_WALKTHROUGH.md#replay-the-offline-shortlist)
  fetches a synthetic page on loopback and doesn't open any posting links.
- No login, account handling, CAPTCHA bypass, or anti-bot evasion is implemented.
- No browser credential automation is included.
- No hidden background submission behavior is implemented.
- The background worker processes runs queued by `POST /runs` or by user-created
  schedules (`/schedules`). Each run fetches and scores postings. A high tier and the
  suggestions in `plan_steps` do not apply to a job, fill a form or contact anyone.

## Operational Controls

- Adapter requests use explicit timeouts.
- Source-level and run-level failures are persisted as events.
- Runs support cancellation and surface cancellation events.
- Per-source result volume is bounded by configuration (`MAX_JOBS_PER_SOURCE`).
- Scheduled discovery is rate-limited by design: no schedule fires more often than every 15
  minutes (interval floor, and cron expressions that could fire closer together are
  rejected), at most one run per schedule is active at a time (`skip` / `buffer_one`),
  fires missed during downtime are coalesced into one run instead of a catch-up burst, and
  optional jitter (≤ 600 s) spreads schedules apart. Every fire, skip and pause is recorded
  in the schedule's append-only history.
- The MCP server (`career-search-mcp`) is read-only: its tools search and explain stored
  jobs, runs and schedules but cannot start or cancel runs, create, pause or trigger
  schedules, schedule interviews, edit or message contacts, edit sources or apply; SQLite
  connections
  run `PRAGMA query_only`, and logs/audit records never contain tool arguments or results.
- Resume matching (`POST /jobs/match`, MCP `match_resume_to_jobs`) is bounded: request
  bodies are capped at 1 MiB while they stream in (`413`), `resume_text` at 50,000
  characters, results at `limit` ≤ 500 (MCP 50), and 20,000 characters of each posting are
  scanned.
- Skill demand (`GET /jobs/skills`, `POST /jobs/skills/gap`) reads at most the newest 5,000
  matching jobs per request and reports when more matched. The gap has the body and resume
  limits of resume matching.

## Data Handling

- Persisted data includes fetched posting metadata and deterministic scoring/planning outputs.
- Optional LLM enrichment sends the query, posting title/company/location and
  deterministic rationale to the selected provider; avoid sensitive data in queries.
  It is off by default. The separate alert helper can send posting details to a
  configured webhook if an integration calls it; the standard worker does not.
- Avoid storing secrets in source configs.
- Use `.env` for local configuration and keep it out of git.
- Resume text sent to `POST /jobs/match`, `POST /jobs/skills/gap` or `match_resume_to_jobs`
  is processed in memory for that request only: it is never written to the database, logs or
  the MCP audit log, and validation errors never echo it. The API logs one line per request with the SHA-256
  digest of the resume and counts; the audit log keeps its keyed argument hash.

## Responsible Use

- Respect career-site terms of service and robots policies.
- Keep request rates conservative to avoid degrading target systems; for public boards
  prefer daily or weekday cron schedules over the 15-minute minimum, since postings rarely
  change that often.
- Treat agent decisions as assistive triage, not automatic truth.
- Manually review high-priority postings before downstream actions.
- Skills-profile fit scores are assistive triage signals, not auto-apply triggers.
- Resume match scores are keyword-coverage evidence for triage, not predictions of hiring
  outcomes; matching never applies, contacts employers or edits the resume.
- Salary-band estimates are assistive triage signals, not offers, market truth, or legal advice.
- Kept descriptions (`raw.description`) are **untrusted text** from public pages. HTML and
  control characters are removed and the length is limited. They are searched for skill
  names and stated pay only: they are not executed, followed, sent to an LLM or used for
  the score.
- Captured pay (`raw.compensation`, `salary_*` columns) is **informational**: it is the
  range the posting states, read deterministically from structured data or description text,
  never estimated or guessed (unknown currency, interval or bounds stay `null`). It is never
  an input to the score, priority tier, decision trace, alerts or any action taken on the
  user's behalf; it only filters, sorts and annotates results when the user asks. Pay
  comparisons stay within one ISO 4217 currency (no conversion), equity, bonus and benefits
  are not added, and the values are not offers or legal advice.
- Application stage tracking is local pipeline state only; it never submits applications or contacts employers.
  The persistent tracker (`/applications`) records decisions the user made: stage moves follow
  one state machine (illegal moves are `409`), the timeline is append-only, MCP access is
  read-only, notes are never logged or written to the follow-up calendar feed, and exports
  reuse the CSV-injection hardening.
- Application analytics (`GET /applications/analytics`, MCP `application_analytics`) only
  read the tracker's history. Every rate carries its sample size, a Wilson 95 % interval and
  a small-sample flag (n < 5), and the report's caveats say that breakdowns describe the
  user's own history rather than causes; nothing is ranked, decided or sent on the strength
  of them. Notes are never included, and the CSV and Markdown renderings neutralize formulas
  and markup in captured text.
- Interview rounds and contacts (`/interviews`, `/contacts`) are local records: nothing books
  a meeting, sends an invitation or messages a contact, and scheduling an interview only
  *suggests* a stage move (`stage_suggestion`) that the user makes. Contacts are personal
  data about third parties: logs carry ids only, the interview calendar feed shows
  interviewer names and titles but never notes, e-mail addresses or phone numbers, links
  must be http(s) without embedded credentials, and the MCP tools `list_interviews` /
  `list_contacts` are read-only. Keep the API on localhost or behind your own proxy.
- Interview-prep briefs are assistive coaching content, not recruiter outreach or scheduling automation.
- Equity vesting/cliff math is assistive triage only — never auto-accepts offers or writes broker orders.
- Interview-round progress tracking is local pipeline state only; it never advances candidates or contacts employers.
- Remote timezone-overlap bands are assistive triage signals, not auto-apply or calendar-write triggers.
