"""Request bodies that carry resume text: ``POST /jobs/match`` and ``/jobs/skills/gap``.

The body is read here, not by FastAPI, so that it can be capped while it streams in
(413 above :data:`MAX_RESUME_BODY_BYTES`) and so that validation errors never echo the
resume back.
"""

from __future__ import annotations

from email.message import Message
from typing import Any, TypeVar

from fastapi import HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ValidationError

from autoapply_agent.core.time import utc_now
from autoapply_agent.schemas.resume_match import ResumeJobFilters
from autoapply_agent.services.job_search import (
    JobSearchFilters,
    capture_window_start,
    salary_filter_error,
)
from autoapply_agent.services.resume_match import MAX_RESUME_CHARS

MAX_RESUME_BODY_BYTES = 1024 * 1024
"""Largest accepted request body; any 50,000-character resume fits, whatever its script."""

RESUME_BODY_RESPONSES: dict[int | str, dict[str, Any]] = {
    413: {"description": f"Request body larger than {MAX_RESUME_BODY_BYTES} bytes."},
    415: {"description": "The body is not JSON."},
}
"""OpenAPI entries for the errors :func:`read_resume_body` adds to the usual 422."""

_Body = TypeVar("_Body", bound=BaseModel)


def _is_json(content_type: str) -> bool:
    """Whether a ``Content-Type`` header names JSON (``application/json`` or ``*+json``)."""

    message = Message()
    message["content-type"] = content_type
    subtype = message.get_content_subtype()
    return message.get_content_maintype() == "application" and (
        subtype == "json" or subtype.endswith("+json")
    )


def _too_large() -> HTTPException:
    """The 413 error for an oversized body."""

    return HTTPException(
        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
        detail=f"Request body exceeds {MAX_RESUME_BODY_BYTES} bytes; resume_text is limited "
        f"to {MAX_RESUME_CHARS} characters.",
    )


async def read_resume_body(request: Request, model: type[_Body], *, label: str) -> _Body:
    """Read, cap and validate a JSON body without ever echoing it.

    Args:
        request: Incoming request.
        model: Pydantic model of the body.
        label: What the body asks for, named in the 415 message (``match``).

    Returns:
        Validated body.

    Raises:
        HTTPException: 415 for a non-JSON body, 413 for a body over the cap.
        RequestValidationError: 422 with the usual FastAPI error list, minus inputs.
    """

    content_type = request.headers.get("content-type")
    if content_type is not None and not _is_json(content_type):
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"Send the {label} request as JSON (Content-Type: application/json).",
        )
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_RESUME_BODY_BYTES:
        raise _too_large()
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_RESUME_BODY_BYTES:
            raise _too_large()
    if not body.strip():
        raise RequestValidationError(
            [{"type": "missing", "loc": ("body",), "msg": "Field required"}]
        )
    try:
        return model.model_validate_json(bytes(body))
    except ValidationError as exc:
        # Inputs are dropped: the resume (or the whole body) must not come back.
        errors: list[dict[str, Any]] = [
            {**error, "loc": ("body", *error["loc"])}
            for error in exc.errors(include_url=False, include_input=False)
        ]
        raise RequestValidationError(errors) from None


def body_filters(payload: ResumeJobFilters) -> JobSearchFilters:
    """Translate the body filters into the shared ``GET /jobs`` filters.

    Args:
        payload: Validated body.

    Returns:
        Filters and dedupe mode.

    Raises:
        RequestValidationError: If ``created_after`` falls outside the UTC range or the pay
            filters are inconsistent (see :func:`salary_filter_error`).
    """

    try:
        window_start = capture_window_start(payload.created_after, payload.hours_old, now=utc_now())
    except OverflowError as exc:
        raise RequestValidationError(
            [
                {
                    "type": "datetime_utc_range",
                    "loc": ("body", "created_after"),
                    "msg": "Datetime is outside the supported UTC range",
                }
            ]
        ) from exc
    filters = JobSearchFilters(
        q=payload.q,
        company=payload.company,
        location=payload.location,
        remote=payload.remote,
        min_score=payload.min_score,
        source_config_id=payload.source_config_id,
        run_id=payload.run_id,
        created_after=window_start,
        min_salary=payload.min_salary,
        max_salary=payload.max_salary,
        salary_currency=payload.salary_currency,
        has_salary=payload.has_salary,
        dedupe=payload.dedupe,
    )
    problem = salary_filter_error(filters)
    if problem is not None:
        field, message = problem
        raise RequestValidationError(
            [{"type": "value_error", "loc": ("body", field), "msg": message}]
        )
    return filters
