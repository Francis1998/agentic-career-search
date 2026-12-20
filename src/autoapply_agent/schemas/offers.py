"""Request and response schemas for the Multi-Year Offer Comparison Workbench."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, model_validator

WorkMode = Literal["remote", "hybrid", "onsite"]
OfferExportFormat = Literal["json", "markdown", "csv"]

_WORK_MODE_SCORE: dict[WorkMode, float] = {
    "remote": 1.0,
    "hybrid": 0.6,
    "onsite": 0.2,
}


def work_mode_score(mode: WorkMode) -> float:
    """Return normalized flexibility score for a work mode (remote=1.0, hybrid=0.6, onsite=0.2)."""

    return _WORK_MODE_SCORE[mode]


class OfferInput(BaseModel):
    """Structured compensation and terms for one competing job offer."""

    model_config = ConfigDict(extra="forbid")

    offer_id: str = Field(min_length=1, max_length=64)
    company: str = Field(min_length=1, max_length=120)
    role: str = Field(min_length=1, max_length=160)
    currency: str = Field(default="USD", min_length=3, max_length=3, pattern=r"^[A-Z]{3}$")
    base_salary: float = Field(gt=0.0, allow_inf_nan=False)
    annual_bonus_percent: float = Field(default=0.0, ge=0.0, le=200.0, allow_inf_nan=False)
    annual_bonus_amount: float = Field(default=0.0, ge=0.0, allow_inf_nan=False)
    signing_bonus: float = Field(default=0.0, ge=0.0, allow_inf_nan=False)
    equity_total_grant: float = Field(default=0.0, ge=0.0, allow_inf_nan=False)
    vesting_schedule: list[FiniteFloat] = Field(
        default_factory=lambda: [25.0, 25.0, 25.0, 25.0],
        min_length=4,
        max_length=4,
        description="4-year annual equity vesting percentages summing to 100.",
    )
    benefits_annual: float = Field(default=0.0, ge=0.0, allow_inf_nan=False)
    pto_days: int = Field(default=20, ge=0, le=90)
    work_mode: WorkMode = "hybrid"
    location: str = Field(default="Unspecified", min_length=1, max_length=120)
    cost_of_living_index: float = Field(
        default=100.0,
        ge=20.0,
        le=300.0,
        allow_inf_nan=False,
        description="Relative COL index (100 = national baseline; higher = more expensive metro).",
    )
    deadline_days: int | None = Field(default=None, ge=0, le=365)
    application_id: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _validate_vesting_and_bonus(self) -> OfferInput:
        if any(pct < 0.0 for pct in self.vesting_schedule):
            raise ValueError("vesting_schedule entries must be non-negative")
        total = sum(self.vesting_schedule)
        if abs(total - 100.0) > 0.01:
            raise ValueError(f"vesting_schedule must sum to 100%, got {total:.2f}%")
        if self.annual_bonus_percent > 0.0 and self.annual_bonus_amount > 0.0:
            raise ValueError("specify only one of annual_bonus_percent or annual_bonus_amount")
        return self


class OfferWeights(BaseModel):
    """Preference weights used for multi-criteria offer ranking."""

    model_config = ConfigDict(extra="forbid")

    comp_weight: float = Field(default=0.45, ge=0.0, allow_inf_nan=False)
    cash_weight: float = Field(default=0.25, ge=0.0, allow_inf_nan=False)
    pto_weight: float = Field(default=0.10, ge=0.0, allow_inf_nan=False)
    work_mode_weight: float = Field(default=0.20, ge=0.0, allow_inf_nan=False)

    @model_validator(mode="after")
    def _positive_total(self) -> OfferWeights:
        if (self.comp_weight + self.cash_weight + self.pto_weight + self.work_mode_weight) <= 0.0:
            raise ValueError("at least one preference weight must be > 0")
        return self


class OfferCompareRequest(BaseModel):
    """Input payload for ``POST /offers/compare``."""

    model_config = ConfigDict(extra="forbid")

    offers: list[OfferInput] = Field(min_length=2, max_length=20)
    weights: OfferWeights = Field(default_factory=OfferWeights)
    baseline_offer_id: str | None = None
    use_col_adjustment: bool = True

    @model_validator(mode="after")
    def _unique_ids_and_currency(self) -> OfferCompareRequest:
        ids = [offer.offer_id for offer in self.offers]
        if len(ids) != len(set(ids)):
            raise ValueError("offer_id values must be unique")
        currencies = {offer.currency for offer in self.offers}
        if len(currencies) > 1:
            joined = ", ".join(sorted(currencies))
            raise ValueError(f"offers must share one currency for comparison; got {joined}")
        if self.baseline_offer_id is not None and self.baseline_offer_id not in ids:
            raise ValueError(f"baseline_offer_id {self.baseline_offer_id!r} not found in offers")
        return self


class YearlyCompensation(BaseModel):
    """Cash, equity, and total compensation breakdown for one year."""

    year: int
    base: float
    bonus: float
    signing_bonus: float
    equity: float
    benefits: float
    total: float


class EvaluatedOffer(BaseModel):
    """Deterministic multi-year compensation breakdown, score, deltas, and risk flags."""

    rank: int
    offer_id: str
    company: str
    role: str
    currency: str
    work_mode: WorkMode
    location: str
    pto_days: int
    cost_of_living_index: float
    deadline_days: int | None
    yearly: list[YearlyCompensation]
    year1_tc: float
    annualized_4yr_tc: float
    col_adjusted_4yr_tc: float
    guaranteed_cash_y1: float
    equity_share_percent: float
    composite_score: float
    delta_vs_baseline_4yr: float | None = None
    delta_vs_leader_4yr: float
    risk_flags: list[str] = Field(default_factory=list)


class OfferCompareResponse(BaseModel):
    """Complete ranked comparison across competing offers."""

    currency: str
    use_col_adjustment: bool
    baseline_offer_id: str | None
    leader_offer_id: str
    ranked_offers: list[EvaluatedOffer]
    advisory_note: str
