"""Queue discovery runs and end the ones whose worker process died.

:func:`enqueue_run` is the one code path behind ``POST /runs`` and run schedules. A
worker refreshes ``runs.updated_at`` while it processes a run, so a run that is still
active but was not refreshed for :data:`INTERRUPTED_AFTER` has no worker any more.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

from sqlalchemy import ColumnElement, case, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from autoapply_agent.db.models import Run, RunStatus
from autoapply_agent.services.events import append_run_event
from autoapply_agent.services.job_search import as_utc

RUN_CREATED_MESSAGE = "Run queued for processing"
HEARTBEAT_SECONDS = 15.0
"""How often a worker refreshes the run it is processing."""
INTERRUPTED_AFTER = timedelta(minutes=2)
"""Eight missed refreshes: room for a locked database and clock skew between hosts."""
PROCESSING_STATUSES = (RunStatus.RUNNING.value, RunStatus.CANCEL_REQUESTED.value)
"""Statuses of a run a worker has claimed and not ended yet."""


async def enqueue_run(
    session: AsyncSession,
    *,
    query: str | None,
    source_config_ids: list[int] | None,
    message: str = RUN_CREATED_MESSAGE,
    payload: dict[str, object] | None = None,
) -> Run:
    """Add a queued run and its ``run.created`` event to the session (not committed).

    The in-process worker picks the run up like any other queued run.

    Args:
        session: Active async DB session; the caller commits.
        query: Optional query terms the decision engine scores against.
        source_config_ids: Source configs to process (``None`` or empty: every enabled one).
        message: ``run.created`` event message.
        payload: Optional ``run.created`` event payload.

    Returns:
        The pending run.
    """

    run = Run(
        id=str(uuid.uuid4()),
        status=RunStatus.QUEUED.value,
        query=query,
        source_config_ids=list(source_config_ids) if source_config_ids is not None else None,
    )
    session.add(run)
    await append_run_event(session, run.id, "run.created", message, payload=payload)
    return run


async def refresh_run(session: AsyncSession, run_id: str, *, now: datetime) -> bool:
    """Record that a worker is still processing ``run_id`` (the caller commits).

    Returns:
        False when the run has ended, so its worker must not write anything else.
    """

    refreshed = await session.scalar(
        update(Run)
        .where(Run.id == run_id, Run.status.in_(PROCESSING_STATUSES))
        # ``now`` can be old by the time a row lock is granted: never move the time back.
        .values(updated_at=case((Run.updated_at < now, now), else_=Run.updated_at))
        .returning(Run.id)
        .execution_options(synchronize_session=False)
    )
    return refreshed is not None


async def finish_run(
    session: AsyncSession,
    run_id: str,
    status: RunStatus,
    *conditions: ColumnElement[bool],
    now: datetime,
    error_message: str | None = None,
) -> bool:
    """Move a claimed run to its final ``status`` unless it has already ended.

    The caller records the final event only on success, in the same transaction, so a
    run that two workers try to end keeps one result and one final event.

    Args:
        session: Active async DB session; the caller commits.
        run_id: Run identifier.
        status: ``completed``, ``cancelled`` or ``failed``.
        *conditions: Further conditions the run must still meet.
        now: Current time.
        error_message: Why the run failed.

    Returns:
        Whether this call ended the run.
    """

    finished = await session.scalar(
        update(Run)
        .where(Run.id == run_id, Run.status.in_(PROCESSING_STATUSES), *conditions)
        .values(status=status.value, error_message=error_message, finished_at=now, updated_at=now)
        .returning(Run.id)
        .execution_options(synchronize_session=False)
    )
    return finished is not None


async def end_interrupted_runs(session: AsyncSession, *, now: datetime) -> list[str]:
    """End the active runs no worker has refreshed for :data:`INTERRUPTED_AFTER`.

    A run becomes ``failed``, or ``cancelled`` if its cancellation was requested. It is
    not queued again: a run that brings the process down would do so on every restart,
    and the jobs it already stored stay in the feed. The caller commits.

    Args:
        session: Active async DB session.
        now: Current time.

    Returns:
        Ids of the runs ended here (not those another worker ended or refreshed first).
    """

    not_refreshed = Run.updated_at < now - INTERRUPTED_AFTER
    stale = await session.execute(
        select(Run.id, Run.cancel_requested, Run.updated_at)
        .where(Run.status.in_(PROCESSING_STATUSES), not_refreshed)
        .order_by(Run.created_at)
    )
    ended: list[str] = []
    for run_id, cancel_requested, refreshed_at in stale.tuples().all():
        if cancel_requested:
            status, event_type = RunStatus.CANCELLED, "run.cancelled"
            message = "Run cancelled by request after its worker stopped"
        else:
            status, event_type = RunStatus.FAILED, "run.failed"
            message = "Run interrupted: its worker stopped before the run finished"
        error_message = None if cancel_requested else message
        # A cancel requested since the SELECT changes the result: leave it to the next check.
        unchanged = Run.cancel_requested.is_(cancel_requested)
        if not await finish_run(
            session, run_id, status, not_refreshed, unchanged, now=now, error_message=error_message
        ):
            continue
        payload: dict[str, object] = {
            "reason": "worker_stopped",
            "last_refreshed_at": as_utc(refreshed_at).isoformat(),
        }
        await append_run_event(session, run_id, event_type, message, payload=payload)
        ended.append(run_id)
    return ended
