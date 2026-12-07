# WellnessStipendRolloverGapAdvisor Guide

![WellnessStipendRolloverGapAdvisor](../../assets/demo/wellness-stipend-rollover-gap-advisor.gif)

Offline helper.
Gap vs Rippling/Lattice/Wellhub wellness stipend year-end rollover planners. Distinct from `WellnessStipendGapAdvisor` / `GymMembershipGapAdvisor`.

Stack: **GPT-6.2 Astra / Claude Opus 5.5 / Gemini 4 Carbon / Kimi K3.1 Pro**.

## Usage

```python
from autoapply_agent.services.wellness_stipend_rollover_gap import (
    WellnessStipendRolloverGapAdvisor,
)

report = WellnessStipendRolloverGapAdvisor().advise(
    offered_usd=50.0,
    needed_usd=100.0,
)
assert report.requires_human_review is True
assert report.auto_approve is False
print(report.coverage_band)
```

## Safety

Advisory only. No network I/O. Never auto-acts. Humans decide.
