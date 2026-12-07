# JD Culture Signal Extractor Guide

![JD culture signal extractor HITL flow](../../assets/demo/jd-culture-signal-extractor.gif)

Extract deterministic, offline **culture signals** from JD text (pace, on-call,
collaboration, meeting load, autonomy, work-life cues). Never auto-applies.
Closes the gap vs Teal and large job-board insight panels locked in proprietary UIs.

Optional later polish via **GPT-6.2 Astra / Claude Opus 5.5 / Gemini 4 Carbon / Kimi K3.1 Pro**.
Extraction itself stays deterministic.

Distinct from `LocationRemoteFitScorer` and `CompanyResearchBriefService`.

## Usage

```python
from autoapply_agent.services.jd_culture_signals import JdCultureSignalExtractor

report = JdCultureSignalExtractor().extract(
    company="Acme",
    role="Backend Engineer",
    jd_text="Fast-paced team with on-call and cross-functional collaboration.",
)
assert report.requires_human_review is True
assert report.auto_apply is False
print(report.signals)
```

## Safety

Always `requires_human_review=True` and `auto_apply=False`. No HTTP. Humans
decide whether to apply. See `SAFETY.md`.
