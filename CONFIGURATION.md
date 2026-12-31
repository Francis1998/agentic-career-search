# CONFIGURATION

Configuration is environment-variable driven via `pydantic-settings`.

For a key-free run, [replay the offline shortlist](docs/guides/PORTFOLIO_WALKTHROUGH.md#replay-the-offline-shortlist).
It uses a fresh SQLite file, enables the worker, caps its one local board at three
postings and disables schedules, enrichment and alerts explicitly. You don't need to
copy or edit `.env.example` for the demo.

| Variable | Default | Description |
|---|---|---|
| `APP_NAME` | `Agentic Career Search` | Service display name |
| `DATABASE_URL` | `sqlite+aiosqlite:///./autoapply_agent.db` | SQLAlchemy async DB URL (also the default database of `career-search-mcp`) |
| `WORKER_POLL_INTERVAL_SECONDS` | `0.5` | Queue polling interval |
| `HTTP_TIMEOUT_SECONDS` | `12.0` | Adapter HTTP timeout |
| `MAX_JOBS_PER_SOURCE` | `50` | Per-source job cap |
| `HTTP_USER_AGENT` | `agentic-career-search/0.2` | Outbound HTTP user agent |
| `ENABLE_WORKER` | `true` | Start in-process worker on boot |
| `ENABLE_SCHEDULER` | `true` | Start the run scheduler on boot: due [run schedules](docs/guides/RUN_SCHEDULES_GUIDE.md) queue normal runs (claims are exactly-once, so several processes may run it) |
| `SCHEDULER_TICK_SECONDS` | `30` | Pause between scheduler ticks (`0 <` value `≤ 3600`); a fire starts at most this long after its planned time |
| `LLM_ENABLE_ENRICHMENT` | `false` | Enable provider-based LLM decision enrichment |
| `LLM_PROVIDER` | `gemini` | Active LLM provider: `gemini`, `kimi`, `claude`, `gpt` |
| `LLM_TIMEOUT_SECONDS` | `12.0` | LLM API timeout in seconds |
| `GEMINI_API_KEY` | _empty_ | Gemini API key |
| `GEMINI_MODEL` | `gemini-helium` | Gemini model; Gemini 3+ models get `thinkingLevel: LOW`, and Gemini 4 models (`gemini-helium`, `gemini-4-hydrogen`, `gemini-4-neon`, `gemini-4-carbon`) keep Google's default output limit. `gemini-4-argon` is deprecated but still accepted: from 2026-12-15 Google serves it with `gemini-4-carbon` ([model lifecycle](#model-lifecycle-verified-2026-12-06)) |
| `KIMI_API_KEY` | _empty_ | Kimi (Moonshot) API key |
| `KIMI_MODEL` | `kimi-k3.1-pro` | Kimi model; K3 models get `reasoning_effort: low` |
| `KIMI_BASE_URL` | `https://api.moonshot.ai/v1` | Kimi base URL (`https://api.moonshot.cn/v1` for mainland-China accounts) |
| `CLAUDE_API_KEY` | _empty_ | Anthropic Claude API key |
| `CLAUDE_MODEL` | `claude-haiku-5-5` | [Claude models](https://platform.claude.com/docs/en/models/overview) (verified 2026-12-22): `claude-sonnet-5-6`, `claude-opus-5-6` and `claude-fable-5-2` are alternatives. Check [retention requirements](#llm-enrichment-enabled-claude-example) before choosing Opus or Fable. |
| `CLAUDE_EFFORT` | `low` | Claude `output_config.effort` (`low`…`max`); empty omits it |
| `OPENAI_API_KEY` | _empty_ | GPT / OpenAI-compatible API key |
| `OPENAI_MODEL` | `gpt-6-luna` | GPT model name; OpenAI's current flagships are `gpt-6.3-astra` (hardest tasks, verified 2026-12-13) and `gpt-6.2-sol` (everyday work) |
| `OPENAI_REASONING_EFFORT` | `none` | `reasoning_effort` (`none`, `low`…`max`); `temperature` is only sent with `none`; empty omits both. `gpt-6.3-astra`, `gpt-6.2-sol`, `gpt-6.2-astra`, `gpt-6.1-sol` and `gpt-6-astra` always reason: they get `low` instead of `none` or `minimal` |
| `OPENAI_BASE_URL` | `https://api.openai.com/v1` | OpenAI-compatible base URL |
| `PRIORITY_ALERT_WEBHOOK_ENABLED` | `false` | Allow the [webhook helper](docs/guides/PRIORITY_ALERT_WEBHOOK_GUIDE.md) to POST high-tier alerts when explicitly called; the worker does not call it |
| `PRIORITY_ALERT_WEBHOOK_URL` | _empty_ | Slack/Discord/custom webhook URL |
| `PRIORITY_ALERT_WEBHOOK_TIMEOUT_SECONDS` | `5.0` | Webhook HTTP timeout (fail-soft) |

## Recommended Profiles

### Local dev

```env
DATABASE_URL=sqlite+aiosqlite:///./autoapply_agent.db
WORKER_POLL_INTERVAL_SECONDS=0.5
HTTP_TIMEOUT_SECONDS=12.0
MAX_JOBS_PER_SOURCE=50
ENABLE_WORKER=true
ENABLE_SCHEDULER=true
SCHEDULER_TICK_SECONDS=30
```

### CI and deterministic tests

```env
WORKER_POLL_INTERVAL_SECONDS=0.05
HTTP_TIMEOUT_SECONDS=0.5
MAX_JOBS_PER_SOURCE=5
ENABLE_WORKER=true
```

### LLM enrichment enabled (Gemini example)

```env
LLM_ENABLE_ENRICHMENT=true
LLM_PROVIDER=gemini
GEMINI_API_KEY=your_key_here
GEMINI_MODEL=gemini-helium
# GEMINI_MODEL=gemini-3.8-flash    # the default before 2026-12-31; same price as Helium from 2027-01-01
# GEMINI_MODEL=gemini-4-neon       # near-Carbon quality at a lower cost per task; paid tier only
# GEMINI_MODEL=gemini-4-carbon     # strongest reasoning; paid tier only; replaces the deprecated gemini-4-argon
```

### LLM enrichment enabled (Kimi example)

```env
LLM_ENABLE_ENRICHMENT=true
LLM_PROVIDER=kimi
KIMI_API_KEY=your_key_here
KIMI_MODEL=kimi-k3.1-pro
# KIMI_MODEL=kimi-k3.2-flash       # low cost; suits short summaries of many jobs
KIMI_BASE_URL=https://api.moonshot.ai/v1
```

### LLM enrichment enabled (Claude example)

```env
LLM_ENABLE_ENRICHMENT=true
LLM_PROVIDER=claude
CLAUDE_API_KEY=your_key_here
CLAUDE_MODEL=claude-haiku-5-5
# CLAUDE_MODEL=claude-sonnet-5-6  # balance speed and reasoning
# CLAUDE_MODEL=claude-opus-5-6    # check retention below
# CLAUDE_MODEL=claude-fable-5-2   # check retention below
CLAUDE_EFFORT=low
```

Opus 5.6 and Fable 5.2 require 30-day data retention unless your organization
qualifies for zero data retention on that model. Review Anthropic's
[model-specific requirements](https://platform.claude.com/docs/en/manage-claude/api-and-data-retention#model-specific-data-retention-requirements)
before sending job data.

### LLM enrichment enabled (GPT example)

```env
LLM_ENABLE_ENRICHMENT=true
LLM_PROVIDER=gpt
OPENAI_API_KEY=your_key_here
OPENAI_MODEL=gpt-6-luna
# OPENAI_MODEL=gpt-6.2-sol   # OpenAI's everyday model; the effort below is then sent as low
OPENAI_REASONING_EFFORT=none
OPENAI_BASE_URL=https://api.openai.com/v1
```

## Newest models (verified 2026-12-06)

Released after the 2026-11-12 line-up; none of them is a default. The GPT-6.3 Astra and
Gemini Helium rows were added later and carry their own verification date. Values from the
[GPT-6.2 Sol](https://developers.openai.com/api/docs/models/gpt-6.2-sol)
and [GPT-6.2 Astra](https://developers.openai.com/api/docs/models/gpt-6.2-astra) model
pages, OpenAI's [GPT-6.2 migration guide](https://developers.openai.com/api/docs/guides/latest-model?model=gpt-6.2-astra),
and Google's [Gemini Helium](https://aistudio.google.com/docs/whats-new-gemini-helium),
[Gemini 4 Neon](https://aistudio.google.com/docs/models/gemini-4-neon) and
[pricing](https://aistudio.google.com/docs/pricing#gemini-helium) pages.

| Model (release) | Setting | Context / max output | Standard price per 1M tokens | Request shape here |
|---|---|---|---|---|
| GPT-6.2 Sol (2026-11-17) | `OPENAI_MODEL=gpt-6.2-sol` | 1,050,000 (922,000 input) / 128,000 | $2 input, $0.10 cached input, $2.50 cache writes, $10 output | `reasoning_effort: low` for `none` / `minimal`, no `temperature`; supersedes `gpt-6.1-sol` at the same price |
| GPT-6.3 Astra (verified 2026-12-13) | `OPENAI_MODEL=gpt-6.3-astra` | 1,050,000 (922,000 input) / 128,000 | $8 input, $0.40 cached input, $10 cache writes, $40 output | Current OpenAI flagship with persistent reasoning on Responses API; supersedes `gpt-6.2-astra` and `gpt-6-astra` |
| GPT-6.2 Astra (2026-11-17) | `OPENAI_MODEL=gpt-6.2-astra` | 1,050,000 (922,000 input) / 128,000 | $8 input, $0.40 cached input, $10 cache writes, $40 output | Superseded by `gpt-6.3-astra`; still served and accepted |
| Gemini Helium (GA 2026-12-18, verified 2026-12-24) | `GEMINI_MODEL=gemini-helium` | 1,048,576 shared by input, thinking and output / 65,536 per synchronous request | $1.50 input, $7.50 output (including thinking), $0.075 implicit caching | `thinkingLevel: LOW` (Helium defaults to `high`), Google's default output limit, no sampling parameters; succeeds `gemini-4-hydrogen` at the same price |
| Gemini 4 Neon (GA 2026-11-18) | `GEMINI_MODEL=gemini-4-neon` | 1,048,576 shared by input, thinking and output / 65,536 per synchronous request | $3 input, $15 output (including thinking), $0.15 implicit caching | `thinkingLevel: LOW` (Neon defaults to `high`), Google's default output limit, no sampling parameters |
| Kimi K3.2 Flash (December 2026, verified 2026-12-29) | `KIMI_MODEL=kimi-k3.2-flash` | 1,048,576 / 131,072 by default | $0.30 input, $0.006 cached input, $1.20 output (including reasoning) | `reasoning_effort: low` (Flash defaults to `max`), 1,024 output tokens, no sampling parameters |

- GPT-6.2 requests with more than 272K input tokens pay twice the input and cache rates
  and 1.5x the output rate for the whole request; an enrichment prompt is a few hundred
  tokens. Batch costs 50% of Standard; GPT-6.2 does not support Flex processing.
- GPT-6.2 supports Chat Completions, but tool calling requires the Responses API.
  Enrichment sends no tools, so it keeps using Chat Completions.
- Gemini Helium works with free-tier and paid-tier keys. Google documents it as a Gemini 4
  model although its id has no version number, so enrichment sends it the Gemini 4 request.
  It also accepts `minimal` thinking; enrichment uses `LOW`, the lowest level that every
  current Gemini text model accepts. `gemini-4-hydrogen` still works and has no announced
  shutdown date.
- `gemini-helium` is the default since 2026-12-31. The default was `gemini-3.8-flash` while
  it cost half as much. Its introductory price ($0.75 input and $3.75 output per 1M tokens)
  ends on 2026-12-31, and from 2027-01-01 [both cost $1.50 and $7.50](https://aistudio.google.com/docs/pricing).
  Google describes Helium as its model for high-volume work. We have not compared the
  summaries of the two. Set `GEMINI_MODEL=gemini-3.8-flash` to keep the old model, which
  also keeps the 1,024-token output cap: Helium counts thinking and reply together, so its
  requests carry no such cap and one long reply can cost more.
- Gemini 4 Neon sits between Gemini Helium and Gemini 4 Carbon and is paid tier only:
  with a free-tier key, the request fails and enrichment falls back to deterministic-only
  output. Batch and Flex cost $1.50 / $7.50 per 1M tokens, Priority $5.40 / $27.
- Kimi K3.2 Flash ([quickstart](https://platform.kimi.ai/docs/guide/kimi-k3-2-flash-quickstart),
  [pricing](https://platform.kimi.ai/docs/pricing/chat)) is Moonshot's model for
  high-volume, latency-sensitive work. Kimi K3.1 Pro stays the default: Moonshot
  recommends it for complex tasks, and we have not compared their summaries.

## Model lifecycle (verified 2026-12-06)

Deprecated and retired model ids that enrichment users may still have configured, from
Google's [release notes](https://aistudio.google.com/docs/changelog#12-01-2026),
[deprecations](https://aistudio.google.com/docs/deprecations#gemini-4-models) and
[pricing](https://aistudio.google.com/docs/pricing#gemini-4-carbon) pages, Anthropic's
[release notes](https://platform.claude.com/docs/en/release-notes/overview) and
[model deprecations](https://platform.claude.com/docs/en/about-claude/model-deprecations),
and Moonshot's [Kimi K3.1 Pro pricing](https://www.kimi.ai/resources/kimi-k3-1-pro-pricing)
page. None of these ids is an enrichment default: deprecated ids keep working (or are
routed) as shown, retired ids error.

| Model id | Status | What enrichment gets | Set instead |
|---|---|---|---|
| `gemini-4-argon` | Deprecated 2026-12-01 | Argon through 2026-12-14; from 2026-12-15 Google serves every request with `gemini-4-carbon` at Carbon rates (same schema and rate limits) | `gemini-4-carbon` (direct replacement) or `gemini-4-neon` (faster, lower per-turn token spend) |
| `gemini-2.5-pro` | Deprecated; routed since 2026-12-01 | `gemini-3.8-flash` at its rates, but still the pre-Gemini 3 request shape (1,024-token cap, no `thinkingLevel`) | `gemini-3.8-flash` (the default) |
| `gemini-2.5-flash` | Deprecated; routed since 2026-12-01 | `gemini-3.5-flash-lite` at its rates, with the same pre-Gemini 3 shape (`gemini-2.5-flash-lite` is not deprecated) | `gemini-3.5-flash-lite` |
| `claude-sonnet-4-5`, `claude-sonnet-4-5-20250929` | Retired 2026-11-30 | An error, so enrichment falls back to deterministic-only output | `claude-sonnet-5-6` |
| `claude-opus-4-5`, `claude-opus-4-5-20251101` | Deprecated; retiring from the Claude API on 2027-01-22 | Opus 4.5 until then | `claude-opus-5-6` (check [retention](#llm-enrichment-enabled-claude-example)) |
| Kimi K2.6, Kimi K2.7 Code | Retiring at the end of December 2026 | K2 until then (`max_tokens`, no `reasoning_effort`) | `kimi-k3.1-pro` |

- Gemini 4 Carbon (and the deprecated Argon) now costs the Standard $4 input, $20 output
  (including thinking) and $0.20 cached input per 1M tokens: the introductory price
  ended on 2026-11-30.
- Carbon spends more thinking tokens per turn than Argon. Enrichment already follows
  Google's migration advice for Gemini 4 (`thinkingLevel: LOW` for lower latency and no
  small output cap), so after switching only the client timeout may need attention:
  raise `LLM_TIMEOUT_SECONDS` if Carbon requests time out. Carbon is paid tier only.
- Google lists breaking API changes for the deprecated Gemini 2.5 routes; setting the new
  model id also gives those requests the Gemini 3 shape (`thinkingLevel: LOW`).

## MCP server (`career-search-mcp`)

The read-only MCP server adds no environment variables: it reads the same `DATABASE_URL`
(environment or `.env` in its working directory) unless `--database-url` is given.

| Option | Default | Description |
|---|---|---|
| `--database-url` | `DATABASE_URL` | Job database to read; use an absolute SQLite path (`sqlite+aiosqlite:////abs/path/autoapply_agent.db`) because MCP hosts start servers in their own working directory |
| `--audit-log` | off | JSONL file with one record per tool call: tool, HMAC of the arguments, result count, duration (never arguments or results) |
| `--log-level` | `WARNING` | STDERR log level; STDOUT carries protocol messages only |

Client configuration examples: [docs/guides/MCP_SERVER_GUIDE.md](docs/guides/MCP_SERVER_GUIDE.md).

## Notes

- SQLite is local-development friendly and deterministic for this project scope.
- For production-like deployments, use a managed DB and external worker process.
- `DATABASE_URL` can point to a file path for easy portability.
- Keep `HTTP_USER_AGENT` explicit and consistent across environments for easier request attribution.
- `LLM_PROVIDER` selects one summary adapter; there is no multi-provider voting or failover.
  A missing key, HTTP error or unusable reply leaves the deterministic score and plan
  intact, without `raw.llm_enrichment` or an `agent.llm_enrichment` event. The
  [request-shape tests](tests/unit/test_llm_enrichment.py) and
  [response-error tests](tests/unit/test_llm_enrichment_malformed.py) use doubles, not
  provider accounts; model availability and pricing are not checked by the demo or CI.
- Current models reason before answering and count those tokens against the output cap,
  so each call allows 1,024 output tokens at low effort. Gemini 4 requests are the
  exception: Google advises keeping their default output limit and lowering
  `thinkingLevel` instead, because a small cap can end the turn with `MAX_TOKENS` and no
  text while the thinking tokens are still billed. Sampling parameters are only sent
  where the provider accepts them: Kimi K3 fixes `temperature` at `1.0`, Claude 5.5 and
  Fable 5.2 return 400 for custom values, Gemini 3.6+ ignores them, and OpenAI accepts
  `temperature` only with `reasoning_effort: none`.
- GPT-6.2 Sol / Astra, GPT-6.1 Sol and GPT-6 Astra cannot turn reasoning off: their
  reasoning effort starts at `low`, and OpenAI's GPT-6.2 pages say the API rejects
  `none`. Their requests therefore carry `low` instead of `none` or `minimal` (OpenAI's
  GPT-6.2 migration advice) and never `temperature`. The match uses the model id, also
  behind a gateway prefix (`openai/gpt-6.2-sol`); for a deployment alias that hides the
  id, set `OPENAI_REASONING_EFFORT=low` or higher.
- Claude enrichment uses only visible `text` blocks. When the Messages API reports a
  [stop reason](https://platform.claude.com/docs/en/build-with-claude/handling-stop-reasons),
  only `end_turn` is accepted. A truncated or refused reply leaves the deterministic
  result intact, even if the HTTP 200 response contains partial text.
- GPT, Kimi and Gemini replies follow the same rule: only a reply that ends with
  `finish_reason: "stop"` (Gemini: `finishReason: "STOP"`) becomes the summary. A reply
  cut off at the output limit or stopped by a content filter is discarded. A gateway that
  reports no reason at all is still accepted.
- Kimi K2 models are retiring by the end of December 2026 and closed to new users on
  2026-10-31; use a K3 model such as `kimi-k3.1-pro`.
