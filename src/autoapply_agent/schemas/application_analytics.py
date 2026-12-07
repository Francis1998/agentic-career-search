"""Pydantic models of the job-search analytics report (``GET /applications/analytics``).

The report is built by :mod:`autoapply_agent.services.application_analytics` from the
tracker's recorded stage history; the HTTP API returns it as JSON, the CSV and Markdown
renderers flatten it and the read-only MCP tool ``application_analytics`` returns it as
``structuredContent``.
"""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum

from pydantic import BaseModel, Field

from autoapply_agent.services.application_stages import ApplicationStage


class BreakdownDimension(StrEnum):
    """Job attributes the outcome breakdowns group applications by."""

    SOURCE = "source"
    COMPANY = "company"
    SCORE_BAND = "score_band"
    REMOTE = "remote"
    PAY_RANGE = "pay_range"


class RateRead(BaseModel):
    """A proportion with its sample size and Wilson 95 % score interval."""

    numerator: int = Field(description="Applications that met the condition.")
    denominator: int = Field(description="n: the applications the rate is computed over.")
    rate: float | None = Field(description="numerator / denominator; null when n is 0.")
    ci_low: float | None = Field(description="Wilson 95 % interval, lower bound.")
    ci_high: float | None = Field(description="Wilson 95 % interval, upper bound.")
    small_sample: bool = Field(description="True when n < 5: too few to read much into.")


class FunnelStageRead(BaseModel):
    """How many applications reached a forward stage (or a later one)."""

    stage: ApplicationStage
    reached: int
    share_of_tracked: float | None = Field(description="reached / tracked applications.")


class ConversionRead(BaseModel):
    """Conversion from one forward stage to the next."""

    from_stage: ApplicationStage
    to_stage: ApplicationStage
    entered: int = Field(description="Applications that reached from_stage.")
    advanced: int = Field(description="Of those, applications that reached to_stage.")
    still_open: int = Field(description="Still sitting in from_stage: they may advance later.")
    closed: int = Field(description="Ended (rejected) without reaching to_stage.")
    conversion: RateRead


class DaysSummaryRead(BaseModel):
    """Median and 75th percentile of completed durations, in days."""

    n: int
    median_days: float | None
    p75_days: float | None


class OpenDaysRead(BaseModel):
    """Durations that are still running at ``as_of`` (time so far), in days."""

    n: int
    median_days: float | None
    max_days: float | None


class StageTimeRead(BaseModel):
    """Time spent in one open stage."""

    stage: ApplicationStage
    closed: DaysSummaryRead = Field(description="Visits that ended (the stage was left).")
    open: OpenDaysRead = Field(description="Visits still in progress at as_of.")


class SummaryRead(BaseModel):
    """Headline numbers; every rate is over the applications that reached applied."""

    applications: int = Field(description="Tracked applications in scope.")
    applied: int = Field(description="Applications that reached applied (or a later stage).")
    open: int = Field(description="Applications in saved, applied, interview or offer.")
    response_rate: RateRead
    interview_rate: RateRead
    offer_rate: RateRead


class ResponseRead(BaseModel):
    """Employer responses to applications that reached applied."""

    applied: int
    responded: int = Field(description="Moved on from applied: interview, offer or rejected.")
    positive: int = Field(description="Reached interview or a later stage.")
    negative: int = Field(description="Rejected without reaching interview.")
    awaiting: int = Field(description="Still in applied with no response recorded.")
    days_to_first_response: DaysSummaryRead = Field(
        description="From applied_at to the first move out of applied."
    )
    awaiting_days: OpenDaysRead = Field(description="Days waited so far by awaiting ones.")


class OutcomesRead(BaseModel):
    """Where applications stand at ``as_of``, and at which stage rejections happened."""

    in_progress: dict[str, int] = Field(
        description="Open applications per saved/applied/interview."
    )
    offer_pending: int = Field(description="Applications holding an offer.")
    accepted: int
    rejected: int
    rejected_at: dict[str, int] = Field(
        description="Rejections per stage they left (saved, applied, interview, offer), or "
        "unknown when the application was tracked as rejected."
    )


class BreakdownGroupRead(BaseModel):
    """Outcomes of one group of applications; rates are over its applied ones."""

    key: str
    label: str
    applications: int
    applied: int
    response_rate: RateRead
    interview_rate: RateRead
    offer_rate: RateRead
    accepted: int
    rejected: int


class BreakdownRead(BaseModel):
    """Outcomes grouped by one job attribute (largest groups first, up to ``top``)."""

    dimension: BreakdownDimension
    groups: list[BreakdownGroupRead]
    omitted_groups: int = Field(description="Groups beyond top that were left out.")
    omitted_applications: int = Field(description="Applications in the omitted groups.")


class CohortWeekRead(BaseModel):
    """Applications sent in one ISO week (in ``timezone``) and how far they got."""

    week: str = Field(description="ISO week, e.g. 2026-W49.")
    week_start: date = Field(description="Monday of the week.")
    tracked: int = Field(description="Applications tracked (created) that week.")
    applied: int = Field(description="Applications whose applied date falls in the week.")
    responded: int
    response_rate: RateRead
    furthest_stage: dict[str, int] = Field(
        description="The applied cohort by furthest stage: applied, interview, offer, accepted."
    )
    rejected: int = Field(description="Applied cohort members that are rejected now.")


class CohortsRead(BaseModel):
    """Weekly cohorts for the most recent ``weeks`` ISO weeks, empty weeks included."""

    timezone: str
    weeks: list[CohortWeekRead]
    applied_before_window: int = Field(description="Applied ones dated before the first week.")


class StaleApplicationRead(BaseModel):
    """An open application that has not changed stage for ``after_days`` days."""

    id: int
    job_id: int
    title: str
    company: str | None
    stage: ApplicationStage
    entered_stage_at: datetime
    days_in_stage: int = Field(description="Whole days in the current stage at as_of.")
    last_activity_at: datetime = Field(description="Latest timeline event of any kind.")
    applied_at: datetime | None


class StaleRead(BaseModel):
    """Open applications with no stage change for ``after_days`` days, oldest first."""

    after_days: int
    count: int
    applications: list[StaleApplicationRead]
    truncated: bool = Field(description="True when count exceeds the listed applications.")


class AnalyticsFiltersRead(BaseModel):
    """The filters the report was computed with."""

    company: str | None
    q: str | None
    source: str | None
    source_config_id: int | None
    applied_after: datetime | None
    applied_before: datetime | None
    include_archived: bool


class ApplicationAnalyticsRead(BaseModel):
    """Job-search analytics computed from the tracker's recorded stage history."""

    as_of: datetime = Field(description="History up to this instant is counted.")
    timezone: str = Field(description="IANA zone of the weekly cohorts.")
    filters: AnalyticsFiltersRead
    summary: SummaryRead
    funnel: list[FunnelStageRead]
    conversions: list[ConversionRead]
    response: ResponseRead
    time_in_stage: list[StageTimeRead]
    outcomes: OutcomesRead
    breakdowns: list[BreakdownRead]
    cohorts: CohortsRead
    stale: StaleRead
    caveats: list[str] = Field(description="How to read the numbers (sample sizes, causation).")
