"""Helpers shared by the interview and contact routes of the application tracker."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, NoReturn

from fastapi import HTTPException, status
from fastapi.exceptions import RequestValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.exc import StaleDataError

from autoapply_agent.db.models import Application, Job
from autoapply_agent.services.application_tracker import get_tracked

CONCURRENT_UPDATE = "application was changed by another request; retry"
"""``409`` detail of a write that lost a race (the same text as ``PATCH /applications``)."""
APPLICATION_NOT_FOUND: dict[int | str, dict[str, Any]] = {
    404: {"description": "Application not found"}
}
WRITE_CONFLICT: dict[int | str, dict[str, Any]] = {
    409: {"description": "Another request changed the application meanwhile; retry"}
}


async def load_application(session: AsyncSession, application_id: int) -> tuple[Application, Job]:
    """Load a tracked application and its job, or raise the tracker's ``404``."""

    tracked = await get_tracked(session, application_id)
    if tracked is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="application not found")
    return tracked


@asynccontextmanager
async def commit_or_conflict(session: AsyncSession) -> AsyncIterator[None]:
    """Commit the block's writes, turning a write that lost a race into a ``409``.

    A losing write's timeline event collides on the unique ``(application_id,
    sequence)`` constraint (``IntegrityError``); an update of a row another request
    deleted meanwhile matches no row (``StaleDataError``). Either way nothing from the
    request is recorded.
    """

    try:
        yield
        await session.commit()
    except (IntegrityError, StaleDataError) as exc:
        await session.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=CONCURRENT_UPDATE) from exc


def invalid(location: tuple[str, ...], error_type: str, message: str, value: object) -> NoReturn:
    """Raise a ``422`` in FastAPI's error shape for one field."""

    raise RequestValidationError(
        [{"type": error_type, "loc": location, "msg": message, "input": value}]
    )
