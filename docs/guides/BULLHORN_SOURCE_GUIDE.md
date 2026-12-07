# Bullhorn Source Guide

![Bullhorn discovery flow](../../assets/demo/bullhorn-source.gif)

Use this guide when wiring a public Bullhorn careers board into
**agentic-career-search**. Discovery is deterministic HTML URL-shape matching —
enrichment with GPT-6.2 Astra / Claude Opus 5.5 / Gemini 4 Carbon / Kimi K3.1 Pro is optional
and runs after candidates are collected.

## Why Bullhorn

Bullhorn (`*.bullhornstaffing.com`) is a major ATS/HR platform. Public boards
expose each job as an anchor under recognised detail paths. This adapter mirrors
the Softgarden/Factorial URL-shape approach used for other HTML careers sources.

## Register a source

```bash
curl -X POST localhost:8000/source-configs \
  -H 'content-type: application/json' \
  -d '{
    "name": "acme-bullhorn",
    "source_type": "bullhorn",
    "base_url": "https://acme.bullhornstaffing.com"
  }'
```

Any public listing URL for the tenant works. The adapter extracts postings from:

| Shape | Example |
|---|---|
| Jobs | `/jobs/48291` |
| Job | `/Job/48291` |
| Careers | `/careers/48291` |
| Careers/Job | `/careers/job/48291` |
| Position | `/position/48291` |

Board index pages, apply/login steps (`/{id}/apply`, `/login`, `/signin`), and
navigation links are ignored.

## What you get

| Field | Source |
|---|---|
| `title` | Anchor text, else `title` / `aria-label` / `data-job-title` |
| `location` | `data-location` / `data-job-location`, remote flag, or nearest posting-container location text |
| `external_id` | Bare id from recognised detail path |
| `url` | Absolute posting URL |
| `company` | Host-derived token |

## Safety notes

- Public careers pages only — no authenticated Bullhorn APIs.
- Outbound User-Agent comes from settings.
- Parsing stops at `max_jobs`; no unbounded crawl.

See ADR-115 for the design decision.

## Suggested repo metadata

- **Description:** Agentic job-search automation with multi-ATS adapters, decision engine, and GPT-6.2 Astra / Claude Opus 5.5 / Gemini 4 Carbon / Kimi K3.1 Pro enrichment.
- **Topics:** `agentic-ai`, `job-search`, `ats`, `career-automation`, `llm`, `python`, `fastapi`
