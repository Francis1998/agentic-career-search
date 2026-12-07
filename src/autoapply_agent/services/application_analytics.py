"""Job-search analytics computed from the application tracker's recorded stage history.

Every number comes from ``applications`` and their append-only ``application_events``
(the ``tracked`` and ``stage_changed`` entries are each application's stage path), read
as of an injected ``as_of`` instant: applications tracked later and events recorded
later are ignored, so a report for a past instant shows what the history said then.
One query loads the scope (applications with their job, source and events, so all of it
comes from one snapshot) and one pass over it builds the report; there are no
per-application queries. Nothing is stored and nothing is sent anywhere.

Definitions (the user guide has the full table):

* **Funnel**: applications whose furthest forward stage (``saved → applied → interview
  → offer → accepted``) is at least the stage. Starting at a later stage (``POST
  /applications`` may start anywhere) counts the earlier ones as passed; ``rejected``
  is an outcome, not a funnel step.
* **Rates** are proportions with ``n`` (the denominator), a Wilson 95 % score interval
  and ``small_sample`` when ``n < 5``. Response, interview and offer rates are over
  the applications that reached ``applied``.
* **Response**: the first move out of ``applied`` (to ``interview``, ``offer``,
  ``accepted`` or ``rejected``). Days to first response run from ``applied_at`` (or the
  moment ``applied`` was recorded) to that move; applications tracked straight into a
  later stage count as responded but have no response time.
* **Time in stage**: closed visits (the stage was left) and open visits (still in it
  at ``as_of``) are summarised separately.
* **Stale**: open applications (``saved``, ``applied``, ``interview``, ``offer``) whose
  stage has not changed for ``stale_after_days`` days.

Breakdowns and cohorts describe the user's own history; they never claim that a
source, company, score band, remote flag or stated pay *causes* an outcome.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from typing import Any, NamedTuple

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from autoapply_agent.db.models import Application, ApplicationEvent, Job, SourceConfig
from autoapply_agent.schemas.application_analytics import (
    AnalyticsFiltersRead,
    ApplicationAnalyticsRead,
    BreakdownDimension,
    BreakdownGroupRead,
    BreakdownRead,
    CohortsRead,
    CohortWeekRead,
    ConversionRead,
    DaysSummaryRead,
    FunnelStageRead,
    OpenDaysRead,
    OutcomesRead,
    RateRead,
    ResponseRead,
    StageTimeRead,
    StaleApplicationRead,
    StaleRead,
    SummaryRead,
)
from autoapply_agent.services.agent_decision import (
    HIGH_PRIORITY_MIN_SCORE,
    MEDIUM_PRIORITY_MIN_SCORE,
    priority_tier_for_score,
)
from autoapply_agent.services.application_stages import ApplicationStage
from autoapply_agent.services.application_tracker import (
    ApplicationEventType,
    ApplicationFilters,
    build_conditions,
)
from autoapply_agent.services.cron import load_zone
from autoapply_agent.services.cross_source_dedup import normalize_company
from autoapply_agent.services.job_search import as_utc, is_remote_location

FORWARD_STAGES: tuple[ApplicationStage, ...] = (
    ApplicationStage.SAVED,
    ApplicationStage.APPLIED,
    ApplicationStage.INTERVIEW,
    ApplicationStage.OFFER,
    ApplicationStage.ACCEPTED,
)
"""The funnel: the forward path of the state machine, in order."""
OPEN_STAGES: tuple[ApplicationStage, ...] = (
    ApplicationStage.SAVED,
    ApplicationStage.APPLIED,
    ApplicationStage.INTERVIEW,
    ApplicationStage.OFFER,
)
"""Stages an application can still move on from."""
RESPONSE_STAGES: frozenset[ApplicationStage] = frozenset(
    {
        ApplicationStage.INTERVIEW,
        ApplicationStage.OFFER,
        ApplicationStage.ACCEPTED,
        ApplicationStage.REJECTED,
    }
)
"""Stages whose entry after ``applied`` is an employer response."""

SMALL_SAMPLE_MIN_N = 5
"""Rates over fewer applications than this are flagged ``small_sample``."""
WILSON_Z = 1.959963984540054
"""Standard normal quantile of a two-sided 95 % interval."""
DEFAULT_STALE_AFTER_DAYS = 14
MAX_STALE_AFTER_DAYS = 365
DEFAULT_COHORT_WEEKS = 12
MAX_COHORT_WEEKS = 104
DEFAULT_BREAKDOWN_TOP = 10
MAX_BREAKDOWN_TOP = 100
DEFAULT_STALE_LIMIT = 20
MAX_STALE_LIMIT = 200
MIN_AS_OF = datetime(1900, 1, 1, tzinfo=UTC)
MAX_AS_OF = datetime(9999, 1, 1, tzinfo=UTC)
"""``as_of`` bounds: the cohort weeks and local times stay inside ``datetime``'s range."""
AS_OF_RANGE_ERROR = "as_of must be between 1900-01-01T00:00:00Z and 9999-01-01T00:00:00Z"
UNKNOWN_GROUP = "(unknown)"
"""Group key of applications whose job has no company or source (never a real key)."""

_RANK: dict[ApplicationStage, int] = {stage: rank for rank, stage in enumerate(FORWARD_STAGES)}
_SECONDS_PER_DAY = 86_400
_STAGE_EVENTS = frozenset(
    {ApplicationEventType.TRACKED.value, ApplicationEventType.STAGE_CHANGED.value}
)


@dataclass(slots=True, frozen=True)
class AnalyticsOptions:
    """How to compute a report (the filters choose which applications are in scope).

    Attributes:
        as_of: Reference instant; later applications and events are ignored.
        timezone: IANA zone of the weekly cohorts (ISO weeks start on Monday there).
        stale_after_days: Days without a stage change that make an open application stale.
        weeks: Number of most recent ISO weeks in the cohort table.
        top: Largest source and company groups kept in the breakdowns.
        stale_limit: Stale applications listed (all of them are counted).
    """

    as_of: datetime
    timezone: str = "UTC"
    stale_after_days: int = DEFAULT_STALE_AFTER_DAYS
    weeks: int = DEFAULT_COHORT_WEEKS
    top: int = DEFAULT_BREAKDOWN_TOP
    stale_limit: int = DEFAULT_STALE_LIMIT


@dataclass(slots=True, frozen=True)
class StageEntry:
    """One step of an application's stage path: the stage and when it was entered."""

    stage: ApplicationStage
    at: datetime


@dataclass(slots=True, frozen=True)
class TrackedHistory:
    """An application, the job attributes the breakdowns use and its stage path.

    Attributes:
        application_id: Application id.
        job_id: Tracked job id.
        title: Job title.
        company: Job company, possibly missing.
        location: Job location (the remote flag), possibly missing.
        score: Deterministic job score (the score band).
        pay_stated: Whether discovery captured a pay range for the job.
        source: Adapter type of the job's source config, if any.
        created_at: When tracking started.
        applied_at: The applied date as recorded by the timeline up to ``as_of`` (see
            :func:`applied_date`).
        entries: Stage path up to ``as_of``, oldest first (never empty).
        last_activity_at: Latest timeline event of any kind up to ``as_of``.
        applied_at_margin: How far after ``applied_at`` the true instant may lie (one
            second for a whole-second value from an event payload, else zero).
    """

    application_id: int
    job_id: int
    title: str
    company: str | None
    location: str | None
    score: float
    pay_stated: bool
    source: str | None
    created_at: datetime
    applied_at: datetime | None
    entries: tuple[StageEntry, ...]
    last_activity_at: datetime
    applied_at_margin: timedelta = timedelta(0)


@dataclass(slots=True, frozen=True)
class Progress:
    """What an application's stage path says at ``as_of``.

    Attributes:
        current: Stage at ``as_of``.
        furthest: Furthest forward stage reached (``saved`` when only ``rejected`` was).
        applied_on: When it was applied (``applied_at``, else when ``applied`` or a
            later stage was first recorded); None if it never reached ``applied``.
        responded: Whether a move out of an ``applied`` visit reached ``interview``,
            ``offer``, ``accepted`` or ``rejected``, or it started past ``applied``.
        first_response_at: When that first move out of an ``applied`` visit happened.
        rejected_from: For a rejected application, the stage it left (``unknown`` when
            it was tracked as rejected).
        applied_margin: Uncertainty of ``applied_on`` (see
            :attr:`TrackedHistory.applied_at_margin`); a response time is only measured
            when the response comes at least this long after ``applied_on``.
    """

    current: ApplicationStage
    furthest: ApplicationStage
    applied_on: datetime | None
    responded: bool
    first_response_at: datetime | None
    rejected_from: str | None
    applied_margin: timedelta = timedelta(0)


# ---------------------------------------------------------------------------
# Statistics
# ---------------------------------------------------------------------------


def as_of_in_range(as_of: datetime) -> bool:
    """Whether ``as_of`` (naive means UTC) lies within :data:`MIN_AS_OF` .. :data:`MAX_AS_OF`."""

    return MIN_AS_OF <= as_utc(as_of) <= MAX_AS_OF


def wilson_interval(successes: int, trials: int, z: float = WILSON_Z) -> tuple[float, float] | None:
    """Wilson score interval of a binomial proportion.

    Unlike the normal approximation it stays inside ``[0, 1]`` and does not collapse to
    a single point at 0 % or 100 %, which matters for the small samples of a job search.

    Args:
        successes: Number of successes (``0 <= successes <= trials``).
        trials: Number of trials.
        z: Standard normal quantile (95 % by default).

    Returns:
        ``(low, high)``, or None when ``trials`` is 0.

    Raises:
        ValueError: If ``successes`` is outside ``[0, trials]``.
    """

    if trials <= 0:
        return None
    if not 0 <= successes <= trials:
        raise ValueError("successes must be between 0 and trials")
    proportion = successes / trials
    z_squared = z * z
    denominator = 1 + z_squared / trials
    centre = (proportion + z_squared / (2 * trials)) / denominator
    margin = (
        z
        * math.sqrt(proportion * (1 - proportion) / trials + z_squared / (4 * trials * trials))
        / denominator
    )
    return max(0.0, centre - margin), min(1.0, centre + margin)


def percentile(values: Sequence[float], fraction: float) -> float | None:
    """Percentile with linear interpolation between order statistics.

    This is the default of NumPy and spreadsheets (Hyndman-Fan type 7): the median of
    an even number of values is the mean of the middle two.

    Args:
        values: Sample (any order).
        fraction: Percentile as a fraction in ``[0, 1]`` (0.5 is the median).

    Returns:
        The percentile, or None for an empty sample.
    """

    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * fraction
    lower = math.floor(position)
    upper = math.ceil(position)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def rate(numerator: int, denominator: int) -> RateRead:
    """A rate with its sample size, Wilson 95 % interval and small-sample flag."""

    interval = wilson_interval(numerator, denominator)
    return RateRead(
        numerator=numerator,
        denominator=denominator,
        rate=round(numerator / denominator, 4) if denominator else None,
        ci_low=round(interval[0], 4) if interval else None,
        ci_high=round(interval[1], 4) if interval else None,
        small_sample=denominator < SMALL_SAMPLE_MIN_N,
    )


def _days(delta: timedelta) -> float:
    """A duration in (fractional) days."""

    return delta.total_seconds() / _SECONDS_PER_DAY


def _rounded(value: float | None) -> float | None:
    """Days rounded to two decimals (about a quarter of an hour)."""

    return None if value is None else round(value, 2)


def _closed_summary(values: Sequence[float]) -> DaysSummaryRead:
    """Median and 75th percentile of completed durations."""

    return DaysSummaryRead(
        n=len(values),
        median_days=_rounded(percentile(values, 0.5)),
        p75_days=_rounded(percentile(values, 0.75)),
    )


def _open_summary(values: Sequence[float]) -> OpenDaysRead:
    """Median and longest of still-running durations."""

    return OpenDaysRead(
        n=len(values),
        median_days=_rounded(percentile(values, 0.5)),
        max_days=_rounded(max(values)) if values else None,
    )


# ---------------------------------------------------------------------------
# Stage paths
# ---------------------------------------------------------------------------


def _stage(value: str | None) -> ApplicationStage | None:
    """Parse a stored stage, ignoring values the state machine does not know."""

    if value is None:
        return None
    try:
        return ApplicationStage(value)
    except ValueError:
        return None


class TimelineEvent(NamedTuple):
    """One ``application_events`` row, as the analytics read it."""

    sequence: int
    event_type: str
    from_stage: str | None
    to_stage: str | None
    created_at: datetime
    changes: dict[str, Any] | None


def stage_path(
    events: Iterable[tuple[str, str | None, datetime]],
    *,
    fallback: tuple[ApplicationStage, datetime],
    start: tuple[ApplicationStage, datetime] | None = None,
) -> tuple[StageEntry, ...]:
    """Build a stage path from ``(event_type, to_stage, created_at)`` rows in sequence order.

    ``tracked`` and ``stage_changed`` events are the steps; a repeated stage is not a
    move. A history without a ``tracked`` event (not written by the tracker) begins in
    ``start``, the stage its first recorded move left; one without any stage event
    counts with ``fallback``: its current stage, entered when it was tracked.

    Args:
        events: The application's replayed events.
        fallback: Stage and time to use when no stage is known otherwise.
        start: Stage and time the history began in, when no ``tracked`` event says so.

    Returns:
        The path, oldest first; never empty.
    """

    entries: list[StageEntry] = [StageEntry(*start)] if start is not None else []
    for event_type, to_stage, created_at in events:
        stage = _stage(to_stage)
        if event_type not in _STAGE_EVENTS or stage is None:
            continue
        if entries and entries[-1].stage is stage:
            continue
        entries.append(StageEntry(stage, as_utc(created_at)))
    if not entries:
        entries.append(StageEntry(*fallback))
    return tuple(entries)


_EXACT = timedelta(0)
WHOLE_SECOND_MARGIN = timedelta(seconds=1)
"""Uncertainty of a whole-second applied date in a payload (older ones were truncated)."""


def _recorded_instant(value: object) -> tuple[datetime | None, timedelta]:
    """Parse an applied date stored in an event payload, with its uncertainty.

    Anything unparsable is unset. Tracker versions before fractional seconds were kept
    stored applied dates truncated to the second, so a whole-second value only says that
    the instant lies within that second.
    """

    if not isinstance(value, str):
        return None, _EXACT
    try:
        moment = as_utc(datetime.fromisoformat(value))
    except (ValueError, OverflowError):
        return None, _EXACT
    return moment, WHOLE_SECOND_MARGIN if moment.microsecond == 0 else _EXACT


def _applied_change(event: TimelineEvent) -> dict[str, Any] | None:
    """The ``{"from", "to"}`` applied-date change a non-``tracked`` event records, if any."""

    changes = event.changes
    if event.event_type == ApplicationEventType.TRACKED.value or not isinstance(changes, dict):
        return None
    change = changes.get("applied_at")
    return change if isinstance(change, dict) else None


def applied_date(
    events: Sequence[TimelineEvent], replayed: int, column: datetime | None
) -> tuple[datetime | None, timedelta]:
    """The applied date after the first ``replayed`` events of an application.

    The ``tracked`` event holds the starting value (``{"applied_at": "..."}``, absent
    when unset) and later events hold ``{"applied_at": {"from": ..., "to": ...}}``
    changes. Without a ``tracked`` event (a row not written by the tracker) the timeline
    does not say where it started: the starting value is then the first change's
    ``from``, or the ``applied_at`` column when no event changed it, so an unrelated
    event such as a note never clears it.

    Args:
        events: The application's loaded events in sequence order: the replayed ones
            first (see :func:`replayed_prefix`), then, for a history without a
            ``tracked`` event, its later stage and applied-date changes.
        replayed: How many of them are replayed.
        column: The application's current ``applied_at``.

    Returns:
        The applied date at that point of the timeline (or None) and how far after it
        the true instant may lie (see :func:`_recorded_instant`).
    """

    tracked = next(
        (event for event in events if event.event_type == ApplicationEventType.TRACKED.value),
        None,
    )
    recorded: tuple[datetime | None, timedelta]
    if tracked is not None:
        start = tracked.changes if isinstance(tracked.changes, dict) else {}
        recorded = _recorded_instant(start.get("applied_at"))
    else:
        first = next((change for event in events if (change := _applied_change(event))), None)
        recorded = _recorded_instant(first.get("from")) if first is not None else (column, _EXACT)
    for event in events[:replayed]:
        change = _applied_change(event)
        if change is not None:
            recorded = _recorded_instant(change.get("to"))
    return recorded


def progress(history: TrackedHistory, as_of: datetime) -> Progress:
    """Derive the funnel position, response and outcome of one application.

    Args:
        history: The application and its stage path up to ``as_of``.
        as_of: Reference instant (an ``applied_at`` after it is not used).

    Returns:
        The application's :class:`Progress`.
    """

    entries = history.entries
    current = entries[-1].stage
    ranks = [_RANK[entry.stage] for entry in entries if entry.stage in _RANK]
    furthest = FORWARD_STAGES[max(ranks)] if ranks else ApplicationStage.SAVED
    applied_rank = _RANK[ApplicationStage.APPLIED]
    start = next(
        (
            index
            for index, entry in enumerate(entries)
            if entry.stage in _RANK and _RANK[entry.stage] >= applied_rank
        ),
        None,
    )
    applied_on: datetime | None = None
    responded = False
    first_response_at: datetime | None = None
    applied_margin = timedelta(0)
    if start is not None:
        applied_at = as_utc(history.applied_at) if history.applied_at is not None else None
        if applied_at is not None and applied_at <= as_of:
            applied_on, applied_margin = applied_at, history.applied_at_margin
        else:
            applied_on = entries[start].at
        if entries[start].stage is not ApplicationStage.APPLIED:
            # Tracked (or first recorded) past applied: a response with an unknown date.
            responded = True
        else:
            # A response is a move out of an applied visit into a response stage: a
            # rejection after moving back to saved did not answer the application.
            response = next(
                (
                    entry
                    for previous, entry in pairwise(entries[start:])
                    if previous.stage is ApplicationStage.APPLIED and entry.stage in RESPONSE_STAGES
                ),
                None,
            )
            if response is not None:
                responded = True
                first_response_at = response.at
            elif furthest is not ApplicationStage.APPLIED:
                # Reached interview or later without leaving applied for it (out-of-band
                # history): a response with an unknown date.
                responded = True
    rejected_from: str | None = None
    if current is ApplicationStage.REJECTED:
        previous = entries[-2].stage if len(entries) > 1 else None
        rejected_from = previous.value if previous in OPEN_STAGES else "unknown"
    return Progress(
        current=current,
        furthest=furthest,
        applied_on=applied_on,
        responded=responded,
        first_response_at=first_response_at,
        rejected_from=rejected_from,
        applied_margin=applied_margin,
    )


def _reached(item: Progress, stage: ApplicationStage) -> bool:
    """Whether the application's furthest forward stage is at least ``stage``."""

    return _RANK[item.furthest] >= _RANK[stage]


# ---------------------------------------------------------------------------
# Report sections
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class _Tally:
    """Outcome counts of a group of applications."""

    applications: int = 0
    applied: int = 0
    responded: int = 0
    interviews: int = 0
    offers: int = 0
    accepted: int = 0
    rejected: int = 0

    def add(self, item: Progress) -> None:
        """Count one application."""

        self.applications += 1
        if _reached(item, ApplicationStage.APPLIED):
            self.applied += 1
            self.responded += item.responded
            self.interviews += _reached(item, ApplicationStage.INTERVIEW)
            self.offers += _reached(item, ApplicationStage.OFFER)
        self.accepted += item.current is ApplicationStage.ACCEPTED
        self.rejected += item.current is ApplicationStage.REJECTED

    def read(self, key: str, label: str) -> BreakdownGroupRead:
        """The group's row; rates are over its applied applications."""

        return BreakdownGroupRead(
            key=key,
            label=label,
            applications=self.applications,
            applied=self.applied,
            response_rate=rate(self.responded, self.applied),
            interview_rate=rate(self.interviews, self.applied),
            offer_rate=rate(self.offers, self.applied),
            accepted=self.accepted,
            rejected=self.rejected,
        )


_Pair = tuple[TrackedHistory, Progress]
_FIXED_GROUPS: dict[BreakdownDimension, tuple[tuple[str, str], ...]] = {
    BreakdownDimension.SCORE_BAND: (
        ("high", f"high (score >= {HIGH_PRIORITY_MIN_SCORE})"),
        ("medium", f"medium ({MEDIUM_PRIORITY_MIN_SCORE} <= score < {HIGH_PRIORITY_MIN_SCORE})"),
        ("low", f"low (score < {MEDIUM_PRIORITY_MIN_SCORE})"),
    ),
    BreakdownDimension.REMOTE: (("remote", "remote"), ("not_remote", "not remote")),
    BreakdownDimension.PAY_RANGE: (("stated", "pay range stated"), ("not_stated", "no pay range")),
}


def _company_key(company: str | None) -> str:
    """Group key of a company: case, punctuation and legal suffixes ignored."""

    if company is None or not company.strip():
        return UNKNOWN_GROUP
    return normalize_company(company) or company.strip().casefold()


_GROUP_KEYS: dict[BreakdownDimension, Callable[[TrackedHistory], str]] = {
    BreakdownDimension.SOURCE: lambda history: history.source or UNKNOWN_GROUP,
    BreakdownDimension.COMPANY: lambda history: _company_key(history.company),
    BreakdownDimension.SCORE_BAND: lambda history: priority_tier_for_score(history.score),
    BreakdownDimension.REMOTE: lambda history: (
        "remote" if is_remote_location(history.location) else "not_remote"
    ),
    BreakdownDimension.PAY_RANGE: lambda history: "stated" if history.pay_stated else "not_stated",
}


def _breakdown(dimension: BreakdownDimension, pairs: Sequence[_Pair], top: int) -> BreakdownRead:
    """Group the applications by one job attribute.

    Score band, remote and pay range always list every group in a fixed order; source
    and company list the ``top`` largest groups (ties by label) and count the rest.
    """

    tallies: dict[str, _Tally] = defaultdict(_Tally)
    spellings: dict[str, Counter[str]] = defaultdict(Counter)
    for history, item in pairs:
        key = _GROUP_KEYS[dimension](history)
        tallies[key].add(item)
        if dimension is BreakdownDimension.COMPANY and key != UNKNOWN_GROUP:
            spellings[key][(history.company or "").strip()] += 1
    fixed = _FIXED_GROUPS.get(dimension)
    if fixed is not None:
        groups = [tallies[key].read(key, label) for key, label in fixed]
        return BreakdownRead(
            dimension=dimension, groups=groups, omitted_groups=0, omitted_applications=0
        )

    def label(key: str) -> str:
        if key not in spellings:
            return key
        # The most frequent spelling, then the alphabetically first one.
        return min(spellings[key].items(), key=lambda pair: (-pair[1], pair[0]))[0]

    ranked = sorted(
        tallies.items(), key=lambda pair: (-pair[1].applications, label(pair[0]).casefold())
    )
    kept, omitted = ranked[:top], ranked[top:]
    return BreakdownRead(
        dimension=dimension,
        groups=[tally.read(key, label(key)) for key, tally in kept],
        omitted_groups=len(omitted),
        omitted_applications=sum(tally.applications for _, tally in omitted),
    )


def _conversions(
    items: Sequence[Progress], reached: dict[ApplicationStage, int]
) -> list[ConversionRead]:
    """Stage-to-stage conversion along the forward path."""

    conversions: list[ConversionRead] = []
    for previous, following in pairwise(FORWARD_STAGES):
        stopped = [item for item in items if item.furthest is previous]
        closed = sum(item.current is ApplicationStage.REJECTED for item in stopped)
        conversions.append(
            ConversionRead(
                from_stage=previous,
                to_stage=following,
                entered=reached[previous],
                advanced=reached[following],
                still_open=len(stopped) - closed,
                closed=closed,
                conversion=rate(reached[following], reached[previous]),
            )
        )
    return conversions


def _response(items: Sequence[Progress], as_of: datetime) -> ResponseRead:
    """Response counts, days to first response and days waited so far."""

    applied = [item for item in items if _reached(item, ApplicationStage.APPLIED)]
    responded = sum(item.responded for item in applied)
    positive = sum(_reached(item, ApplicationStage.INTERVIEW) for item in applied)
    awaiting = [
        item for item in applied if not item.responded and item.current is ApplicationStage.APPLIED
    ]
    # A response recorded before the applied date (an applied_at entered later than the
    # move), or within the uncertainty of a whole-second applied date, has no meaningful
    # duration and is left out of the timing.
    durations = [
        _days(item.first_response_at - item.applied_on)
        for item in applied
        if item.first_response_at is not None
        and item.applied_on is not None
        and item.first_response_at - item.applied_on >= item.applied_margin
    ]
    waits = [
        max(0.0, _days(as_of - item.applied_on)) for item in awaiting if item.applied_on is not None
    ]
    return ResponseRead(
        applied=len(applied),
        responded=responded,
        positive=positive,
        negative=responded - positive,
        awaiting=len(awaiting),
        days_to_first_response=_closed_summary(durations),
        awaiting_days=_open_summary(waits),
    )


def _time_in_stage(histories: Sequence[TrackedHistory], as_of: datetime) -> list[StageTimeRead]:
    """Closed and open visit durations of every open stage."""

    closed: dict[ApplicationStage, list[float]] = defaultdict(list)
    still_open: dict[ApplicationStage, list[float]] = defaultdict(list)
    for history in histories:
        entries = history.entries
        for index, entry in enumerate(entries):
            if entry.stage not in OPEN_STAGES:
                continue
            if index + 1 < len(entries):
                closed[entry.stage].append(max(0.0, _days(entries[index + 1].at - entry.at)))
            else:
                still_open[entry.stage].append(max(0.0, _days(as_of - entry.at)))
    return [
        StageTimeRead(
            stage=stage,
            closed=_closed_summary(closed[stage]),
            open=_open_summary(still_open[stage]),
        )
        for stage in OPEN_STAGES
    ]


def _outcomes(items: Sequence[Progress]) -> OutcomesRead:
    """Current-stage outcomes and the stage each rejection left."""

    current = Counter(item.current for item in items)
    rejected_at = {stage.value: 0 for stage in OPEN_STAGES} | {"unknown": 0}
    for item in items:
        if item.rejected_from is not None:
            rejected_at[item.rejected_from] += 1
    return OutcomesRead(
        in_progress={stage.value: current[stage] for stage in OPEN_STAGES[:3]},
        offer_pending=current[ApplicationStage.OFFER],
        accepted=current[ApplicationStage.ACCEPTED],
        rejected=current[ApplicationStage.REJECTED],
        rejected_at=rejected_at,
    )


def iso_week_label(monday: date) -> str:
    """``2026-W49`` for the ISO week starting on ``monday``."""

    iso = monday.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


@dataclass(slots=True)
class _Week:
    """Accumulator of one cohort week."""

    tracked: int = 0
    applied: int = 0
    responded: int = 0
    rejected: int = 0
    furthest: Counter[str] = field(default_factory=Counter)


def _cohorts(pairs: Sequence[_Pair], options: AnalyticsOptions, as_of: datetime) -> CohortsRead:
    """Weekly cohorts by the ISO week (in ``options.timezone``) of the applied date."""

    zone = load_zone(options.timezone)

    def monday_of(moment: datetime) -> date | None:
        try:
            local = moment.astimezone(zone).date()
        except OverflowError:
            # Only an instant at the very start of the calendar (an applied_at such as
            # 0001-01-01) has no local date here; as_of >= 1900, so it is before the window.
            return None
        return local - timedelta(days=local.weekday())

    last = monday_of(as_of)
    if last is None:
        raise ValueError(AS_OF_RANGE_ERROR)
    first = last - timedelta(weeks=options.weeks - 1)
    weeks = {first + timedelta(weeks=index): _Week() for index in range(options.weeks)}
    before_window = 0
    for history, item in pairs:
        created = monday_of(history.created_at)
        tracked_week = weeks.get(created) if created is not None else None
        if tracked_week is not None:
            tracked_week.tracked += 1
        if item.applied_on is None:
            continue
        monday = monday_of(item.applied_on)
        week = weeks.get(monday) if monday is not None else None
        if week is None:
            before_window += monday is None or monday < first
            continue
        week.applied += 1
        week.responded += item.responded
        week.rejected += item.current is ApplicationStage.REJECTED
        week.furthest[item.furthest.value] += 1
    rows = []
    for monday, week in weeks.items():
        rows.append(
            CohortWeekRead(
                week=iso_week_label(monday),
                week_start=monday,
                tracked=week.tracked,
                applied=week.applied,
                responded=week.responded,
                response_rate=rate(week.responded, week.applied),
                furthest_stage={
                    stage.value: week.furthest[stage.value] for stage in FORWARD_STAGES[1:]
                },
                rejected=week.rejected,
            )
        )
    return CohortsRead(timezone=options.timezone, weeks=rows, applied_before_window=before_window)


def _stale(pairs: Sequence[_Pair], options: AnalyticsOptions, as_of: datetime) -> StaleRead:
    """Open applications without a stage change for ``stale_after_days``, oldest first."""

    threshold = timedelta(days=options.stale_after_days)
    stale = sorted(
        (
            (history, item)
            for history, item in pairs
            if item.current in OPEN_STAGES and as_of - history.entries[-1].at >= threshold
        ),
        key=lambda pair: (pair[0].entries[-1].at, pair[0].application_id),
    )
    listed = [
        StaleApplicationRead(
            id=history.application_id,
            job_id=history.job_id,
            title=history.title,
            company=history.company,
            stage=item.current,
            entered_stage_at=history.entries[-1].at,
            days_in_stage=max(0, (as_of - history.entries[-1].at).days),
            last_activity_at=history.last_activity_at,
            applied_at=item.applied_on,
        )
        for history, item in stale[: options.stale_limit]
    ]
    return StaleRead(
        after_days=options.stale_after_days,
        count=len(stale),
        applications=listed,
        truncated=len(stale) > len(listed),
    )


def _caveats(
    summary: SummaryRead,
    conversions: Sequence[ConversionRead],
    breakdowns: Sequence[BreakdownRead],
    cohorts: CohortsRead,
) -> list[str]:
    """Plain-language notes on sample sizes, open applications and causation."""

    rates = [summary.response_rate, summary.interview_rate, summary.offer_rate]
    rates += [conversion.conversion for conversion in conversions]
    for breakdown in breakdowns:
        for group in breakdown.groups:
            rates += [group.response_rate, group.interview_rate, group.offer_rate]
    rates += [week.response_rate for week in cohorts.weeks]
    measured = [item for item in rates if item.denominator > 0]
    small = [item for item in measured if item.small_sample]
    caveats: list[str] = []
    if not summary.applications:
        caveats.append("No tracked applications match these filters.")
    if small:
        caveats.append(
            f"{len(small)} of {len(measured)} rates rest on fewer than {SMALL_SAMPLE_MIN_N} "
            "applications (small_sample: true): read them as anecdotes, not trends."
        )
    if summary.open:
        caveats.append(
            f"{summary.open} application{'s are' if summary.open != 1 else ' is'} still open "
            "and can still move, so the rates of recent applications can still rise."
        )
    caveats.append(
        "Breakdowns and cohorts describe your own history: they show where responses, "
        "interviews and offers happened, not that a source, company, score band, remote "
        "flag or stated pay caused them."
    )
    caveats.append(
        "rejected covers every closed outcome, including withdrawals you record as "
        "rejected, so response and rejection counts include them."
    )
    return caveats


def _filters_read(filters: ApplicationFilters) -> AnalyticsFiltersRead:
    """Echo of the scope filters."""

    return AnalyticsFiltersRead(
        company=filters.company,
        q=filters.q,
        source=filters.source.value if filters.source is not None else None,
        source_config_id=filters.source_config_id,
        applied_after=as_utc(filters.applied_after) if filters.applied_after else None,
        applied_before=as_utc(filters.applied_before) if filters.applied_before else None,
        include_archived=filters.include_archived,
    )


def build_report(
    histories: Sequence[TrackedHistory],
    *,
    filters: ApplicationFilters,
    options: AnalyticsOptions,
) -> ApplicationAnalyticsRead:
    """Compute the analytics report from stage paths (no database access).

    Args:
        histories: Applications in scope with their stage paths up to ``options.as_of``.
        filters: Filters that selected them (echoed in the report).
        options: Reference instant, cohort zone, stale threshold and list sizes.

    Returns:
        The report.

    Raises:
        autoapply_agent.services.cron.CronError: If ``options.timezone`` is unknown.
        ValueError: If ``options.as_of`` has no local date in that zone (keep it within
            :data:`MIN_AS_OF` .. :data:`MAX_AS_OF`, see :func:`as_of_in_range`).
    """

    as_of = as_utc(options.as_of)
    pairs: list[_Pair] = [(history, progress(history, as_of)) for history in histories]
    items = [item for _, item in pairs]
    total = len(items)
    reached = {stage: sum(_reached(item, stage) for item in items) for stage in FORWARD_STAGES}
    applied = reached[ApplicationStage.APPLIED]
    summary = SummaryRead(
        applications=total,
        applied=applied,
        open=sum(item.current in OPEN_STAGES for item in items),
        response_rate=rate(sum(item.responded for item in items), applied),
        interview_rate=rate(reached[ApplicationStage.INTERVIEW], applied),
        offer_rate=rate(reached[ApplicationStage.OFFER], applied),
    )
    conversions = _conversions(items, reached)
    breakdowns = [_breakdown(dimension, pairs, options.top) for dimension in BreakdownDimension]
    cohorts = _cohorts(pairs, options, as_of)
    return ApplicationAnalyticsRead(
        as_of=as_of,
        timezone=options.timezone,
        filters=_filters_read(filters),
        summary=summary,
        funnel=[
            FunnelStageRead(
                stage=stage,
                reached=reached[stage],
                share_of_tracked=round(reached[stage] / total, 4) if total else None,
            )
            for stage in FORWARD_STAGES
        ],
        conversions=conversions,
        response=_response(items, as_of),
        time_in_stage=_time_in_stage(histories, as_of),
        outcomes=_outcomes(items),
        breakdowns=breakdowns,
        cohorts=cohorts,
        stale=_stale(pairs, options, as_of),
        caveats=_caveats(summary, conversions, breakdowns, cohorts),
    )


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------


def replayed_prefix(events: Sequence[TimelineEvent], cut: int | None) -> list[TimelineEvent]:
    """The events recorded before ``cut``, the first sequence recorded after ``as_of``.

    The sequence is the order events were recorded. A write that read its clock before
    a concurrent write committed can carry an earlier timestamp than the event before
    it, so filtering by timestamp alone could replay a move without the one recorded
    before it (an interview without its move to applied); a prefix never does.

    Args:
        events: An application's loaded events in sequence order.
        cut: First sequence recorded after ``as_of`` (None when there is none).

    Returns:
        The replayed events.
    """

    return [event for event in events if cut is None or event.sequence < cut]


def initial_stage(events: Sequence[TimelineEvent]) -> ApplicationStage | None:
    """The stage a history without a ``tracked`` event began in: what its first move left.

    Args:
        events: The history's loaded events in sequence order (its stage changes after
            the replay cut included).

    Returns:
        The ``from_stage`` of its first ``stage_changed`` event, or None.
    """

    first = next(
        (event for event in events if event.event_type == ApplicationEventType.STAGE_CHANGED),
        None,
    )
    return _stage(first.from_stage) if first is not None else None


async def load_histories(
    session: AsyncSession, filters: ApplicationFilters, *, as_of: datetime
) -> list[TrackedHistory]:
    """Load the applications in scope and their stage paths with one query.

    The applications, their jobs and sources and their events are read by a single
    statement (events outer-joined), so they come from one snapshot: a concurrent
    archive or edit cannot drop the events of an application in scope. The statement
    computes each history's replay cut (the first sequence recorded after ``as_of``,
    see :func:`replayed_prefix`) and only returns the events before it, plus, for a
    history without a ``tracked`` event, the later stage and applied-date changes its
    starting stage and applied date are read from; a past report does not read the
    rest of the timeline.

    Args:
        session: Active async DB session.
        filters: Scope filters (the semantics of ``GET /applications``).
        as_of: Applications tracked and events recorded after it are ignored.

    Returns:
        One history per application, by ascending id.
    """

    moment = as_utc(as_of)
    conditions = [*build_conditions(filters, now=moment), Application.created_at <= moment]
    later = aliased(ApplicationEvent)
    cut = (
        select(func.min(later.sequence))
        .where(later.application_id == Application.id, later.created_at > moment)
        .scalar_subquery()
    )
    tracked = aliased(ApplicationEvent)
    has_start = (
        select(tracked.id)
        .where(
            tracked.application_id == Application.id,
            tracked.event_type == ApplicationEventType.TRACKED.value,
        )
        .exists()
    )
    wanted = or_(
        cut.is_(None),
        ApplicationEvent.sequence < cut,
        and_(
            ~has_start,
            ApplicationEvent.event_type.in_(
                [ApplicationEventType.STAGE_CHANGED.value, ApplicationEventType.UPDATED.value]
            ),
        ),
    )
    rows = await session.execute(
        select(
            Application.id,
            Application.job_id,
            Application.stage,
            Application.applied_at,
            Application.created_at,
            Job.title,
            Job.company,
            Job.location,
            Job.score,
            Job.salary_currency,
            SourceConfig.source_type,
            cut.label("replay_cut"),
            ApplicationEvent.sequence,
            ApplicationEvent.event_type,
            ApplicationEvent.from_stage,
            ApplicationEvent.to_stage,
            ApplicationEvent.created_at,
            ApplicationEvent.changes,
        )
        .select_from(Application)
        .join(Job, Job.id == Application.job_id)
        .outerjoin(SourceConfig, SourceConfig.id == Job.source_config_id)
        .outerjoin(
            ApplicationEvent, and_(ApplicationEvent.application_id == Application.id, wanted)
        )
        .where(*conditions)
        .order_by(Application.id.asc(), ApplicationEvent.sequence.asc())
    )
    grouped: dict[int, tuple[tuple[Any, ...], int | None, list[TimelineEvent]]] = {}
    for row in rows.tuples():
        head = tuple(row[:11])
        _, _, loaded = grouped.setdefault(head[0], (head, row[11], []))
        if row[12] is not None:
            loaded.append(TimelineEvent(*row[12:]))
    histories: list[TrackedHistory] = []
    for head, replay_cut, loaded in grouped.values():
        (application_id, job_id, stage, applied_at, created_at, title, company) = head[:7]
        location, score, salary_currency, source_type = head[7:]
        created = as_utc(created_at)
        own = replayed_prefix(loaded, replay_cut)
        # The applied date as the timeline recorded it up to as_of (a later PATCH that
        # backdates it does not rewrite a past report).
        applied_at, applied_margin = applied_date(loaded, len(own), applied_at)
        has_tracked = any(
            event.event_type == ApplicationEventType.TRACKED.value for event in loaded
        )
        first_stage = None if has_tracked else initial_stage(loaded)
        histories.append(
            TrackedHistory(
                application_id=application_id,
                job_id=job_id,
                title=title,
                company=company,
                location=location,
                score=score,
                pay_stated=salary_currency is not None,
                source=source_type,
                created_at=created,
                applied_at=as_utc(applied_at) if applied_at is not None else None,
                entries=stage_path(
                    ((event.event_type, event.to_stage, event.created_at) for event in own),
                    fallback=(_stage(stage) or ApplicationStage.SAVED, created),
                    start=(first_stage, created) if first_stage is not None else None,
                ),
                last_activity_at=max((as_utc(event.created_at) for event in own), default=created),
                applied_at_margin=applied_margin,
            )
        )
    return histories


async def application_analytics(
    session: AsyncSession, filters: ApplicationFilters, options: AnalyticsOptions
) -> ApplicationAnalyticsRead:
    """Compute the analytics report for the applications matching ``filters``.

    Args:
        session: Active async DB session.
        filters: Scope filters shared with the list, board and export endpoints.
        options: Reference instant, cohort zone, stale threshold and list sizes.

    Returns:
        The report.
    """

    histories = await load_histories(session, filters, as_of=options.as_of)
    return build_report(histories, filters=filters, options=options)
