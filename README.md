# Agentic Career Search

Discover jobs on public career boards, rank them against a search, then compare the
shortlist with your skills. Each stored job has a score and a rationale you can inspect.
The worker finds and explains postings; it doesn't apply to them.

![Offline replay: Python Backend Engineer leads the search, Platform Engineer leads the skill match, and eight events record the run.](assets/demo/offline-discovery.gif)

[Read the terminal transcript](docs/guides/OFFLINE_DISCOVERY_DEMO_TRANSCRIPT.txt)

## Installation

With Python 3.11+ and [uv](https://github.com/astral-sh/uv#installation), install the locked dependencies:

```bash
git clone https://github.com/Francis1998/agentic-career-search.git
cd agentic-career-search
uv sync --frozen
```

## Usage

Run this from the checkout. After installation, it needs no Internet access, API keys,
`.env` file or running service:

```bash
uv run --offline --frozen python scripts/demo_discovery.py
```

The demo serves a [three-posting fixture](examples/discovery/board.html) on loopback.
It registers the source, queues a run and lets the real JSON-LD adapter and worker
discover the jobs. No scores are seeded. It then calls `POST /jobs/match` on that run.

## Output

- **Search:** `remote python backend engineer`
- **Synthetic skills:** `Python, Kubernetes and platform engineering.`

| Job | Search rank · score · tier | Skill rank · coverage |
|---|---|---|
| Python Backend Engineer | **1** · 0.8739 · high | 2 · 1 of 2 |
| Platform Engineer (Kubernetes) | 2 · 0.7212 · medium | **1** · 2 of 2 |
| Payroll Analyst (Excel) | 3 · 0.5172 · low | 3 · 0 of 1 |

The backend posting matches all four search terms, but the profile covers only Python,
not backend development. The platform posting matches fewer search terms yet both its
skills are present. Neither ranking predicts a hiring outcome.

### Inspect the trace

Open the `trace.json` path printed by the command. In `events`, decision **6** names
`https://careers.example/jobs/python-api`. Match that URL to `jobs[0].url` and read the rationale:

> Matched query terms: backend, engineer, python, remote.

Event **7** records `jobs_inserted: 3`; event **8** is `run.completed`. The `match.jobs`
array holds the second ranking and its explanations. Each replay writes its own SQLite
database beside the trace. The [walkthrough](docs/guides/PORTFOLIO_WALKTHROUGH.md#replay-the-offline-shortlist)
shows how to reopen it and query the same events over HTTP.

## Go further

| To… | Start here |
|---|---|
| Discover from a permitted public board | [Service quickstart](QUICKSTART.md) · [Supported sources](docs/SUPPORTED_SOURCES.md) |
| Filter saved jobs, export CSV/JSONL or subscribe to an Atom feed | [Search and export guide, with a separate seeded demo](docs/guides/JOB_SEARCH_EXPORT_GUIDE.md#quickstart-seeded-local-database) |
| Understand a decision or a skill gap | [Run lifecycle and architecture](ARCHITECTURE.md) · [Resume matching](docs/guides/RESUME_JOB_MATCH_GUIDE.md) |
| See which applications led to interviews, or record the next round | [Application analytics](docs/guides/APPLICATION_ANALYTICS_GUIDE.md) · [Interview rounds and contacts](docs/guides/INTERVIEWS_AND_CONTACTS_GUIDE.md) |
| Schedule discovery or query your records from an assistant | [HTTP API](docs/API.md) · [Read-only MCP server](docs/guides/MCP_SERVER_GUIDE.md) |
| Configure optional model summaries or operate the service | [Configuration](CONFIGURATION.md) · [Safety boundaries](SAFETY.md) · [Deployment](docs/DEPLOYMENT.md) |

[More demos and use cases](docs/USE_CASE_CATALOG.md) ·
[Contributing and CI checks](CONTRIBUTING.md#running-the-checks-ci-runs) ·
[Troubleshooting](docs/TROUBLESHOOTING.md) · [Changelog](CHANGELOG.md)

MIT © [Francis1998](https://github.com/Francis1998)
