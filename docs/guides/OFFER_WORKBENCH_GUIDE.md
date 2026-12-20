# Multi-Year Offer Evaluation & Comparison Workbench Guide

`agentic-career-search` includes a deterministic **Offer Comparison Workbench** (`POST /offers/compare`) inspired by Levels.fyi, Teal, and Huntr — closing the final stage of the job-search funnel once applications reach the `offer` stage.

![Multi-year offer comparison workbench — real terminal session](../../assets/demo/offer-workbench.gif)

*Recorded from a live run of `uv run python scripts/demo_offer_workbench.py` against `POST /offers/compare`.*

## Capabilities

- **Exact 4-Year Vesting Arithmetic**: Supports both even (`[25, 25, 25, 25]`) and back-loaded (`[5, 15, 40, 40]`, `[10, 20, 30, 40]`) equity schedules with per-year cash/bonus/signing/equity/benefits breakdowns.
- **Cost-of-Living (COL) Normalization**: Optional relative COL adjustment (`cost_of_living_index`, baseline `100.0`) so remote vs high-cost metro offers compare apples-to-apples.
- **Configurable Preference Weights**: Tune `comp_weight`, `cash_weight`, `pto_weight`, and `work_mode_weight` (`remote`, `hybrid`, `onsite`) to rank offers by your priorities.
- **Automatic Risk Flags**: Surfaces back-loaded vesting cliffs (`Year 1 < 15%`), high equity concentration (`>= 45%` of 4-year TC), urgent decision deadlines (`<= 5 days`), and large signing bonuses (`>= 15%` of base, remind to verify clawback clauses).
- **Multi-Format Export**: Request `format=json` (default), `format=markdown` (comparison table), or `format=csv` (OWASP CSV-injection hardened).
- **Strict HITL Boundary**: Pure local arithmetic; never auto-accepts offers, contacts employers, or writes to external services.

## How vesting affects a comparison

For a USD 300,000 grant, `[33.333, 33.333, 33.333, 0]` vests USD 100,000 in each
of the first three years and nothing in year four. Applying the percentages
independently would leave USD 3 unaccounted for because they total 99.999%.
The workbench instead divides the grant in proportion to the four weights.

Each year's equity is the change in cumulative vested value, rounded to cents
at each year-end. Percentage bonuses use the original salary before rounding.
Half-cent ties round to the nearest even cent. Annual totals
sum the displayed components, so changing only the vesting dates can change
year-one compensation and cliff warnings, but not the four-year average or score.

## Quickstart

```bash
curl -s -X POST "http://localhost:8000/offers/compare?format=markdown" \
  -H "Content-Type: application/json" \
  -d '{
    "baseline_offer_id": "meridian-hybrid",
    "use_col_adjustment": true,
    "offers": [
      {
        "offer_id": "northstar-remote",
        "company": "Northstar AI",
        "role": "Staff ML Platform Engineer",
        "base_salary": 220000,
        "annual_bonus_percent": 15,
        "signing_bonus": 25000,
        "equity_total_grant": 320000,
        "vesting_schedule": [25, 25, 25, 25],
        "benefits_annual": 18000,
        "pto_days": 25,
        "work_mode": "remote",
        "location": "Remote (US)",
        "cost_of_living_index": 100.0
      },
      {
        "offer_id": "meridian-hybrid",
        "company": "Meridian Cloud",
        "role": "Senior Staff Engineer",
        "base_salary": 205000,
        "annual_bonus_amount": 25000,
        "equity_total_grant": 240000,
        "vesting_schedule": [25, 25, 25, 25],
        "benefits_annual": 15000,
        "pto_days": 20,
        "work_mode": "hybrid",
        "location": "Austin, TX",
        "cost_of_living_index": 108.0
      }
    ]
  }'
```

## Regenerating the Demo GIF

```bash
uv run python scripts/demo_offer_workbench.py
```
