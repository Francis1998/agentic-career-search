"""``POST /jobs/match``: rank captured jobs against resume text.

The body is capped and validated by :mod:`autoapply_agent.api.resume_body`, whose errors
never echo the resume back. The resume text is used in memory only: it is never written to
the database, and the only log line carries its SHA-256 digest.
"""

from __future__ import annotations

import logging
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from autoapply_agent.api.deps import get_session
from autoapply_agent.api.resume_body import (
    RESUME_BODY_RESPONSES,
    body_filters,
    read_resume_body,
)
from autoapply_agent.core.time import utc_now
from autoapply_agent.schemas.jobs import JobRead
from autoapply_agent.schemas.resume_match import (
    JobMatchRead,
    ResumeMatchRequest,
    ResumeMatchResponse,
)
from autoapply_agent.services.resume_match import (
    MatchPage,
    MatchSort,
    ResumeProfile,
    rank_jobs,
    render_match_csv,
)

router = APIRouter(prefix="/jobs", tags=["jobs"])
logger = logging.getLogger(__name__)

CSV_MEDIA_TYPE = "text/csv; charset=utf-8"


async def read_match_request(request: Request) -> ResumeMatchRequest:
    """Read the body with the size cap and no-echo rules of :func:`read_resume_body`."""

    return await read_resume_body(request, ResumeMatchRequest, label="match")


def _response(
    page: MatchPage, profile: ResumeProfile, *, include_extra_skills: bool
) -> ResumeMatchResponse:
    """Build the JSON response for one ranking."""

    return ResumeMatchResponse(
        resume_sha256=profile.sha256,
        resume_skills=list(profile.skills),
        implied_skills={skill: list(sources) for skill, sources in profile.implied.items()},
        sort=page.sort.value,
        total=page.total,
        jobs=[
            JobMatchRead(
                **JobRead.model_validate(item.job).model_dump(),
                rank=item.rank,
                match_score=item.match.match_score,
                blend_score=item.blend_score,
                matched_skills=list(item.match.matched),
                missing_skills=list(item.match.missing),
                extra_skills=list(item.match.extra) if include_extra_skills else None,
                explanation=item.explanation,
            )
            for item in page.items
        ],
    )


@router.post(
    "/match",
    response_model=ResumeMatchResponse,
    summary="Rank captured jobs against resume text",
    responses={
        200: {
            "description": "Ranked jobs (JSON), or a spreadsheet-safe CSV with format=csv.",
            "content": {"text/csv": {}},
        },
        **RESUME_BODY_RESPONSES,
    },
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": ResumeMatchRequest.model_json_schema()}},
        }
    },
)
async def match_jobs(
    response: Response,
    payload: Annotated[ResumeMatchRequest, Depends(read_match_request)],
    output_format: Literal["json", "csv"] = Query(
        default="json",
        alias="format",
        description="json, or csv: the match columns followed by the GET /jobs/export columns.",
    ),
    session: AsyncSession = Depends(get_session),
) -> ResumeMatchResponse | Response:
    """Rank the jobs matching the filters by how well they fit the resume.

    Skills are extracted deterministically from the resume and from each job's title and
    description with a curated alias-aware lexicon; ``match_score`` is the share of the
    posting's skills found on the resume. The number of ranked jobs before ``limit`` is
    also returned in the ``X-Total-Count`` header.

    Args:
        response: Outgoing response (receives ``X-Total-Count``).
        payload: Validated body.
        output_format: ``json`` or ``csv``.
        session: Request-scoped async session (read only).

    Returns:
        Ranked jobs as JSON, or a CSV attachment.
    """

    filters = body_filters(payload)
    profile = ResumeProfile.from_text(payload.resume_text)
    page = await rank_jobs(
        session,
        filters,
        profile,
        sort=MatchSort(payload.sort),
        limit=payload.limit,
        min_match=payload.min_match,
    )
    logger.info(
        "jobs_match resume_sha256=%s resume_chars=%d resume_skills=%d ranked=%d returned=%d "
        "sort=%s format=%s",
        profile.sha256,
        profile.characters,
        len(profile.skills),
        page.total,
        len(page.items),
        page.sort.value,
        output_format,
    )
    if output_format == "csv":
        filename = f"job-matches-{utc_now():%Y%m%dT%H%M%SZ}.csv"
        return Response(
            content=render_match_csv(page, include_extra_skills=payload.include_extra_skills),
            media_type=CSV_MEDIA_TYPE,
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "X-Total-Count": str(page.total),
            },
        )
    response.headers["X-Total-Count"] = str(page.total)
    return _response(page, profile, include_extra_skills=payload.include_extra_skills)
