# CaregiverBackupCareGapAdvisor Guide

![CaregiverBackupCareGapAdvisor](../../assets/demo/caregiver-backup-care-gap-advisor.gif)

Offline HITL advisor for `offered_days` vs `needed_days` coverage bands.
Gap vs BrightHorizons/Care.com/Workplace Options caregiver backup-care planners. Distinct from `AdoptionAssistanceGapAdvisor` / `DisasterReliefLeaveGapAdvisor`.

Optional polish via **GPT-6.2 Astra / Claude Opus 5.5 / Gemini 4 Carbon / Kimi K3.1 Pro**.

## Usage

```python
from autoapply_agent.services.caregiver_backup_care_gap import CaregiverBackupCareGapAdvisor

report = CaregiverBackupCareGapAdvisor().advise(
    offered_days=50.0,
    needed_days=100.0,
)
assert report.requires_human_review is True
assert report.auto_approve is False
print(report.coverage_band)
```

## Safety

Advisory only. No network I/O. Never auto-approves. Humans decide.
