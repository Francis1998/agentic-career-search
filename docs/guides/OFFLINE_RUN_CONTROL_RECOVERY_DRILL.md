# Offline Run Control and Recovery Drill

Practice cancellation and terminal-state recovery with synthetic jobs, an isolated
SQLite database, and local fixtures only. The demo serves its board on loopback;
it explicitly disables the scheduler. The cancellation tests replace the source
adapter with in-memory fixtures and create no schedule records. Neither workflow
contacts job boards or model providers, submits applications, sends messages, or
needs credentials.

## Run the drill

Install the project's locked development dependencies, then run the successful
baseline in a fresh temporary directory:

```bash
uv sync --extra dev --frozen
workdir="$(mktemp -d)"
printf 'Drill artifacts: %s\n' "$workdir"
uv run python scripts/demo_discovery.py --output "$workdir/baseline"
```

The script creates a temporary database and `trace.json`; it refuses to overwrite an
existing output directory. With the checked-in fixtures, expect the event sequence
`run.created → run.started → source.started → agent.decision` (three times)
`→ source.completed → run.completed`, followed by these deterministically scored
synthetic jobs:

```text
0.8739  high    Python Backend Engineer
0.7212  medium  Platform Engineer (Kubernetes)
0.5172  low     Payroll Analyst (Excel)
```

The completed run establishes the normal terminal state before testing recovery.

Now exercise queued cancellation, cancellation during a source fetch or job processing,
and the race where completion wins while a cancellation request is waiting:

```bash
uv run pytest -q \
  tests/integration/test_run_cancel_while_running.py \
  tests/integration/test_run_cancel_completion_race.py \
  tests/integration/test_run_cancel_during_processing.py \
  tests/integration/test_run_lifecycle.py
```

Expected result: `11 passed`. The tests use isolated temporary SQLite databases and
synthetic adapter responses; no external service is contacted.

## Read the outcomes

| Situation | Expected result | Recovery interpretation |
|---|---|---|
| A queued run is cancelled | It becomes `cancelled`; the event log records `run.cancelled` | It was stopped before the worker began |
| A running run accepts cancellation | The API first reports `cancel_requested`; the worker then records `run.cancelled` and finishes as `cancelled` | Keep polling the run and its events until it reaches a terminal state |
| Cancellation arrives during the final fetch | The run still ends as `cancelled`, including when the fetch returns no jobs or fails | A `source.completed` or `source.failed` event can precede `run.cancelled`; neither should be mistaken for run completion |
| Completion wins the race | The run stays `completed`; a late cancellation is ignored and logged as `run.cancel_ignored` | Preserve the completed result; do not retry cancellation |

For a failed assertion, rerun the same isolated tests with `-vv --tb=long` and use the
reported test name and event list to identify which transition diverged. The focused
suite does not mutate an application's configured database. The baseline trace is at
`"$workdir/baseline/trace.json"`; keep it if you need to compare event order, otherwise
remove only the temporary directory printed above when finished:

```bash
rm -r -- "$workdir"
```

## Model and provider status

This drill keeps enrichment disabled, so these model names describe the provider
landscape, not models invoked by the workflow. As checked **2026-12-19 PT**, current
references are [GPT-6.3 Astra](https://developers.openai.com/api/docs/models),
[Claude Opus 5.5 / Fable 5.2](https://platform.claude.com/docs/en/models/overview),
[Gemini 4 Carbon / Neon](https://ai.google.dev/gemini-api/docs/models), and
[Kimi K3.1 Pro](https://platform.kimi.ai/docs/guide/kimi-k3-1-pro-quickstart.md).
The repository wires GPT, Claude, Gemini, and Kimi providers; its defaults and
configuration remain the ones documented in [`.env.example`](../../.env.example) and
the [configuration guide](../CONFIGURATION.md). A model appearing in an upstream
catalog does not by itself establish account access or a repository default.
