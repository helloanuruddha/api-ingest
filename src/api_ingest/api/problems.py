"""Render every error as RFC 9457 Problem Details (``application/problem+json``).

Callers get one predictable error shape with a stable ``code`` to branch on, and the right HTTP status.
Unexpected exceptions never leak internals.
"""

from __future__ import annotations

import logging
from typing import Any, cast

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from api_ingest.core.context import request_id_var
from api_ingest.core.errors import AppError, UpstreamRateLimitedError

logger = logging.getLogger(__name__)

PROBLEM_MEDIA_TYPE = "application/problem+json"


class Problem(BaseModel):
    """RFC 9457 Problem Details, extended with ``code`` and ``request_id``."""

    type: str = "about:blank"
    title: str
    status: int
    detail: str | None = None
    instance: str | None = None
    code: str
    request_id: str | None = None
    errors: list[dict[str, Any]] | None = Field(default=None, description="Field-level validation errors.")
    extra: dict[str, Any] | None = None


def problem_response(
    *,
    status: int,
    code: str,
    title: str,
    detail: str | None = None,
    instance: str | None = None,
    errors: list[dict[str, Any]] | None = None,
    extra: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    body = Problem(
        title=title,
        status=status,
        detail=detail,
        instance=instance,
        code=code,
        request_id=request_id_var.get(),
        errors=errors,
        extra=extra or None,
    )
    return JSONResponse(
        body.model_dump(exclude_none=True),
        status_code=status,
        media_type=PROBLEM_MEDIA_TYPE,
        headers=headers,
    )


async def _app_error_handler(request: Request, exc: Exception) -> JSONResponse:
    exc = cast(AppError, exc)
    log = logger.warning if exc.status_code < 500 else logger.error
    log("request failed", extra={"error_code": exc.code, "status": exc.status_code, "detail": exc.detail})

    headers: dict[str, str] = {}
    if isinstance(exc, UpstreamRateLimitedError) and exc.retry_after is not None:
        headers["Retry-After"] = str(max(1, round(exc.retry_after)))

    return problem_response(
        status=exc.status_code,
        code=exc.code,
        title=exc.title,
        detail=exc.detail,
        instance=request.url.path,
        extra=exc.extra,
        headers=headers or None,
    )


async def _validation_error_handler(request: Request, exc: Exception) -> JSONResponse:
    exc = cast(RequestValidationError, exc)
    errors = [
        {"loc": list(err.get("loc", ())), "msg": err.get("msg"), "type": err.get("type")}
        for err in exc.errors()
    ]
    return problem_response(
        status=422,
        code="invalid_parameters",
        title="Invalid request parameters",
        detail="One or more request parameters failed validation.",
        instance=request.url.path,
        errors=errors,
    )


async def _http_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Framework-level errors: unknown routes (404), wrong method (405), and similar."""
    exc = cast(StarletteHTTPException, exc)
    return problem_response(
        status=exc.status_code,
        code=f"http_{exc.status_code}",
        title=str(exc.detail),
        instance=request.url.path,
        headers=dict(exc.headers) if exc.headers else None,
    )


def register_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _app_error_handler)
    app.add_exception_handler(RequestValidationError, _validation_error_handler)
    app.add_exception_handler(StarletteHTTPException, _http_exception_handler)
    # Unhandled exceptions are caught by RequestContextMiddleware, so the 500 response still carries
    # the request ID (Starlette's own catch-all runs outside user middleware, after the context is gone).
