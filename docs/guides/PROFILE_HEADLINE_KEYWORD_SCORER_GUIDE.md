# Profile Headline Keyword Scorer Guide

![Profile headline keyword scorer HITL flow](../../assets/demo/profile-headline-keyword-scorer.gif)

Score an offline professional profile headline against target role keywords.
Never auto-posts profile updates. Closes the Careerflow / Taplio / premium
profile-headline grader gap.

Optional later polish via **GPT-6.2 Astra / Claude Opus 5.5 / Gemini 4 Carbon / Kimi K3.1 Pro**.

Distinct from `AtsKeywordCoverageScorer` and `SkillsProfileFitScorer`.

## Usage

```python
from autoapply_agent.services.profile_headline import ProfileHeadlineKeywordScorer

report = ProfileHeadlineKeywordScorer().score(
    "Senior Python Engineer | FastAPI | Distributed Systems",
    ["python", "fastapi", "kubernetes", "distributed systems"],
)
assert report.requires_human_review is True
assert report.auto_post is False
print(report.coverage_score, report.missing_keywords)
```

## Safety

Always `requires_human_review=True` and `auto_post=False`. No HTTP. Humans edit
and publish headlines. See `SAFETY.md`.
