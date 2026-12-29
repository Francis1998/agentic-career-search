"""Error responses shared by every route."""

from __future__ import annotations

import math
from typing import Any

from fastapi import Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse


async def validation_error_response(request: Request, exc: Exception) -> Response:
    """Answer ``422`` even when a refused value cannot be written as JSON.

    FastAPI repeats the refused input in the error. A JSON body can hold values that cannot be
    sent back, such as ``1e309`` (parsed as infinity) or half of a surrogate pair, and writing
    the error then failed with ``500``. Those values are reported as text; every other
    response is FastAPI's own.
    """

    if not isinstance(exc, RequestValidationError):
        raise exc
    try:
        return await request_validation_exception_handler(request, exc)
    except ValueError:  # Includes UnicodeEncodeError.
        return JSONResponse(
            status_code=422, content={"detail": _json_safe(jsonable_encoder(exc.errors()))}
        )


def _json_safe(value: Any) -> Any:
    """Replace non-finite numbers and lone surrogates by printable text."""

    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, str):
        return value.encode("utf-8", "replace").decode("utf-8")
    if isinstance(value, dict):
        return {_json_safe(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    return value
