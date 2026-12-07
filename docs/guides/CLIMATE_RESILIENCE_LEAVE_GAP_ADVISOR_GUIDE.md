# ClimateResilienceLeaveGapAdvisor Guide

![ClimateResilienceLeaveGapAdvisor](../../assets/demo/climate-resilience-leave-gap-advisor.gif)

Offline HITL helper for `offered_days` bands.
Gap vs Rippling/Workday/BambooHR climate-resilience leave planners. Distinct from `DisasterReliefLeaveGapAdvisor` / `CaregiverRespiteGapAdvisor`.

Optional polish via **GPT-6.2 Astra / Claude Opus 5.5 / Gemini 4 Carbon / Kimi K3.1 Pro**.

## Usage

```python
from autoapply_agent.services.climate_resilience_leave_gap import ClimateResilienceLeaveGapAdvisor

report = ClimateResilienceLeaveGapAdvisor().advise(
    offered_days=50.0,
    needed_days=100.0,
)
assert report.requires_human_review is True
assert report.auto_approve is False
print(report.coverage_band)
```

## Safety

Advisory only. No network I/O. Never auto-acts. Humans decide.
