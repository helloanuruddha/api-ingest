"""ASGI middleware: request IDs, access logging, and a last-resort 500 handler.

Written as plain ASGI rather than Starlette's ``BaseHTTPMiddleware``. That avoids its extra task per
request and its known issues with contextvars and streaming responses.
"""

from __future__ import annotations

import logging
import time
from typing import Final

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from api_ingest.api.problems import problem_response
from api_ingest.core import metrics
from api_ingest.core.context import request_id_var, resolve_request_id

logger = logging.getLogger("api_ingest.access")

REQUEST_ID_HEADER: Final = "X-Request-ID"
# Probe and scrape traffic would drown out real requests in the access log.
_QUIET_PATHS: Final = frozenset({"/healthz", "/readyz", "/metrics"})


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = resolve_request_id(Headers(scope=scope).get(REQUEST_ID_HEADER))
        token = request_id_var.set(request_id)
        started = time.perf_counter()
        status_code = 500
        response_started = False

        async def send_with_request_id(message: Message) -> None:
            nonlocal status_code, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status_code = message["status"]
                MutableHeaders(scope=message)[REQUEST_ID_HEADER] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        except Exception:
            logger.exception("unhandled exception")
            if response_started:  # Too late to send a clean error; let the server drop the connection.
                raise
            response = problem_response(
                status=500,
                code="internal_error",
                title="Internal server error",
                detail="An unexpected error occurred. Quote the request_id when reporting this.",
                instance=scope.get("path"),
            )
            await response(scope, receive, send_with_request_id)
        finally:
            elapsed = time.perf_counter() - started
            path = scope.get("path", "")
            route = _route_template(scope)
            method = scope.get("method", "")
            metrics.HTTP_REQUESTS.labels(method, route, str(status_code)).inc()
            metrics.HTTP_LATENCY.labels(method, route).observe(elapsed)
            if path not in _QUIET_PATHS:
                logger.info(
                    "%s %s %s",
                    scope.get("method"),
                    path,
                    status_code,
                    extra={
                        "http_method": scope.get("method"),
                        "path": path,
                        "status": status_code,
                        "duration_ms": round(elapsed * 1000, 2),
                    },
                )
            request_id_var.reset(token)


def _route_template(scope: Scope) -> str:
    """The matched route's template (``/v1/plugins/{plugin_name}``), never the raw path.

    Raw paths would let any caller create unbounded metric series. Unmatched requests share one label.
    """
    route = scope.get("route")
    template = getattr(route, "path", None)
    return template if isinstance(template, str) else "<unmatched>"
