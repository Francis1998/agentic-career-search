"""Pydantic schemas for ``GET /jobs/skills`` and ``POST /jobs/skills/gap``."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator
from pydantic_core import PydanticCustomError

from autoapply_agent.schemas.resume_match import ResumeJobFilters
from autoapply_agent.services.compensation import normalize_currency

DEFAULT_SKILL_LIMIT = 25
MAX_SKILL_LIMIT = 500
MAX_SCANNED_JOBS = 5_000
"""Newest matching jobs read per request. At this size a 95 % interval is at most about
1.4 points either side, so more jobs would cost time without changing the ranking much."""


class SkillGapRequest(ResumeJobFilters):
    """JSON body of ``POST /jobs/skills/gap``."""

    described_only: bool = Field(
        default=False,
        description="Leave out jobs without a stored description (only their title is known).",
    )
    min_jobs: int = Field(
        default=1, ge=1, le=MAX_SCANNED_JOBS, description="Drop skills that fewer jobs mention."
    )
    limit: int = Field(
        default=DEFAULT_SKILL_LIMIT,
        ge=1,
        le=MAX_SKILL_LIMIT,
        description="Most demanded skills returned in each of the two lists.",
    )
    pay_currency: str | None = Field(
        default=None,
        pattern="^[A-Za-z]{3}$",
        description="ISO 4217 currency of the pay medians; does not filter jobs.",
    )

    @field_validator("pay_currency")
    @classmethod
    def _iso_pay_currency(cls, value: str | None) -> str | None:
        """Upper-case the currency and require an ISO 4217 code."""

        if value is None:
            return None
        code = normalize_currency(value)
        if code is None:
            raise PydanticCustomError("currency_code", "Unknown ISO 4217 currency code")
        return code


class SkillDemandRead(BaseModel):
    """How often the analyzed jobs mention one skill, and what those jobs pay."""

    skill: str = Field(description="Canonical name in the skill lexicon.")
    jobs: int = Field(description="Analyzed jobs whose title or description mentions it.")
    share: float = Field(description="jobs / jobs_analyzed.")
    ci_low: float = Field(description="Wilson 95 % interval of share, lower bound.")
    ci_high: float = Field(description="Wilson 95 % interval of share, upper bound.")
    pay_jobs: int = Field(description="Of these jobs, how many state pay in pay.currency.")
    pay_median_annual: int | None = Field(
        description="Median annualized pay of those pay_jobs (midpoint of each stated range); "
        "null when pay_jobs is below pay.min_jobs."
    )


class ResumeSkillDemandRead(SkillDemandRead):
    """A demanded skill the resume has."""

    implied_by: list[str] = Field(
        description="Resume skills that imply this one; empty when the resume names it."
    )


class SkillPayRead(BaseModel):
    """Which pay the medians use. Amounts in different currencies are never mixed."""

    currency: str | None = Field(description="The one currency used; null when there is none.")
    currency_basis: Literal["requested", "most_common"] | None = Field(
        description="requested: pay_currency or salary_currency; most_common: the currency most "
        "analyzed jobs state pay in (ties: alphabetical)."
    )
    min_jobs: int = Field(description="Medians over fewer jobs than this are not shown.")
    jobs_by_currency: dict[str, int] = Field(
        description="Analyzed jobs that state pay, per currency."
    )
    pay_jobs: int = Field(description="Analyzed jobs that state pay in currency.")
    pay_median_annual: int | None = Field(
        description="Median over all of them, the baseline for the per-skill medians."
    )


class SkillScanRead(BaseModel):
    """Which jobs the numbers describe; shared by the report and the gap."""

    generated_at: datetime
    filters: dict[str, str | int | float | bool] = Field(
        description="Filters in effect; hours_old is resolved into created_after."
    )
    jobs_matching: int = Field(description="Jobs that match the filters.")
    jobs_scanned: int = Field(description="Of these, the newest ones read (scan_limit at most).")
    jobs_without_description: int = Field(
        description="Scanned jobs with a title but no usable description."
    )
    jobs_analyzed: int = Field(
        description="Denominator of every share: jobs_scanned, minus jobs_without_description "
        "with described_only."
    )
    jobs_without_skills: int = Field(description="Analyzed jobs that mention no known skill.")
    scan_limit: int
    scan_limit_reached: bool = Field(
        description="True when older matching jobs were left out of every number."
    )
    pay: SkillPayRead
    notes: list[str] = Field(description="How to read these numbers, and what they leave out.")


class SkillDemandReport(SkillScanRead):
    """Result of ``GET /jobs/skills``."""

    sort: Literal["demand", "pay", "name"]
    total: int = Field(description="Skills with at least min_jobs jobs, before limit.")
    skills: list[SkillDemandRead]


class SkillGapReport(SkillScanRead):
    """Result of ``POST /jobs/skills/gap``: demanded skills split by the resume."""

    resume_sha256: str = Field(description="SHA-256 of the UTF-8 resume text.")
    resume_skills: list[str] = Field(description="Skills recognized in the resume.")
    present_total: int = Field(description="Demanded skills on the resume, before limit.")
    missing_total: int = Field(description="Demanded skills not on the resume, before limit.")
    present: list[ResumeSkillDemandRead] = Field(description="Most demanded first.")
    missing: list[SkillDemandRead] = Field(description="Most demanded first.")
