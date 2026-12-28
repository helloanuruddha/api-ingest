"""Kubernetes probes.

* ``/healthz`` (liveness): the process is up and the event loop answers. No dependencies are checked, so
  a slow third party never gets healthy pods restarted.
* ``/readyz`` (readiness): startup finished and every required check passes. While it fails, the pod is
  taken out of the Service's endpoints but not restarted. Optional checks (the cache, which fails open)
  only turn the status to ``degraded``: the pod can still serve, so it keeps receiving traffic.

Neither endpoint exposes configuration.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

logger = logging.getLogger(__name__)

router = APIRouter(tags=["health"])

ReadinessCheck = Callable[[], Awaitable[bool]]
_CHECK_TIMEOUT_SECONDS = 2.0


@router.get("/healthz", summary="Liveness probe")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/readyz", summary="Readiness probe")
async def readyz(request: Request) -> JSONResponse:
    if not getattr(request.app.state, "ready", False):
        return JSONResponse({"status": "starting"}, status_code=503)

    required: dict[str, ReadinessCheck] = getattr(request.app.state, "readiness_checks", {})
    optional: dict[str, ReadinessCheck] = getattr(request.app.state, "optional_checks", {})
    checks = required | optional
    results = await asyncio.gather(*(_run_check(name, check) for name, check in checks.items()))
    status = dict(zip(checks, results, strict=True))
    can_serve = all(status[name] for name in required)
    body = {
        "status": "not_ready" if not can_serve else "ready" if all(results) else "degraded",
        "checks": {name: "ok" if passed else "fail" for name, passed in status.items()},
    }
    return JSONResponse(body, status_code=200 if can_serve else 503)


async def _run_check(name: str, check: ReadinessCheck) -> bool:
    try:
        return await asyncio.wait_for(check(), timeout=_CHECK_TIMEOUT_SECONDS)
    except Exception:
        logger.warning("readiness check failed", extra={"check": name}, exc_info=True)
        return False
