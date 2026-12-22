"""Interview rounds of tracked applications: scheduling, outcomes and agenda windows.

An interview belongs to one tracked application and records a round: its ``kind``
(``recruiter_screen``, ``phone``, ``technical``, ``take_home``, ``onsite``, ``panel``,
``final``, ``other``), its start as a UTC instant plus the IANA time zone it was
scheduled in, a duration, a location and/or meeting link, interviewers from the
contacts book, a ``status`` and an ``outcome``. Scheduling, updating and deleting an
interview append ``interview_scheduled`` / ``interview_updated`` / ``interview_deleted``
events to the application's timeline (so a write that loses a race is a ``409`` like a
stage move) and bump the interview's ``sequence`` (its iCalendar ``SEQUENCE``).

Scheduling an interview never moves the application's stage: views carry a
:class:`StageSuggestion` (for example ``applied → interview``) that the user applies
with ``PATCH /applications/{id}`` if they agree. Local bookkeeping only: nothing here
books a meeting, sends an invitation or touches the network.
"""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta, tzinfo
from enum import StrEnum
from typing import Any

from sqlalchemy import ColumnElement, Select, case, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from autoapply_agent.db.models import (
    Application,
    ApplicationEvent,
    Contact,
    Interview,
    InterviewInterviewer,
    InterviewKind,
    InterviewOutcome,
    InterviewStatus,
    Job,
)
from autoapply_agent.services.application_stages import (
    PIPELINE_ORDER,
    ApplicationStage,
    allowed_next_stages,
)
from autoapply_agent.services.application_tracker import (
    ApplicationEventType,
    begin_application_write,
    record_application_event,
)
from autoapply_agent.services.cron import CronError, load_zone
from autoapply_agent.services.job_export import rfc3339
from autoapply_agent.services.job_search import as_utc

MAX_ROUND = 50
MIN_DURATION_MINUTES = 1
MAX_DURATION_MINUTES = 10_080
"""Seven days: long enough for a take-home window."""
DEFAULT_DURATION_MINUTES = 60
MAX_INTERVIEWERS = 20
MAX_INTERVIEW_NOTES_CHARS = 10_000
MAX_WINDOW_DAYS = 366
EARLIEST_START = datetime(2000, 1, 1, tzinfo=UTC)
MAX_START_AHEAD = timedelta(days=730)
ACTIVE_STATUSES: tuple[InterviewStatus, ...] = (
    InterviewStatus.SCHEDULED,
    InterviewStatus.RESCHEDULED,
)
"""Statuses of interviews that are still on the calendar (``when=upcoming``)."""
_DECIDED_OUTCOMES: dict[InterviewOutcome, frozenset[InterviewStatus]] = {
    InterviewOutcome.ADVANCED: frozenset({InterviewStatus.COMPLETED}),
    InterviewOutcome.OFFER: frozenset({InterviewStatus.COMPLETED}),
    InterviewOutcome.REJECTED: frozenset(
        {InterviewStatus.COMPLETED, InterviewStatus.CANCELLED, InterviewStatus.NO_SHOW}
    ),
}
# Fields an update records in the timeline (``notes`` is an editable scratchpad).
_RECORDED_FIELDS: tuple[str, ...] = (
    "round",
    "kind",
    "title",
    "starts_at",
    "timezone",
    "duration_minutes",
    "location",
    "meeting_url",
    "status",
    "outcome",
)


class InterviewWhen(StrEnum):
    """Time scope of an interview list.

    ``upcoming``: starting now or later and still on the calendar (``scheduled`` or
    ``rescheduled``), soonest first; ``past``: started before now (any status), most
    recent first; ``all``: every interview, earliest first.
    """

    UPCOMING = "upcoming"
    PAST = "past"
    ALL = "all"


class InterviewerNotFoundError(LookupError):
    """An interviewer contact id does not exist."""

    def __init__(self, contact_id: int) -> None:
        self.contact_id = contact_id
        super().__init__(f"interviewer contact {contact_id} not found")


class InterviewNotFoundError(LookupError):
    """The interview is gone: another request deleted it after it was loaded."""


class LocalTimeError(ValueError):
    """A local start time does not exist in its time zone (a daylight-saving gap)."""


class StartTimeError(ValueError):
    """A requested start that cannot be stored (answered with a ``422``).

    Attributes:
        field: The request field at fault (``starts_at`` or ``timezone``).
        error_type: Stable error type (``local_time_nonexistent``, ``starts_at_range`` ...).
        zone_name: The time zone the start was read in.
    """

    def __init__(self, field: str, error_type: str, message: str, *, zone_name: str) -> None:
        self.field = field
        self.error_type = error_type
        self.zone_name = zone_name
        super().__init__(message)


class RoundLimitError(ValueError):
    """The application already has round :data:`MAX_ROUND`; the next one needs a number."""


class OutcomeStatusError(ValueError):
    """The interview's outcome cannot be recorded with its status (see :func:`outcome_problem`)."""


@dataclass(slots=True, frozen=True)
class StageSuggestion:
    """A stage move the interview suggests; the tracker never performs it on its own.

    Attributes:
        current_stage: The application's stage now.
        suggested_stage: Where the interview suggests it should be.
        path: Legal moves from ``current_stage`` to ``suggested_stage``, one
            ``PATCH /applications/{id}`` each.
    """

    current_stage: ApplicationStage
    suggested_stage: ApplicationStage
    path: tuple[ApplicationStage, ...]


@dataclass(slots=True, frozen=True)
class InterviewFilters:
    """Filters shared by ``GET /interviews``, its export and calendar, and MCP.

    Attributes:
        when: Time scope (see :class:`InterviewWhen`).
        days: Optional window in calendar days of ``zone``, today included: upcoming
            ends at the start of day ``today + days``, past starts at the start of day
            ``today - days + 1``, all does both.
        zone: Time zone whose calendar days ``days`` counts.
        statuses: Keep these statuses only (empty keeps all).
        kinds: Keep these kinds only.
        outcomes: Keep these outcomes only.
        application_id: Only this application's interviews.
        contact_id: Only interviews this contact is an interviewer on.
        include_archived: Whether interviews of archived applications are included.
    """

    when: InterviewWhen = InterviewWhen.UPCOMING
    days: int | None = None
    zone: tzinfo = UTC
    statuses: tuple[InterviewStatus, ...] = ()
    kinds: tuple[InterviewKind, ...] = ()
    outcomes: tuple[InterviewOutcome, ...] = ()
    application_id: int | None = None
    contact_id: int | None = None
    include_archived: bool = False


@dataclass(slots=True, frozen=True)
class InterviewRecord:
    """An interview with its application, the job it tracks and its interviewers."""

    interview: Interview
    application: Application
    job: Job
    interviewers: list[Contact]


@dataclass(slots=True, frozen=True)
class InterviewPage:
    """One page of interviews, the total number of matches and the time window used."""

    total: int
    window_start: datetime | None
    window_end: datetime | None
    items: list[InterviewRecord]


# ---------------------------------------------------------------------------
# Time handling
# ---------------------------------------------------------------------------


def zone_named(name: str) -> tzinfo:
    """The time zone called ``name``; ``UTC`` needs no time zone database.

    Raises:
        CronError: If ``name`` is not a known IANA time zone.
    """

    return UTC if name == "UTC" else load_zone(name)


def resolve_start(value: datetime, zone: tzinfo) -> datetime:
    """Turn a requested start into an aware UTC instant.

    A value with a UTC offset is that instant. A value without one is a wall-clock time
    in ``zone``: a repeated time (the hour clocks fall back) is its first occurrence, a
    skipped time (the hour clocks spring forward) is refused.

    Raises:
        LocalTimeError: If the local time does not exist in ``zone``.
        OverflowError: If the instant is outside the supported range.
    """

    if value.tzinfo is not None and value.utcoffset() is not None:
        return value.astimezone(UTC)
    local = value.replace(tzinfo=zone, fold=0)
    instant = local.astimezone(UTC)
    if instant.astimezone(zone).replace(tzinfo=None) != value.replace(tzinfo=None, fold=0):
        raise LocalTimeError(
            f"{value.replace(tzinfo=None).isoformat(timespec='minutes')} does not exist in "
            f"{zone} (clocks spring forward); pick another time or give a UTC offset"
        )
    return instant


def checked_start(value: datetime, zone_name: str, *, now: datetime) -> datetime:
    """Resolve a requested start in ``zone_name`` (see :func:`resolve_start`) and bound it.

    Args:
        value: Requested start (with or without a UTC offset).
        zone_name: IANA zone a start without an offset is read in.
        now: Current time (the latest start is ``now`` + :data:`MAX_START_AHEAD`).

    Returns:
        The start as an aware UTC instant.

    Raises:
        StartTimeError: For an unknown zone, a skipped local time or an out-of-range start.
    """

    try:
        zone = zone_named(zone_name)
    except CronError as exc:
        raise StartTimeError(
            "timezone", "timezone_invalid", str(exc), zone_name=zone_name
        ) from None
    try:
        instant = resolve_start(value, zone)
    except LocalTimeError as exc:
        raise StartTimeError(
            "starts_at", "local_time_nonexistent", str(exc), zone_name=zone_name
        ) from None
    except OverflowError:
        raise StartTimeError(
            "starts_at",
            "datetime_utc_range",
            "Datetime is outside the supported range",
            zone_name=zone_name,
        ) from None
    if instant < EARLIEST_START or instant > as_utc(now) + MAX_START_AHEAD:
        raise StartTimeError(
            "starts_at",
            "starts_at_range",
            f"starts_at must be between 2000-01-01 and {MAX_START_AHEAD.days} days from now",
            zone_name=zone_name,
        )
    return instant


def ends_at(interview: Interview) -> datetime:
    """The interview's end instant (UTC)."""

    return as_utc(interview.starts_at) + timedelta(minutes=interview.duration_minutes)


def zone_of(interview: Interview) -> tzinfo:
    """The interview's time zone (UTC if this machine's tz database lacks it)."""

    try:
        return zone_named(interview.timezone)
    except CronError:
        return UTC


def local_iso(instant: datetime, zone: tzinfo) -> str:
    """ISO 8601 wall-clock time of ``instant`` in ``zone`` with its UTC offset.

    Minutes for whole-minute times (``2026-12-10T10:00-08:00``), otherwise the full
    precision of the start, so a 10:00:45 start never reads as 10:00.
    """

    local = as_utc(instant).astimezone(zone)
    whole_minute = local.second == 0 and local.microsecond == 0
    return local.isoformat(timespec="minutes" if whole_minute else "auto")


def day_start(now: datetime, zone: tzinfo, offset_days: int) -> datetime:
    """UTC instant at which local calendar day ``today + offset_days`` starts in ``zone``.

    Days are calendar days, so a window keeps whole local days across a daylight-saving
    change (a "7-day" window is then 167 or 169 hours long).
    """

    today = as_utc(now).astimezone(zone).date()
    local_midnight = datetime.combine(today + timedelta(days=offset_days), time(0), tzinfo=zone)
    return local_midnight.astimezone(UTC)


def interview_window(
    when: InterviewWhen, now: datetime, *, days: int | None, zone: tzinfo
) -> tuple[datetime | None, datetime | None]:
    """``[start, end)`` bounds of ``starts_at`` for a list (None: unbounded)."""

    moment = as_utc(now)
    past_start = day_start(moment, zone, 1 - days) if days is not None else None
    future_end = day_start(moment, zone, days) if days is not None else None
    if when is InterviewWhen.UPCOMING:
        return moment, future_end
    if when is InterviewWhen.PAST:
        return past_start, moment
    return past_start, future_end


# ---------------------------------------------------------------------------
# Rules
# ---------------------------------------------------------------------------


def outcome_problem(status: InterviewStatus, outcome: InterviewOutcome) -> str | None:
    """Why ``outcome`` cannot be recorded with ``status``, or None when consistent."""

    allowed = _DECIDED_OUTCOMES.get(outcome)
    if allowed is None or status in allowed:
        return None
    needed = " or ".join(sorted(item.value for item in allowed))
    return f"outcome {outcome.value} needs status {needed} (the interview is {status.value})"


def _stage_path(
    current: ApplicationStage, target: ApplicationStage
) -> tuple[ApplicationStage, ...] | None:
    """Shortest sequence of legal moves from ``current`` to ``target`` (None if none)."""

    queue: deque[tuple[ApplicationStage, tuple[ApplicationStage, ...]]] = deque([(current, ())])
    seen = {current}
    while queue:
        stage, path = queue.popleft()
        for following in allowed_next_stages(stage):
            if following in seen:
                continue
            if following is target:
                return (*path, following)
            seen.add(following)
            queue.append((following, (*path, following)))
    return None


def stage_suggestion(
    stage: ApplicationStage, status: InterviewStatus, outcome: InterviewOutcome
) -> StageSuggestion | None:
    """The stage an interview suggests for its application, if it is not there yet.

    ``offer`` and ``rejected`` outcomes suggest ``offer`` / ``rejected``; any other
    interview that is scheduled, rescheduled or completed suggests ``interview``.
    Final stages and stages already at or past the suggestion get None.
    """

    if not allowed_next_stages(stage):
        return None
    if outcome is InterviewOutcome.OFFER:
        target = ApplicationStage.OFFER
    elif outcome is InterviewOutcome.REJECTED:
        target = ApplicationStage.REJECTED
    elif status in (*ACTIVE_STATUSES, InterviewStatus.COMPLETED):
        target = ApplicationStage.INTERVIEW
    else:
        return None
    if target is not ApplicationStage.REJECTED and (
        PIPELINE_ORDER.index(stage) >= PIPELINE_ORDER.index(target)
    ):
        return None
    path = _stage_path(stage, target)
    return None if path is None else StageSuggestion(stage, target, path)


def suggestion_for(record: InterviewRecord) -> StageSuggestion | None:
    """:func:`stage_suggestion` of a loaded interview."""

    return stage_suggestion(
        ApplicationStage(record.application.stage),
        InterviewStatus(record.interview.status),
        InterviewOutcome(record.interview.outcome),
    )


# ---------------------------------------------------------------------------
# Reads (shared with the read-only MCP tools)
# ---------------------------------------------------------------------------


def _conditions(
    filters: InterviewFilters, start: datetime | None, end: datetime | None
) -> list[ColumnElement[bool]]:
    """SQL conditions over ``interviews`` joined to ``applications``."""

    conditions: list[ColumnElement[bool]] = []
    if start is not None:
        conditions.append(Interview.starts_at >= start)
    if end is not None:
        conditions.append(Interview.starts_at < end)
    statuses = filters.statuses
    if filters.when is InterviewWhen.UPCOMING:
        statuses = tuple(item for item in statuses or ACTIVE_STATUSES if item in ACTIVE_STATUSES)
        if not statuses:
            conditions.append(Interview.id.is_(None))
    if statuses:
        conditions.append(Interview.status.in_([item.value for item in statuses]))
    if filters.kinds:
        conditions.append(Interview.kind.in_([item.value for item in filters.kinds]))
    if filters.outcomes:
        conditions.append(Interview.outcome.in_([item.value for item in filters.outcomes]))
    if filters.application_id is not None:
        conditions.append(Interview.application_id == filters.application_id)
    if filters.contact_id is not None:
        conditions.append(
            select(InterviewInterviewer.id)
            .where(
                InterviewInterviewer.interview_id == Interview.id,
                InterviewInterviewer.contact_id == filters.contact_id,
            )
            .exists()
        )
    if not filters.include_archived:
        conditions.append(Application.archived.is_(False))
    return conditions


@dataclass(frozen=True, slots=True)
class AvailabilityWindow:
    """A maximal interview-free interval in UTC, excluding its end."""

    starts_at: datetime
    ends_at: datetime


async def interview_availability(
    session: AsyncSession, *, start: datetime, end: datetime, duration_minutes: int
) -> list[AvailabilityWindow]:
    """Subtract active rounds from a validated UTC range, keeping exact fits."""

    minimum = timedelta(minutes=duration_minutes)
    if end - start < minimum:
        return []

    # Include rounds already in progress without scanning the entire interview history.
    earliest = start - timedelta(minutes=MAX_DURATION_MINUTES)
    filters = InterviewFilters(when=InterviewWhen.ALL, statuses=ACTIVE_STATUSES)
    statement = (
        select(Interview)
        .options(load_only(Interview.starts_at, Interview.duration_minutes))
        .join(Application, Application.id == Interview.application_id)
        .where(*_conditions(filters, earliest, end))
        .order_by(Interview.starts_at)
    )
    windows: list[AvailabilityWindow] = []
    cursor = start
    for interview in await session.scalars(statement):
        busy_start = as_utc(interview.starts_at)
        if busy_start - cursor >= minimum:
            windows.append(AvailabilityWindow(cursor, busy_start))
        cursor = max(cursor, ends_at(interview))
        if cursor >= end:
            return windows
    if end - cursor >= minimum:
        windows.append(AvailabilityWindow(cursor, end))
    return windows


async def interviewers_of(
    session: AsyncSession, interview_ids: Sequence[int]
) -> dict[int, list[Contact]]:
    """Interviewer contacts of each interview, in the order they were listed."""

    if not interview_ids:
        return {}
    rows = await session.execute(
        select(InterviewInterviewer.interview_id, Contact)
        .join(Contact, Contact.id == InterviewInterviewer.contact_id)
        .where(InterviewInterviewer.interview_id.in_(interview_ids))
        .order_by(InterviewInterviewer.id.asc())
    )
    interviewers: dict[int, list[Contact]] = defaultdict(list)
    for interview_id, contact in rows.tuples():
        interviewers[int(interview_id)].append(contact)
    return dict(interviewers)


async def _records(
    session: AsyncSession, rows: Sequence[tuple[Interview, Application, Job]]
) -> list[InterviewRecord]:
    """Attach interviewers to ``(interview, application, job)`` rows."""

    interviewers = await interviewers_of(session, [row[0].id for row in rows])
    return [
        InterviewRecord(interview, application, job, interviewers.get(interview.id, []))
        for interview, application, job in rows
    ]


def _select() -> Select[tuple[Interview, Application, Job]]:
    """``SELECT interviews, applications, jobs`` joined on the tracked application."""

    return (
        select(Interview, Application, Job)
        .join(Application, Application.id == Interview.application_id)
        .join(Job, Job.id == Application.job_id)
    )


async def get_interview(session: AsyncSession, interview_id: int) -> InterviewRecord | None:
    """Load one interview with its application, job and interviewers, or None."""

    row = (await session.execute(_select().where(Interview.id == interview_id))).first()
    if row is None:
        return None
    return (await _records(session, [(row[0], row[1], row[2])]))[0]


async def list_interviews(
    session: AsyncSession,
    filters: InterviewFilters,
    *,
    now: datetime,
    limit: int | None,
    offset: int = 0,
    nearest_first: bool = False,
) -> InterviewPage:
    """Return one page of matching interviews, the total and the window applied.

    Args:
        session: Active async DB session.
        filters: Requested filters.
        now: Reference time of ``when`` and ``days``.
        limit: Maximum number of interviews (None: all).
        offset: Number of matches to skip.
        nearest_first: Upcoming rounds soonest first, then past rounds most recent
            first, whatever ``when`` is (the calendar feed: its cap drops the oldest
            history and the most distant rounds, never the next ones).

    Returns:
        Page ordered soonest first (``past``: most recent first); ``id`` breaks ties.
    """

    start, end = interview_window(filters.when, now, days=filters.days, zone=filters.zone)
    conditions = _conditions(filters, start, end)
    total = await session.scalar(
        select(func.count())
        .select_from(Interview)
        .join(Application, Application.id == Interview.application_id)
        .where(*conditions)
    )
    moment = as_utc(now)
    if nearest_first:
        upcoming = Interview.starts_at >= moment
        order: tuple[ColumnElement[Any], ...] = (
            case((upcoming, 0), else_=1).asc(),
            case((upcoming, Interview.starts_at), else_=None).asc(),
            Interview.starts_at.desc(),
            Interview.id.asc(),
        )
    elif filters.when is InterviewWhen.PAST:
        order = (Interview.starts_at.desc(), Interview.id.desc())
    else:
        order = (Interview.starts_at.asc(), Interview.id.asc())
    statement = _select().where(*conditions).order_by(*order).offset(offset)
    if limit is not None:
        statement = statement.limit(limit)
    rows = (await session.execute(statement)).tuples().all()
    return InterviewPage(
        total=int(total or 0),
        window_start=start,
        window_end=end,
        items=await _records(session, [(row[0], row[1], row[2]) for row in rows]),
    )


async def next_round(session: AsyncSession, application_id: int) -> int:
    """One past the application's highest round (1 for its first interview).

    Raises:
        RoundLimitError: If the application already has round :data:`MAX_ROUND`.
    """

    highest = int(
        await session.scalar(
            select(func.max(Interview.round)).where(Interview.application_id == application_id)
        )
        or 0
    )
    if highest >= MAX_ROUND:
        raise RoundLimitError(
            f"the application already has round {MAX_ROUND}; send an explicit round (1-{MAX_ROUND})"
        )
    return highest + 1


# ---------------------------------------------------------------------------
# Writes (the caller commits)
# ---------------------------------------------------------------------------


async def _interviewer_contacts(session: AsyncSession, contact_ids: Sequence[int]) -> list[Contact]:
    """Load interviewer contacts in the requested order.

    Raises:
        InterviewerNotFoundError: For the first id that does not exist.
    """

    if not contact_ids:
        return []
    found = {
        contact.id: contact
        for contact in await session.scalars(select(Contact).where(Contact.id.in_(contact_ids)))
    }
    for contact_id in contact_ids:
        if contact_id not in found:
            raise InterviewerNotFoundError(contact_id)
    return [found[contact_id] for contact_id in contact_ids]


async def _reload_interview(session: AsyncSession, interview: Interview) -> None:
    """Re-read ``interview`` after :func:`begin_application_write` took the revision.

    Raises:
        InterviewNotFoundError: If another request deleted it since it was loaded.
    """

    fresh = await session.scalar(
        select(Interview)
        .where(Interview.id == interview.id)
        .execution_options(populate_existing=True)
    )
    if fresh is None:
        raise InterviewNotFoundError(interview.id)


async def _set_interviewers(
    session: AsyncSession, interview: Interview, contacts: Sequence[Contact]
) -> None:
    """Replace the interview's interviewer rows with ``contacts`` (in order).

    Raises:
        InterviewerNotFoundError: If a contact was deleted before the rows were written.
    """

    await session.execute(
        delete(InterviewInterviewer).where(InterviewInterviewer.interview_id == interview.id)
    )
    for contact in contacts:
        session.add(InterviewInterviewer(interview_id=interview.id, contact_id=contact.id))
    await session.flush()
    if not contacts:
        return
    # Checked after the INSERTs, inside the write: a contact deleted before them is seen
    # here, and a delete after them counts these rows (see contacts.delete_contact).
    ids = [contact.id for contact in contacts]
    present = set(await session.scalars(select(Contact.id).where(Contact.id.in_(ids))))
    for contact_id in ids:
        if contact_id not in present:
            raise InterviewerNotFoundError(contact_id)


def _recorded_value(value: Any) -> Any:
    """JSON-friendly value of a recorded field for an event's ``changes``."""

    if isinstance(value, datetime):
        return rfc3339(value)
    return value


async def schedule_interview(
    session: AsyncSession,
    application: Application,
    values: dict[str, Any],
    *,
    now: datetime,
) -> tuple[Interview, list[Contact], ApplicationEvent]:
    """Record a new interview round of ``application``.

    Args:
        session: Active async DB session.
        application: Tracked application the interview belongs to.
        values: Validated fields; ``starts_at`` is an aware UTC instant, ``round``
            defaults to one past the highest round so far, ``interviewer_contact_ids``
            lists existing contact ids.
        now: Current time.

    Returns:
        The interview, its interviewer contacts and the ``interview_scheduled`` event.

    Raises:
        InterviewerNotFoundError: If an interviewer id does not exist.
        sqlalchemy.exc.IntegrityError: When flushed, if another request changed the
            application meanwhile.
    """

    revision = await begin_application_write(session, application)
    contacts = await _interviewer_contacts(session, values.get("interviewer_contact_ids") or [])
    interview = Interview(
        application_id=application.id,
        round=values.get("round") or await next_round(session, application.id),
        kind=InterviewKind(values["kind"]).value,
        title=values.get("title"),
        starts_at=as_utc(values["starts_at"]),
        timezone=values["timezone"],
        duration_minutes=values["duration_minutes"],
        location=values.get("location"),
        meeting_url=values.get("meeting_url"),
        status=InterviewStatus(values["status"]).value,
        outcome=InterviewOutcome(values["outcome"]).value,
        notes=values.get("notes"),
        sequence=0,
        created_at=now,
        updated_at=now,
    )
    session.add(interview)
    await session.flush()
    await _set_interviewers(session, interview, contacts)
    # Every recorded field's initial value, so later {from, to} changes and a deletion
    # never leave the timeline without the starting point.
    changes: dict[str, Any] = {"interview_id": interview.id}
    for name in _RECORDED_FIELDS:
        value = getattr(interview, name)
        if value is not None:
            changes[name] = _recorded_value(value)
    if contacts:
        changes["interviewer_contact_ids"] = [contact.id for contact in contacts]
    event = await record_application_event(
        session,
        application,
        ApplicationEventType.INTERVIEW_SCHEDULED,
        sequence=revision + 1,
        now=now,
        changes=changes,
    )
    return interview, contacts, event


async def update_interview(
    session: AsyncSession,
    interview: Interview,
    application: Application,
    values: dict[str, Any],
    *,
    now: datetime,
) -> tuple[list[Contact], ApplicationEvent | None]:
    """Apply the sent fields to an interview and record what changed.

    Changes to the time, place, status, outcome, round, kind, title or interviewers
    append one ``interview_updated`` event (``{field: {from, to}}``) and bump
    ``sequence``; editing ``notes`` alone records nothing.

    Args:
        session: Active async DB session.
        interview: Interview to update.
        application: Its application.
        values: Validated sent fields; a ``starts_at`` without an offset is read in the
            sent ``timezone``, else in the interview's zone as re-read here.
        now: Current time.

    Returns:
        The interviewers after the update and the event (None when nothing recorded).

    Raises:
        InterviewNotFoundError: If another request deleted the interview meanwhile.
        StartTimeError: If ``starts_at`` cannot be stored.
        OutcomeStatusError: If the resulting outcome does not fit the resulting status.
        InterviewerNotFoundError: If an interviewer id does not exist.
        sqlalchemy.exc.IntegrityError: When flushed, if another request changed the
            application meanwhile.
    """

    revision = await begin_application_write(session, application)
    await _reload_interview(session, interview)
    if "starts_at" in values:
        # Read the zone only now: it is the one the revision taken above describes.
        zone_name = values.get("timezone") or interview.timezone
        values = {**values, "starts_at": checked_start(values["starts_at"], zone_name, now=now)}
    problem = outcome_problem(
        InterviewStatus(values.get("status", interview.status)),
        InterviewOutcome(values.get("outcome", interview.outcome)),
    )
    if problem is not None:
        raise OutcomeStatusError(problem)
    current = (await interviewers_of(session, [interview.id])).get(interview.id, [])
    contacts = current
    changes: dict[str, Any] = {}
    for name in _RECORDED_FIELDS:
        if name not in values:
            continue
        before = getattr(interview, name)
        after = values[name]
        if name == "starts_at":
            before, after = as_utc(before), as_utc(after)
        if before != after:
            changes[name] = {
                "from": _recorded_value(before),
                "to": _recorded_value(after),
            }
            setattr(interview, name, after)
    if "interviewer_contact_ids" in values:
        requested = list(values["interviewer_contact_ids"])
        if requested != [contact.id for contact in current]:
            contacts = await _interviewer_contacts(session, requested)
            changes["interviewer_contact_ids"] = {
                "from": [contact.id for contact in current],
                "to": requested,
            }
            await _set_interviewers(session, interview, contacts)
    notes_changed = "notes" in values and values["notes"] != interview.notes
    if notes_changed:
        interview.notes = values["notes"]
    if not changes:
        if notes_changed:
            interview.updated_at = now
        return contacts, None
    interview.sequence += 1
    interview.updated_at = now
    event = await record_application_event(
        session,
        application,
        ApplicationEventType.INTERVIEW_UPDATED,
        sequence=revision + 1,
        now=now,
        changes={"interview_id": interview.id, **changes},
    )
    return contacts, event


async def delete_interview(
    session: AsyncSession, interview: Interview, application: Application, *, now: datetime
) -> ApplicationEvent:
    """Delete an interview (and its interviewer rows) and record ``interview_deleted``.

    Prefer ``status=cancelled`` for an interview that was called off: it stays in the
    history and calendar subscribers see the cancellation. Delete entries made by
    mistake.

    Raises:
        InterviewNotFoundError: If another request deleted the interview meanwhile.
        sqlalchemy.exc.IntegrityError: When flushed, if another request changed the
            application meanwhile.
    """

    revision = await begin_application_write(session, application)
    await _reload_interview(session, interview)
    changes = {
        "interview_id": interview.id,
        "round": interview.round,
        "kind": interview.kind,
        "starts_at": rfc3339(interview.starts_at),
        "status": interview.status,
        "outcome": interview.outcome,
    }
    await session.execute(
        delete(InterviewInterviewer).where(InterviewInterviewer.interview_id == interview.id)
    )
    await session.execute(delete(Interview).where(Interview.id == interview.id))
    session.expunge(interview)
    return await record_application_event(
        session,
        application,
        ApplicationEventType.INTERVIEW_DELETED,
        sequence=revision + 1,
        now=now,
        changes=changes,
    )
