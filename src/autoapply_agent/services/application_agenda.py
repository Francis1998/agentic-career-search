"""Read-only daily agenda of follow-ups and interview rounds on open applications."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, FromClause, Integer, case, func, literal, select, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from autoapply_agent.db.models import Application, Interview, InterviewKind, Job
from autoapply_agent.schemas.applications import (
    AgendaFollowUpRead,
    AgendaInterviewRead,
    AgendaInterviewStatus,
    ApplicationAgendaRead,
)
from autoapply_agent.services.application_stages import OPEN_STAGES, ApplicationStage
from autoapply_agent.services.application_tracker import follow_up_status
from autoapply_agent.services.interviews import ACTIVE_STATUSES, day_start, ends_at, zone_named
from autoapply_agent.services.job_search import as_utc


def _task_order(tasks: FromClause, start: datetime) -> tuple[ColumnElement[Any], ...]:
    """Use the same tie-breakers to select a page and to return its joined rows."""

    at = tasks.c.at
    return (
        at < start,
        case((at >= start, at)),
        at.desc(),
        tasks.c.application_id,
        tasks.c.interview_id.asc().nulls_first(),
    )


async def application_agenda(
    session: AsyncSession, *, now: datetime, timezone: str, days: int, limit: int, offset: int
) -> ApplicationAgendaRead:
    """Page the local calendar window first, then earlier tasks most recent first.

    Raises:
        CronError: If ``timezone`` is not a known IANA time zone.
    """

    zone = zone_named(timezone)
    start = day_start(now, zone, 0)
    end = day_start(now, zone, days)

    # A join alone repeats the follow-up for each round. Combine the two schedules
    # before counting or paging so even simultaneous tasks keep their own rows.
    follow_ups = select(
        Application.id.label("application_id"),
        Application.next_action_at.label("at"),
        literal(None, Integer).label("interview_id"),
    ).where(Application.next_action_at < end)
    rounds = select(Interview.application_id, Interview.starts_at, Interview.id).where(
        Interview.status.in_(ACTIVE_STATUSES), Interview.starts_at < end
    )
    tasks = follow_ups.union_all(rounds).subquery()
    active = (
        select(tasks)
        .join(Application, Application.id == tasks.c.application_id)
        .where(Application.archived.is_(False), Application.stage.in_(OPEN_STAGES))
        .cte("active_tasks")
    )
    # A concurrent edit must not change the page between counting and reading it.
    # Keep the counts row even when the offset skips every task.
    counts = (
        select(
            func.count().label("total"),
            func.count(case((active.c.at < start, 1))).label("backlog_count"),
        )
        .select_from(active)
        .subquery()
    )
    page = (
        select(active).order_by(*_task_order(active, start)).limit(limit).offset(offset).subquery()
    )
    query = (
        select(
            counts,
            page,
            Application.stage,
            Application.next_action,
            Job.title,
            Job.company,
            Interview,
        )
        .select_from(counts.outerjoin(page, true()))
        .outerjoin(Application, Application.id == page.c.application_id)
        .outerjoin(Job, Job.id == Application.job_id)
        .outerjoin(Interview, Interview.id == page.c.interview_id)
        .options(
            load_only(
                Interview.kind, Interview.round, Interview.starts_at, Interview.duration_minutes
            )
        )
        .order_by(*_task_order(page, start))
    )
    rows = (await session.execute(query)).all()
    items: list[AgendaFollowUpRead | AgendaInterviewRead] = []
    for row in rows:
        if row.application_id is None:
            continue
        instant = as_utc(row.at)
        interview = row.Interview
        if interview is None:
            items.append(
                AgendaFollowUpRead(
                    application_id=row.application_id,
                    stage=ApplicationStage(row.stage),
                    title=row.title,
                    company=row.company,
                    at=instant,
                    status=follow_up_status(instant, now),
                    next_action=row.next_action,
                )
            )
        else:
            finish = ends_at(interview)
            status: AgendaInterviewStatus
            if now < instant:
                status = "upcoming"
            elif now < finish:
                status = "in_progress"
            else:
                status = "review"
            items.append(
                AgendaInterviewRead(
                    application_id=row.application_id,
                    stage=ApplicationStage(row.stage),
                    title=row.title,
                    company=row.company,
                    at=instant,
                    status=status,
                    interview_id=interview.id,
                    interview_kind=InterviewKind(interview.kind),
                    round=interview.round,
                    ends_at=finish,
                )
            )
    return ApplicationAgendaRead(
        as_of=now,
        timezone=timezone,
        window_start=start,
        window_end=end,
        total=rows[0].total,
        backlog_count=rows[0].backlog_count,
        items=items,
    )
