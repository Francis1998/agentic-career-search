# PhantomEquityLiquidityGapAdvisor Guide

![PhantomEquityLiquidityGapAdvisor](../../assets/demo/phantom-equity-liquidity-gap-advisor.gif)

Offline HITL helper for `offered_usd` bands.
Gap vs Carta/Pulley/Shareworks phantom-equity liquidity planners. Distinct from `EsppContributionGapAdvisor` / `IpoLockupReleaseGapAdvisor`.

Optional polish via **GPT-6.2 Astra / Claude Opus 5.5 / Gemini 4 Carbon / Kimi K3.1 Pro**.

## Usage

```python
from autoapply_agent.services.phantom_equity_liquidity_gap import (
    PhantomEquityLiquidityGapAdvisor,
)

report = PhantomEquityLiquidityGapAdvisor().advise(
    offered_usd=50.0,
    needed_usd=100.0,
)
assert report.requires_human_review is True
assert report.auto_approve is False
print(report.coverage_band)
```

## Safety

Advisory only. No network I/O. Never auto-acts. Humans decide.
