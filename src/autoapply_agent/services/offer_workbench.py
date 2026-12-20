"""Deterministic multi-year offer evaluation, weighted ranking, and Markdown/CSV export.

Inspired by Levels.fyi, Teal, and Huntr offer comparison workflows. Pure local
arithmetic with zero network calls; advisory only (never auto-accepts or contacts
employers).
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from decimal import Decimal
from itertools import accumulate

from autoapply_agent.schemas.offers import (
    EvaluatedOffer,
    OfferCompareRequest,
    OfferCompareResponse,
    OfferInput,
    YearlyCompensation,
    work_mode_score,
)
from autoapply_agent.services.job_export import neutralize_csv_cell

ADVISORY_NOTE = (
    "Advisory comparison only: verify vesting cliffs, bonus targets, tax withholding, "
    "and equity valuation against the official written offer letter."
)


@dataclass(frozen=True, slots=True)
class _StagedOffer:
    offer: OfferInput
    yearly: list[YearlyCompensation]
    year1_tc: float
    avg_4yr: float
    col_4yr: float
    comp_metric: float
    cash_y1: float
    eq_share: float
    flags: list[str]


def _cents(amount: float) -> int:
    return round(Decimal(str(amount)) * 100)


def _yearly_breakdown(offer: OfferInput) -> list[YearlyCompensation]:
    base = _cents(offer.base_salary)
    benefits = _cents(offer.benefits_annual)
    # Salary times percentage points gives bonus cents before either amount is rounded.
    bonus = (
        round(Decimal(str(offer.base_salary)) * Decimal(str(offer.annual_bonus_percent)))
        if offer.annual_bonus_percent > 0.0
        else _cents(offer.annual_bonus_amount)
    )
    grant = _cents(offer.equity_total_grant)
    cumulative_weights = list(accumulate(Decimal(str(pct)) for pct in offer.vesting_schedule))
    vested = 0
    rows: list[YearlyCompensation] = []
    for idx, weight in enumerate(cumulative_weights, start=1):
        signing = _cents(offer.signing_bonus) if idx == 1 else 0
        # Round cumulative targets so accepted schedules near 100% vest exactly the grant.
        target = round(grant * weight / cumulative_weights[-1])
        equity = target - vested
        vested = target
        total = base + bonus + signing + equity + benefits
        rows.append(
            YearlyCompensation(
                year=idx,
                base=base / 100,
                bonus=bonus / 100,
                signing_bonus=signing / 100,
                equity=equity / 100,
                benefits=benefits / 100,
                total=total / 100,
            )
        )
    return rows


def _risk_flags(offer: OfferInput, equity_share_pct: float) -> list[str]:
    flags: list[str] = []
    if offer.equity_total_grant > 0.0 and offer.vesting_schedule[0] < 15.0:
        flags.append(
            f"back_loaded_vesting: only {offer.vesting_schedule[0]:g}% of equity vests in Year 1"
        )
    if equity_share_pct >= 45.0:
        flags.append(f"high_equity_concentration: {equity_share_pct:.1f}% of 4yr TC is equity")
    if offer.deadline_days is not None and offer.deadline_days <= 5:
        flags.append(f"urgent_deadline: offer expires in {offer.deadline_days} day(s)")
    if offer.signing_bonus >= 0.15 * offer.base_salary:
        flags.append("high_signing_bonus: confirm repayment/clawback window")
    return flags


def _normalize(value: float, low: float, high: float) -> float:
    if high <= low:
        return 1.0
    return (value - low) / (high - low)


def evaluate_and_compare_offers(request: OfferCompareRequest) -> OfferCompareResponse:
    """Evaluate 4-year total comp, COL adjustment, risk flags, and weighted rankings."""
    currency = request.offers[0].currency
    weights = request.weights
    w_sum = (
        weights.comp_weight + weights.cash_weight + weights.pto_weight + weights.work_mode_weight
    )
    w_comp = weights.comp_weight / w_sum
    w_cash = weights.cash_weight / w_sum
    w_pto = weights.pto_weight / w_sum
    w_mode = weights.work_mode_weight / w_sum

    staged: list[_StagedOffer] = []
    for offer in request.offers:
        yearly = _yearly_breakdown(offer)
        total_cents = sum(_cents(y.total) for y in yearly)
        avg_4yr = round(Decimal(total_cents) / 4) / 100
        col_4yr = round(avg_4yr * (100.0 / offer.cost_of_living_index), 2)
        year1_tc = yearly[0].total
        cash_y1 = round(yearly[0].base + yearly[0].signing_bonus, 2)
        eq_share = (
            round(_cents(offer.equity_total_grant) / total_cents * 100, 2) if total_cents else 0.0
        )
        staged.append(
            _StagedOffer(
                offer=offer,
                yearly=yearly,
                year1_tc=year1_tc,
                avg_4yr=avg_4yr,
                col_4yr=col_4yr,
                comp_metric=col_4yr if request.use_col_adjustment else avg_4yr,
                cash_y1=cash_y1,
                eq_share=eq_share,
                flags=_risk_flags(offer, eq_share),
            )
        )

    comp_vals = [item.comp_metric for item in staged]
    cash_vals = [item.cash_y1 for item in staged]
    pto_vals = [float(item.offer.pto_days) for item in staged]
    mode_vals = [work_mode_score(item.offer.work_mode) for item in staged]

    c_lo, c_hi = min(comp_vals), max(comp_vals)
    cash_lo, cash_hi = min(cash_vals), max(cash_vals)
    p_lo, p_hi = min(pto_vals), max(pto_vals)
    m_lo, m_hi = min(mode_vals), max(mode_vals)

    scored: list[tuple[float, _StagedOffer]] = []
    for item in staged:
        score = (
            w_comp * _normalize(item.comp_metric, c_lo, c_hi)
            + w_cash * _normalize(item.cash_y1, cash_lo, cash_hi)
            + w_pto * _normalize(float(item.offer.pto_days), p_lo, p_hi)
            + w_mode * _normalize(work_mode_score(item.offer.work_mode), m_lo, m_hi)
        )
        scored.append((round(score * 100.0, 2), item))

    scored.sort(key=lambda pair: (-pair[0], -pair[1].comp_metric, pair[1].offer.offer_id))

    leader_4yr = scored[0][1].avg_4yr
    baseline_4yr: float | None = None
    if request.baseline_offer_id is not None:
        for _, item in scored:
            if item.offer.offer_id == request.baseline_offer_id:
                baseline_4yr = item.avg_4yr
                break

    ranked: list[EvaluatedOffer] = []
    for rank_idx, (score, item) in enumerate(scored, start=1):
        offer_obj = item.offer
        ranked.append(
            EvaluatedOffer(
                rank=rank_idx,
                offer_id=offer_obj.offer_id,
                company=offer_obj.company,
                role=offer_obj.role,
                currency=offer_obj.currency,
                work_mode=offer_obj.work_mode,
                location=offer_obj.location,
                pto_days=offer_obj.pto_days,
                cost_of_living_index=offer_obj.cost_of_living_index,
                deadline_days=offer_obj.deadline_days,
                yearly=item.yearly,
                year1_tc=item.year1_tc,
                annualized_4yr_tc=item.avg_4yr,
                col_adjusted_4yr_tc=item.col_4yr,
                guaranteed_cash_y1=item.cash_y1,
                equity_share_percent=item.eq_share,
                composite_score=score,
                delta_vs_baseline_4yr=(
                    round(item.avg_4yr - baseline_4yr, 2) if baseline_4yr is not None else None
                ),
                delta_vs_leader_4yr=round(item.avg_4yr - leader_4yr, 2),
                risk_flags=item.flags,
            )
        )

    return OfferCompareResponse(
        currency=currency,
        use_col_adjustment=request.use_col_adjustment,
        baseline_offer_id=request.baseline_offer_id,
        leader_offer_id=ranked[0].offer_id,
        ranked_offers=ranked,
        advisory_note=ADVISORY_NOTE,
    )


def render_offers_markdown(comparison: OfferCompareResponse) -> str:
    """Render a side-by-side Markdown offer comparison table."""
    cur = comparison.currency
    lines = [
        "# Side-by-Side Offer Comparison",
        "",
        f"- Leader: `{comparison.leader_offer_id}` ({cur})",
        f"- COL adjustment active: `{comparison.use_col_adjustment}`",
        "",
        (
            "| Rank | Company | Role | Mode | Y1 TC | 4-Yr Avg TC | COL-Adj 4-Yr "
            "| Y1 Cash | Equity % | Score | Risks |"
        ),
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for item in comparison.ranked_offers:
        risks = "; ".join(item.risk_flags) if item.risk_flags else "None"
        lines.append(
            f"| #{item.rank} | {item.company.replace('|', '/')} | {item.role.replace('|', '/')} "
            f"| {item.work_mode} | {cur} {item.year1_tc:,.0f} "
            f"| {cur} {item.annualized_4yr_tc:,.0f} | {cur} {item.col_adjusted_4yr_tc:,.0f} "
            f"| {cur} {item.guaranteed_cash_y1:,.0f} "
            f"| {item.equity_share_percent:.1f}% | {item.composite_score:.1f} | {risks} |"
        )
    lines.extend(["", f"> {comparison.advisory_note}", ""])
    return "\n".join(lines)


def render_offers_csv(comparison: OfferCompareResponse) -> str:
    """Render an OWASP-safe CSV comparison table."""
    buf = io.StringIO()
    writer = csv.writer(buf, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
    writer.writerow(
        [
            "rank",
            "offer_id",
            "company",
            "role",
            "currency",
            "work_mode",
            "location",
            "pto_days",
            "col_index",
            "year1_tc",
            "annualized_4yr_tc",
            "col_adjusted_4yr_tc",
            "guaranteed_cash_y1",
            "equity_share_percent",
            "composite_score",
            "delta_vs_leader_4yr",
            "risk_flags",
        ]
    )
    for item in comparison.ranked_offers:
        writer.writerow(
            [
                str(item.rank),
                neutralize_csv_cell(item.offer_id),
                neutralize_csv_cell(item.company),
                neutralize_csv_cell(item.role),
                item.currency,
                item.work_mode,
                neutralize_csv_cell(item.location),
                str(item.pto_days),
                f"{item.cost_of_living_index:.1f}",
                f"{item.year1_tc:.2f}",
                f"{item.annualized_4yr_tc:.2f}",
                f"{item.col_adjusted_4yr_tc:.2f}",
                f"{item.guaranteed_cash_y1:.2f}",
                f"{item.equity_share_percent:.2f}",
                f"{item.composite_score:.2f}",
                f"{item.delta_vs_leader_4yr:.2f}",
                neutralize_csv_cell("; ".join(item.risk_flags)),
            ]
        )
    return buf.getvalue()
