# ChildcareSubsidyGapAdvisor Guide

![ChildcareSubsidyGapAdvisor HITL flow](../../assets/demo/childcare-subsidy-gap-advisor.gif)

Offline HITL advisor. Never auto-acts. Closes closed-UI gaps vs Rippling/Gusto/Care.com childcare-subsidy planners (distinct from related advisors).

Optional later polish via **GPT-6.2 Astra / Claude Opus 5.5 / Gemini 4 Carbon / Kimi K3.1 Pro**.

Distinct from `DependentCareFsaGapAdvisor` / `FertilityBenefitGapAdvisor`.

## Usage

```python
from autoapply_agent.services.childcare_subsidy_gap import ChildcareSubsidyGapAdvisor

report = ChildcareSubsidyGapAdvisor().advise(
    offered_subsidy_usd=100.0,
    needed_subsidy_usd=100.0,
)
assert report.auto_enroll is False
print(report.coverage_band)
```

## Safety

Always `requires_human_review=True`. No HTTP. Humans decide. See `SAFETY.md`.
