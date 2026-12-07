# HireVue Source Guide

![HireVue discovery flow](../../assets/demo/hirevue-source.gif)

Use this guide when wiring a public HireVue careers board into
**agentic-career-search**. Discovery is deterministic HTML URL-shape matching;
enrichment with GPT-6.2 Astra / Claude Opus 5.5 / Gemini 4 Carbon / Kimi K3.1 Pro is optional
and runs after candidates are collected.

## Why HireVue

HireVue provides hiring and recruiting experiences used by employers to
publish public careers pages. Boards commonly expose each job as an anchor
under the detail paths below. The adapter fills public HTML discovery gaps
left by broad tools such as JobSpy and Greenhouse-style board clients.

## Usage

```bash
curl -X POST localhost:8000/source-configs \
  -H 'content-type: application/json' \
  -d '{
    "name": "acme-hirevue",
    "source_type": "hirevue",
    "base_url": "https://acme.hirevue.com/jobs/"
  }'
```

## URL shapes

| Shape | Example |
|---|---|
| Jobs | `/jobs/48291` |
| Job | `/job/55902` |
| Careers | `/careers/61033` |
| Careers job | `/careers/job/72044` |
| Requisition | `/requisition/83055` |

Board index pages, apply/login steps, and navigation links are ignored.

## Safety

- Public HTML only — no authenticated HireVue APIs.
- Deterministic URL-shape matching (ADR-077); optional LLM enrichment is
  separate and must not invent postings.
