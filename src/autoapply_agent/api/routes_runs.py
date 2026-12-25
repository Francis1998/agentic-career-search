"""Run lifecycle routes."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from autoapply_agent.api.deps import get_session
from autoapply_agent.core.time import utc_now
from autoapply_agent.db.models import Run, RunEvent, RunStatus
from autoapply_agent.schemas.runs import RunCreate, RunEventRead, RunRead
from autoapply_agent.services.events import append_run_event
from autoapply_agent.services.read_queries import run_events
from autoapply_agent.services.runs import enqueue_run

router = APIRouter(prefix="/runs", tags=["runs"])


@router.post("", response_model=RunRead, status_code=status.HTTP_201_CREATED)
async def create_run(payload: RunCreate, session: AsyncSession = Depends(get_session)) -> Run:
    """Queue a new run for worker processing.

    Args:
        payload: Run creation payload.
        session: Request-scoped async session.

    Returns:
        Created queued run.
    """

    run = await enqueue_run(
        session, query=payload.query, source_config_ids=payload.source_config_ids
    )
    await session.commit()
    await session.refresh(run)
    return run


@router.get("/{run_id}", response_model=RunRead)
async def get_run(run_id: str, session: AsyncSession = Depends(get_session)) -> Run:
    """Get run status by id.

    Args:
        run_id: Run identifier.
        session: Request-scoped async session.

    Returns:
        Run model.
    """

    run = await session.get(Run, run_id)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="run not found")
    return run


@router.get("/{run_id}/events", response_model=list[RunEventRead])
async def get_run_events(
    run_id: str, session: AsyncSession = Depends(get_session)
) -> list[RunEvent]:
    """List persisted run events.

    Args:
        run_id: Run identifier.
        session: Request-scoped async session.

    Returns:
        Ordered run events list.
    """

    run = await session.get(Run, run_id)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="run not found")

    return await run_events(session, run_id)


@router.post("/{run_id}/cancel", response_model=RunRead)
async def cancel_run(run_id: str, session: AsyncSession = Depends(get_session)) -> Run:
    """Request cancellation for queued or running run.

    The worker may claim, finish or cancel the run while this request waits for the
    database (on SQLite, for the worker's write transaction), so the run is flagged
    with one conditional ``UPDATE`` that only matches a cancellable run, and the
    outcome is decided on the row as re-read after it. Deciding on the status read
    before the write turned a run that completed meanwhile into ``cancel_requested``,
    a status the finished worker never leaves.

    Args:
        run_id: Run identifier.
        session: Request-scoped async session.

    Returns:
        Updated run model.
    """

    run = await session.get(Run, run_id)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="run not found")

    cancellable_states = (
        RunStatus.QUEUED.value,
        RunStatus.RUNNING.value,
        RunStatus.CANCEL_REQUESTED.value,
    )
    flagged_run_id = await session.scalar(
        update(Run)
        .where(Run.id == run_id, Run.status.in_(cancellable_states))
        # Keep ``updated_at``: it is the worker's sign of life, and a cancel is not one.
        .values(cancel_requested=True, updated_at=Run.updated_at)
        .returning(Run.id)
        .execution_options(synchronize_session=False)
    )
    await session.refresh(run)
    if flagged_run_id is None:
        await append_run_event(
            session,
            run.id,
            "run.cancel_ignored",
            "Cancel request ignored due to terminal run state",
        )
        await session.commit()
        await session.refresh(run)
        return run

    if run.status == RunStatus.QUEUED.value:
        run.status = RunStatus.CANCELLED.value
        run.finished_at = utc_now()
        await append_run_event(session, run.id, "run.cancelled", "Run cancelled while queued")
    else:
        await session.execute(
            update(Run)
            .where(Run.id == run_id)
            .values(status=RunStatus.CANCEL_REQUESTED.value, updated_at=Run.updated_at)
            .execution_options(synchronize_session=False)
        )
        await append_run_event(session, run.id, "run.cancel_requested", "Cancellation requested")

    await session.commit()
    await session.refresh(run)
    return run
