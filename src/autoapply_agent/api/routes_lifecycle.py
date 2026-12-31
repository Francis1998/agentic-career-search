"""Read-only routes that tell which postings are still listed.

``GET /jobs/lifecycle`` lists postings with their status and history;
``GET /applications/postings`` lists tracked applications whose posting is gone. Both read
recorded runs only: they fetch nothing and never change an application.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from autoapply_agent.api.deps import get_session
from autoapply_agent.db.models import SQLITE_MAX_INTEGER
from autoapply_agent.schemas.posting_lifecycle import PostingPageRead, TrackedPostingsRead
from autoapply_agent.services.application_stages import ApplicationStage
from autoapply_agent.services.posting_lifecycle import (
    PostingStatus,
    list_postings,
    tracked_postings,
)

router = APIRouter()

DEFAULT_STAGES = (ApplicationStage.SAVED, ApplicationStage.APPLIED, ApplicationStage.INTERVIEW)


@router.get("/jobs/lifecycle", response_model=PostingPageRead, tags=["jobs"])
async def list_posting_lifecycles(
    status: PostingStatus | None = Query(default=None, description="Only this status."),
    source_config_id: int | None = Query(
        default=None,
        ge=1,
        le=SQLITE_MAX_INTEGER,
        description="Only postings of the boards this source config has read.",
    ),
    reposted: bool | None = Query(
        default=None, description="Only postings listed more than once (true) or once (false)."
    ),
    limit: int = Query(default=50, ge=1, le=200),
    before_id: int | None = Query(
        default=None,
        ge=1,
        le=SQLITE_MAX_INTEGER,
        description="Continue after a page: its next_before_id.",
    ),
    session: AsyncSession = Depends(get_session),
) -> PostingPageRead:
    """List the postings of Greenhouse and Lever boards with their status, newest first.

    A request looks at 2,000 postings at most, so a filtered page can be shorter than
    ``limit`` while ``next_before_id`` is set.
    """

    page = await list_postings(
        session,
        status=status,
        source_config_id=source_config_id,
        reposted=reposted,
        limit=limit,
        before_id=before_id,
    )
    return PostingPageRead.model_validate(page)


@router.get("/applications/postings", response_model=TrackedPostingsRead, tags=["applications"])
async def list_tracked_postings(
    status: PostingStatus = Query(
        default=PostingStatus.GONE, description="Status of the postings to list."
    ),
    stage: Annotated[
        list[ApplicationStage] | None,
        Query(description="Stages to check (repeatable); default saved, applied, interview."),
    ] = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=SQLITE_MAX_INTEGER),
    session: AsyncSession = Depends(get_session),
) -> TrackedPostingsRead:
    """List tracked applications whose posting is gone, furthest stage first.

    ``counts`` also says how many are open or unknown, so an empty list is not mistaken for
    "everything is still listed". Archived applications are left out and nothing is changed.
    """

    result = await tracked_postings(
        session, status=status, stages=stage or DEFAULT_STAGES, limit=limit, offset=offset
    )
    return TrackedPostingsRead.model_validate(result)
