"""``GET /jobs/skills`` and ``POST /jobs/skills/gap``: skill demand over captured jobs.

Registered before the ``/jobs/{job_id}`` route, which would otherwise claim the path. The
resume text of the gap is used in memory only: it is never written to the database, and
the only log line carries its SHA-256 digest.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from autoapply_agent.api.deps import get_session
from autoapply_agent.api.resume_body import (
    RESUME_BODY_RESPONSES,
    body_filters,
    read_resume_body,
)
from autoapply_agent.api.routes_jobs import SALARY_CURRENCY_PATTERN, get_job_search_filters
from autoapply_agent.core.time import utc_now
from autoapply_agent.schemas.skill_demand import (
    DEFAULT_SKILL_LIMIT,
    MAX_SCANNED_JOBS,
    MAX_SKILL_LIMIT,
    SkillDemandReport,
    SkillGapReport,
    SkillGapRequest,
)
from autoapply_agent.services.compensation import normalize_currency
from autoapply_agent.services.job_search import JobSearchFilters
from autoapply_agent.services.resume_match import ResumeProfile
from autoapply_agent.services.skill_demand import (
    SkillOptions,
    SkillSort,
    pay_currency_error,
    render_skill_csv,
    render_skill_markdown,
    skill_demand,
    skill_gap,
)

router = APIRouter(prefix="/jobs/skills", tags=["jobs"])
logger = logging.getLogger(__name__)

CSV_MEDIA_TYPE = "text/csv; charset=utf-8"
MARKDOWN_MEDIA_TYPE = "text/markdown; charset=utf-8"


def _check_pay_currency(
    pay_currency: str | None, filters: JobSearchFilters, *, source: Literal["query", "body"]
) -> None:
    """Raise a 422 when ``pay_currency`` contradicts the ``salary_currency`` filter."""

    problem = pay_currency_error(pay_currency, filters)
    if problem is not None:
        name, message = problem
        raise RequestValidationError(
            [{"type": "value_error", "loc": (source, name), "msg": message}]
        )


def get_skill_options(
    min_jobs: int = Query(
        default=1, ge=1, le=MAX_SCANNED_JOBS, description="Drop skills that fewer jobs mention."
    ),
    limit: int = Query(
        default=DEFAULT_SKILL_LIMIT, ge=1, le=MAX_SKILL_LIMIT, description="Skills returned."
    ),
    sort: SkillSort = Query(
        default=SkillSort.DEMAND,
        description="demand: mentioned by most jobs first; pay: highest median first, skills "
        "without a median last; name: alphabetical.",
    ),
    pay_currency: str | None = Query(
        default=None,
        pattern=SALARY_CURRENCY_PATTERN,
        description="ISO 4217 currency of the pay medians; does not filter jobs. Default: "
        "salary_currency, else the currency most analyzed jobs state pay in.",
    ),
    described_only: bool = Query(
        default=False,
        description="Leave out jobs without a stored description (only their title is known).",
    ),
) -> SkillOptions:
    """Parse the options of the demand report.

    Args:
        min_jobs: Demand threshold.
        limit: Number of skills.
        sort: Ordering.
        pay_currency: Currency of the medians.
        described_only: Whether to leave out title-only jobs.

    Returns:
        Validated options.

    Raises:
        RequestValidationError: If ``pay_currency`` is not an ISO 4217 code.
    """

    currency = normalize_currency(pay_currency)
    if pay_currency is not None and currency is None:
        raise RequestValidationError(
            [
                {
                    "type": "value_error",
                    "loc": ("query", "pay_currency"),
                    "msg": "Unknown ISO 4217 currency code",
                    "input": pay_currency,
                }
            ]
        )
    return SkillOptions(
        min_jobs=min_jobs,
        limit=limit,
        sort=sort,
        pay_currency=currency,
        described_only=described_only,
    )


@router.get(
    "",
    response_model=SkillDemandReport,
    summary="Skills the captured jobs ask for",
    responses={
        200: {
            "description": "JSON report, a CSV attachment (OWASP CSV-injection safe) or a "
            "Markdown table.",
            "content": {"text/csv": {}, "text/markdown": {}},
        }
    },
)
async def get_skill_demand(
    response: Response,
    filters: JobSearchFilters = Depends(get_job_search_filters),
    options: SkillOptions = Depends(get_skill_options),
    dedupe: bool = Query(
        default=True,
        description="Count each posting once: collapse re-captures of one URL and cross-board "
        "mirrors (first capture wins). Unlike GET /jobs, on by default.",
    ),
    report_format: Literal["json", "csv", "markdown"] = Query(
        default="json", alias="format", description="json, csv (spreadsheets) or markdown."
    ),
    session: AsyncSession = Depends(get_session),
) -> SkillDemandReport | Response:
    """Count the lexicon skills mentioned by the jobs matching the ``GET /jobs`` filters.

    Each skill comes with the number and share of jobs that mention it, a Wilson 95 %
    interval and the median annualized pay those jobs state in one currency. The newest
    5,000 matching jobs are read; ``scan_limit_reached`` says when there were more. The
    number of skills before ``limit`` is also in the ``X-Total-Count`` header.

    Args:
        response: Outgoing response (receives ``X-Total-Count``).
        filters: Filters shared with ``GET /jobs``.
        options: Thresholds, ordering and pay currency.
        dedupe: Whether to count each posting once.
        report_format: ``json``, ``csv`` or ``markdown``.
        session: Request-scoped async session (read only).

    Returns:
        The report, or a CSV / Markdown response.
    """

    _check_pay_currency(options.pay_currency, filters, source="query")
    report = await skill_demand(session, replace(filters, dedupe=dedupe), options)
    headers = {"X-Total-Count": str(report.total)}
    if report_format == "json":
        response.headers.update(headers)
        return report
    if report_format == "csv":
        filename = f"skill-demand-{utc_now():%Y%m%dT%H%M%SZ}.csv"
        headers["Content-Disposition"] = f'attachment; filename="{filename}"'
        return Response(render_skill_csv(report), media_type=CSV_MEDIA_TYPE, headers=headers)
    return Response(render_skill_markdown(report), media_type=MARKDOWN_MEDIA_TYPE, headers=headers)


async def read_gap_request(request: Request) -> SkillGapRequest:
    """Read the body with the size cap and no-echo rules of :func:`read_resume_body`."""

    return await read_resume_body(request, SkillGapRequest, label="skill gap")


@router.post(
    "/gap",
    response_model=SkillGapReport,
    summary="Demanded skills a resume has and lacks",
    responses=RESUME_BODY_RESPONSES,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": SkillGapRequest.model_json_schema()}},
        }
    },
)
async def post_skill_gap(
    payload: Annotated[SkillGapRequest, Depends(read_gap_request)],
    session: AsyncSession = Depends(get_session),
) -> SkillGapReport:
    """Split the skills the matching jobs ask for by whether the resume has them.

    Both lists are ranked by demand. A skill counts as present when the resume names it or
    names one that implies it (``postgresql`` implies ``sql``), as in ``POST /jobs/match``.

    Args:
        payload: Validated body.
        session: Request-scoped async session (read only).

    Returns:
        The gap report.
    """

    filters = body_filters(payload)
    _check_pay_currency(payload.pay_currency, filters, source="body")
    profile = ResumeProfile.from_text(payload.resume_text)
    options = SkillOptions(
        min_jobs=payload.min_jobs,
        limit=payload.limit,
        pay_currency=payload.pay_currency,
        described_only=payload.described_only,
    )
    report = await skill_gap(session, filters, options, profile)
    logger.info(
        "jobs_skill_gap resume_sha256=%s resume_chars=%d resume_skills=%d jobs=%d present=%d "
        "missing=%d",
        profile.sha256,
        profile.characters,
        len(profile.skills),
        report.jobs_analyzed,
        report.present_total,
        report.missing_total,
    )
    return report
