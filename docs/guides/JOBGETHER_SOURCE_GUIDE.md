# Jobgether Source Guide

![Jobgether discovery flow](../../assets/demo/jobgether-source.gif)

Use this guide when wiring a public Jobgether careers board into
**agentic-career-search**. Discovery is deterministic HTML URL-shape matching;
enrichment with GPT-6.2 Astra / Claude Opus 5.5 / Gemini 4 Carbon / Kimi K3.1 Pro is optional
and runs after candidates are collected.

## Why Jobgether

Jobgether is a remote-friendly hiring board gap; this adapter adds deterministic HTML discovery under ADR-077.

## Usage

```bash
curl -X POST localhost:8000/source-configs \
  -H 'content-type: application/json' \
  -d '{
    "name": "jobgether-jobs",
    "source_type": "jobgether",
    "base_url": "https://jobgether.com/jobs"
  }'
```

## URL shapes

| Shape | Example |
|---|---|
| Roles | `/roles/48291` |
| Openings | `/openings/55902` |
| Positions | `/positions/61033` |
| Jobs | `/jobs/72044` |
| Job | `/job/83055` |

Board index pages, apply/login steps, about/index links, and navigation links
are ignored.

## Safety

- Public HTML only — no authenticated APIs or credential storage.
- Apply/login/signin/about/index paths are excluded from discovery.
- Optional LLM enrichment is bounded by the shared safety policy.
