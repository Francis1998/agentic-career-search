# College529MatchGapAdvisor Guide

![College529MatchGapAdvisor](../../assets/demo/college-529-match-gap-advisor.gif)

Offline HITL advisor for `offered_days` vs `needed_days` coverage bands.
Gap vs Fidelity/Vanguard/Schwab employer 529 match planners. Distinct from `StudentLoanRepaymentGapAdvisor` / `TuitionReimbursementGapAdvisor`.

Optional polish via **GPT-6.2 Astra / Claude Opus 5.5 / Gemini 4 Carbon / Kimi K3.1 Pro**.

## Usage

```python
from autoapply_agent.services.college_529_match_gap import College529MatchGapAdvisor

report = College529MatchGapAdvisor().advise(
    offered_days=50.0,
    needed_days=100.0,
)
assert report.requires_human_review is True
assert report.auto_approve is False
print(report.coverage_band)
```

## Safety

Advisory only. No network I/O. Never auto-approves. Humans decide.
