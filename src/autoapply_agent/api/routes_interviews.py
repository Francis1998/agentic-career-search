"""Interview round routes: schedule, record and subscribe to the interviews of applications.

``POST /applications/{id}/interviews`` records a round (kind, start in an IANA time zone,
duration, place or meeting link, interviewers from ``/contacts``, status, outcome);
``/interviews`` lists them across applications (``when=upcoming|past|all`` with an
optional window of calendar days), exports them as CSV or JSON and publishes them as an
iCalendar feed. Every change is recorded in the application's timeline. Scheduling an
interview never moves the application's stage: each interview carries a
``stage_suggestion`` the user applies with ``PATCH /applications/{id}``. Local
bookkeeping only: nothing books a meeting or sends an invitation.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal, NoReturn

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response, status
from pydantic import AfterValidator, AwareDatetime, BeforeValidator
from sqlalchemy.ext.asyncio import AsyncSession

from autoapply_agent.api.deps import Clock, get_clock, get_session, get_settings
from autoapply_agent.api.tracker_common import (
    APPLICATION_NOT_FOUND,
    WRITE_CONFLICT,
    commit_or_conflict,
    invalid,
    load_application,
)
from autoapply_agent.core.config import Settings
from autoapply_agent.db.models import (
    SQLITE_MAX_INTEGER,
    InterviewKind,
    InterviewOutcome,
    InterviewStatus,
)
from autoapply_agent.schemas.interviews import InterviewCreate, InterviewRead, InterviewUpdate
from autoapply_agent.services.cron import CronError
from autoapply_agent.services.interview_export import (
    render_interview_calendar,
    render_interviews_csv,
    render_interviews_json,
)
from autoapply_agent.services.interviews import (
    EARLIEST_START,
    MAX_DURATION_MINUTES,
    MAX_WINDOW_DAYS,
    MIN_DURATION_MINUTES,
    AvailabilityWindow,
    InterviewerNotFoundError,
    InterviewFilters,
    InterviewNotFoundError,
    InterviewRecord,
    InterviewWhen,
    OutcomeStatusError,
    RoundLimitError,
    StartTimeError,
    checked_start,
    delete_interview,
    get_interview,
    interview_availability,
    list_interviews,
    schedule_interview,
    update_interview,
    zone_named,
)
from autoapply_agent.services.job_export import rfc3339

router = APIRouter(tags=["interviews"])
logger = logging.getLogger(__name__)

ApplicationId = Annotated[int, Path(ge=1, le=SQLITE_MAX_INTEGER)]
InterviewId = Annotated[int, Path(ge=1, le=SQLITE_MAX_INTEGER)]
EXPORT_MEDIA_TYPES: dict[str, str] = {
    "csv": "text/csv; charset=utf-8",
    "json": "application/json",
}
ICS_MEDIA_TYPE = "text/calendar; charset=utf-8"
_INTERVIEW_NOT_FOUND: dict[int | str, dict[str, Any]] = {
    404: {"description": "Interview not found"}
}
_WHEN_DESCRIPTION = (
    "upcoming: starts now or later and is scheduled or rescheduled (soonest first); past: "
    "started before now, any status (most recent first); all: every interview (earliest "
    "first)."
)


class InterviewQuery:
    """Filter parameters shared by the interview list, export and calendar."""

    def __init__(
        self,
        days: int | None = Query(
            default=None,
            ge=1,
            le=MAX_WINDOW_DAYS,
            description="Window in calendar days of timezone, today included: upcoming "
            "ends at the start of day today+days, past starts at the start of day "
            "today-days+1.",
        ),
        timezone: str = Query(
            default="UTC", max_length=64, description="IANA time zone whose days count."
        ),
        status: list[InterviewStatus] | None = Query(
            default=None, description="Keep these statuses (repeat for several)."
        ),
        kind: list[InterviewKind] | None = Query(default=None, description="Keep these kinds."),
        outcome: list[InterviewOutcome] | None = Query(
            default=None, description="Keep these outcomes."
        ),
        application_id: int | None = Query(
            default=None, ge=1, le=SQLITE_MAX_INTEGER, description="One application's rounds."
        ),
        contact_id: int | None = Query(
            default=None,
            ge=1,
            le=SQLITE_MAX_INTEGER,
            description="Interviews this contact is an interviewer on.",
        ),
        include_archived: bool = Query(
            default=False, description="Include interviews of archived applications."
        ),
    ) -> None:
        self.days = days
        self.timezone = timezone
        self.statuses = tuple(dict.fromkeys(status or ()))
        self.kinds = tuple(dict.fromkeys(kind or ()))
        self.outcomes = tuple(dict.fromkeys(outcome or ()))
        self.application_id = application_id
        self.contact_id = contact_id
        self.include_archived = include_archived

    def filters(self, when: InterviewWhen) -> InterviewFilters:
        """The service filters for ``when`` (``422`` for an unknown time zone)."""

        try:
            zone = zone_named(self.timezone)
        except CronError as exc:
            invalid(("query", "timezone"), "timezone_invalid", str(exc), self.timezone)
        return InterviewFilters(
            when=when,
            days=self.days,
            zone=zone,
            statuses=self.statuses,
            kinds=self.kinds,
            outcomes=self.outcomes,
            application_id=self.application_id,
            contact_id=self.contact_id,
            include_archived=self.include_archived,
        )


def _start_invalid(exc: StartTimeError, value: datetime | None) -> NoReturn:
    """Raise the ``422`` of a start that cannot be stored (reads no ORM state)."""

    if exc.field == "timezone":
        invalid(("body", "timezone"), exc.error_type, str(exc), exc.zone_name)
    shown = value.isoformat() if value is not None else None
    invalid(("body", "starts_at"), exc.error_type, str(exc), shown)


async def _load_interview(session: AsyncSession, interview_id: int) -> InterviewRecord:
    """Load an interview with its application, job and interviewers, or raise a ``404``."""

    record = await get_interview(session, interview_id)
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="interview not found")
    return record


def _not_found(exc: InterviewerNotFoundError) -> HTTPException:
    """The ``404`` of an unknown interviewer contact id."""

    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


def _interview_gone() -> HTTPException:
    """The ``404`` of an interview another request deleted meanwhile."""

    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="interview not found")


def _log(application_id: int, event_type: str, sequence: int) -> None:
    """Log a recorded timeline event (ids only, never interview text)."""

    logger.info(
        "application_updated application_id=%d event=%s sequence=%d",
        application_id,
        event_type,
        sequence,
    )


@router.post(
    "/applications/{application_id}/interviews",
    response_model=InterviewRead,
    status_code=status.HTTP_201_CREATED,
    responses={
        404: {"description": "Application or interviewer contact not found"},
        **WRITE_CONFLICT,
    },
)
async def create_interview(
    application_id: ApplicationId,
    payload: InterviewCreate,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_session),
    clock: Clock = Depends(get_clock),
) -> InterviewRead:
    """Record an interview round of an application (it never moves the stage).

    Args:
        application_id: Application identifier.
        payload: Round, kind, time, place, interviewers, status and outcome.
        request: Incoming request (``Location`` URL).
        response: Outgoing response (``Location`` header).
        session: Request-scoped async session.
        clock: Time source.

    Returns:
        The interview, with a ``stage_suggestion`` when the stage lags behind it.
    """

    now = clock()
    application, _ = await load_application(session, application_id)
    values = payload.model_dump()
    try:
        values["starts_at"] = checked_start(payload.starts_at, payload.timezone, now=now)
    except StartTimeError as exc:
        _start_invalid(exc, payload.starts_at)
    try:
        async with commit_or_conflict(session):
            interview, _, event = await schedule_interview(session, application, values, now=now)
    except InterviewerNotFoundError as exc:
        await session.rollback()
        raise _not_found(exc) from None
    except RoundLimitError as exc:
        await session.rollback()
        invalid(("body", "round"), "round_limit", str(exc), None)
    _log(application.id, event.event_type, event.sequence)
    response.headers["Location"] = str(
        request.url_for("get_interview_entry", interview_id=interview.id)
    )
    return InterviewRead.from_record(await _load_interview(session, interview.id))


@router.get(
    "/applications/{application_id}/interviews",
    response_model=list[InterviewRead],
    responses=APPLICATION_NOT_FOUND,
)
async def list_application_interviews(
    application_id: ApplicationId,
    session: AsyncSession = Depends(get_session),
    clock: Clock = Depends(get_clock),
) -> list[InterviewRead]:
    """Every interview round of one application, earliest first.

    Args:
        application_id: Application identifier.
        session: Request-scoped async session.
        clock: Time source.

    Returns:
        The application's interviews (all statuses).
    """

    application, _ = await load_application(session, application_id)
    page = await list_interviews(
        session,
        InterviewFilters(
            when=InterviewWhen.ALL, application_id=application.id, include_archived=True
        ),
        now=clock(),
        limit=None,
    )
    return [InterviewRead.from_record(record) for record in page.items]


@router.get("/interviews", response_model=list[InterviewRead])
async def list_interview_entries(
    response: Response,
    when: InterviewWhen = Query(default=InterviewWhen.UPCOMING, description=_WHEN_DESCRIPTION),
    query: InterviewQuery = Depends(),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0, le=SQLITE_MAX_INTEGER),
    session: AsyncSession = Depends(get_session),
    clock: Clock = Depends(get_clock),
) -> list[InterviewRead]:
    """List interviews across applications: upcoming (default), past or all.

    The total before paging is in ``X-Total-Count``; the time window applied is in
    ``X-Window-Start`` / ``X-Window-End`` (RFC 3339, omitted when unbounded).

    Args:
        response: Outgoing response (headers).
        when: Time scope.
        query: Filters.
        limit: Max interviews to return.
        offset: Number of matches to skip.
        session: Request-scoped async session.
        clock: Time source.

    Returns:
        One page of interviews.
    """

    page = await list_interviews(
        session, query.filters(when), now=clock(), limit=limit, offset=offset
    )
    response.headers["X-Total-Count"] = str(page.total)
    if page.window_start is not None:
        response.headers["X-Window-Start"] = rfc3339(page.window_start)
    if page.window_end is not None:
        response.headers["X-Window-End"] = rfc3339(page.window_end)
    return [InterviewRead.from_record(record) for record in page.items]


@router.get(
    "/interviews/export",
    response_class=Response,
    responses={
        200: {
            "description": "CSV (OWASP CSV-injection safe) or JSON array attachment.",
            "content": {"text/csv": {}, "application/json": {}},
        }
    },
)
async def export_interviews(
    when: InterviewWhen = Query(default=InterviewWhen.ALL, description=_WHEN_DESCRIPTION),
    query: InterviewQuery = Depends(),
    export_format: Literal["csv", "json"] = Query(
        default="csv", alias="format", description="csv (spreadsheets) or json."
    ),
    limit: int | None = Query(
        default=None, ge=1, le=100_000, description="Optional cap; every match by default."
    ),
    session: AsyncSession = Depends(get_session),
    clock: Clock = Depends(get_clock),
) -> Response:
    """Download interviews as CSV or JSON (every interview by default).

    Args:
        when: Time scope (default ``all``).
        query: Filters.
        export_format: ``csv`` or ``json``.
        limit: Optional maximum number of rows.
        session: Request-scoped async session.
        clock: Time source.

    Returns:
        Attachment response with ``X-Total-Count``.
    """

    now = clock()
    page = await list_interviews(session, query.filters(when), now=now, limit=limit)
    body = (
        render_interviews_csv(page.items)
        if export_format == "csv"
        else render_interviews_json(page.items)
    )
    filename = f"interviews-{now:%Y%m%dT%H%M%SZ}.{export_format}"
    return Response(
        content=body,
        media_type=EXPORT_MEDIA_TYPES[export_format],
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Total-Count": str(page.total),
        },
    )


@router.get(
    "/interviews/calendar.ics",
    response_class=Response,
    responses={200: {"description": "iCalendar (RFC 5545).", "content": {"text/calendar": {}}}},
)
async def interview_calendar(
    request: Request,
    when: InterviewWhen = Query(default=InterviewWhen.ALL, description=_WHEN_DESCRIPTION),
    query: InterviewQuery = Depends(),
    limit: int = Query(default=1000, ge=1, le=10_000, description="Maximum events."),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    clock: Clock = Depends(get_clock),
) -> Response:
    """Publish interviews as an iCalendar feed (cancelled ones as ``STATUS:CANCELLED``).

    Subscribe to it from a calendar app: events use the interview's UTC start and end,
    block time (``TRANSP:OPAQUE``, cancelled ones are free) and describe the local time,
    interviewers and links, never notes, e-mail addresses or phone numbers.

    Args:
        request: Incoming request (links and event UIDs).
        when: Time scope (default ``all``).
        query: Filters.
        limit: Maximum number of events.
        session: Request-scoped async session.
        settings: Application settings (calendar name).
        clock: Time source.

    Returns:
        ``text/calendar`` response.
    """

    now = clock()
    page = await list_interviews(
        session, query.filters(when), now=now, limit=limit, nearest_first=True
    )
    document = render_interview_calendar(
        page.items,
        calendar_name=f"{settings.app_name} interviews",
        generated_at=now,
        interview_url=lambda interview_id: str(
            request.url_for("get_interview_entry", interview_id=interview_id)
        ),
        application_url=lambda application_id: str(
            request.url_for("get_application", application_id=application_id)
        ),
    )
    return Response(
        content=document,
        media_type=ICS_MEDIA_TYPE,
        headers={"Content-Disposition": 'inline; filename="interviews.ics"'},
    )


def _iso_timestamp(value: str) -> str:
    """Require a date and time rather than Pydantic's implicit Unix timestamps."""

    if "T" not in value.upper():
        raise ValueError("Use an ISO 8601 timestamp with T and a UTC offset")
    return value


def _availability_utc(value: datetime) -> datetime:
    """Normalize both offsets before comparing instants or querying SQLite."""

    try:
        instant = value.astimezone(UTC)
    except OverflowError:
        raise ValueError("Datetime is outside the supported UTC range") from None
    if instant < EARLIEST_START:
        raise ValueError("Use an instant on or after 2000-01-01T00:00:00Z")
    return instant


AvailabilityTime = Annotated[
    AwareDatetime, BeforeValidator(_iso_timestamp), AfterValidator(_availability_utc)
]


@router.get("/interviews/availability")
async def get_interview_availability(
    start: Annotated[AvailabilityTime, Query(description="Inclusive time with UTC offset.")],
    end: Annotated[AvailabilityTime, Query(description="Exclusive time with UTC offset.")],
    duration_minutes: int = Query(ge=MIN_DURATION_MINUTES, le=MAX_DURATION_MINUTES),
    session: AsyncSession = Depends(get_session),
) -> list[AvailabilityWindow]:
    """List maximal free UTC windows of at least the requested elapsed duration.

    Only scheduled and rescheduled rounds on unarchived applications block time.
    No external calendars are checked and no time is reserved.
    """

    if not timedelta(0) < end - start <= timedelta(days=MAX_WINDOW_DAYS):
        invalid(
            ("query", "end"),
            "availability_range",
            f"end must be after start and at most {MAX_WINDOW_DAYS} days later",
            end.isoformat(),
        )
    return await interview_availability(
        session, start=start, end=end, duration_minutes=duration_minutes
    )


@router.get(
    "/interviews/{interview_id}", response_model=InterviewRead, responses=_INTERVIEW_NOT_FOUND
)
async def get_interview_entry(
    interview_id: InterviewId, session: AsyncSession = Depends(get_session)
) -> InterviewRead:
    """Get one interview with its local time, interviewers and stage suggestion.

    Args:
        interview_id: Interview identifier.
        session: Request-scoped async session.

    Returns:
        The interview.
    """

    return InterviewRead.from_record(await _load_interview(session, interview_id))


@router.patch(
    "/interviews/{interview_id}",
    response_model=InterviewRead,
    responses={
        404: {"description": "Interview or interviewer contact not found"},
        **WRITE_CONFLICT,
    },
)
async def update_interview_entry(
    interview_id: InterviewId,
    payload: InterviewUpdate,
    session: AsyncSession = Depends(get_session),
    clock: Clock = Depends(get_clock),
) -> InterviewRead:
    """Reschedule, re-staff or record the result of an interview.

    Changes other than ``notes`` append one ``interview_updated`` event to the
    application's timeline and bump the interview's ``sequence``. A naive ``starts_at``
    is read in the new ``timezone`` if one is sent, else in the interview's zone.

    Args:
        interview_id: Interview identifier.
        payload: Fields to change.
        session: Request-scoped async session.
        clock: Time source.

    Returns:
        The updated interview.
    """

    now = clock()
    record = await _load_interview(session, interview_id)
    values = payload.values()
    try:
        async with commit_or_conflict(session):
            _, event = await update_interview(
                session, record.interview, record.application, values, now=now
            )
    except StartTimeError as exc:
        await session.rollback()
        _start_invalid(exc, payload.starts_at)
    except OutcomeStatusError as exc:
        await session.rollback()
        invalid(("body",), "interview_outcome_status", str(exc), None)
    except InterviewerNotFoundError as exc:
        await session.rollback()
        raise _not_found(exc) from None
    except InterviewNotFoundError:
        await session.rollback()
        raise _interview_gone() from None
    if event is not None:
        _log(record.application.id, event.event_type, event.sequence)
    return InterviewRead.from_record(await _load_interview(session, interview_id))


@router.delete(
    "/interviews/{interview_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    responses={**_INTERVIEW_NOT_FOUND, **WRITE_CONFLICT},
)
async def delete_interview_entry(
    interview_id: InterviewId,
    session: AsyncSession = Depends(get_session),
    clock: Clock = Depends(get_clock),
) -> Response:
    """Delete an interview entered by mistake (use ``status=cancelled`` for called-off ones).

    Args:
        interview_id: Interview identifier.
        session: Request-scoped async session.
        clock: Time source.

    Returns:
        An empty ``204`` response.
    """

    record = await _load_interview(session, interview_id)
    try:
        async with commit_or_conflict(session):
            event = await delete_interview(
                session, record.interview, record.application, now=clock()
            )
    except InterviewNotFoundError:
        await session.rollback()
        raise _interview_gone() from None
    _log(record.application.id, event.event_type, event.sequence)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
