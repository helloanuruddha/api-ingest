"""Resilient async HTTP client shared by every plugin.

Plugins describe *what* to call. This client handles *how*:

* one pooled ``httpx.AsyncClient`` per plugin, opened at startup and closed at shutdown;
* timeouts, plus a concurrency limit and optional rate limit per plugin;
* retries with exponential backoff and full jitter on timeouts, connection errors, 429 and 5xx;
* ``Retry-After`` honoured without blocking the event loop. Waits longer than ``max_retry_after`` fail
  fast with 503 instead of holding the caller's request open;
* upstream failures mapped to the ``Upstream*`` errors, so callers get a meaningful status code;
* optional validation of payloads into Pydantic models.
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from collections.abc import Mapping
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any, Final

import httpx
from pydantic import TypeAdapter, ValidationError

from api_ingest import __version__
from api_ingest.core import metrics
from api_ingest.core.errors import (
    UpstreamAuthError,
    UpstreamBadResponseError,
    UpstreamError,
    UpstreamNotFoundError,
    UpstreamRateLimitedError,
    UpstreamTimeoutError,
)
from api_ingest.framework.concurrency import RateLimiter

logger = logging.getLogger(__name__)

RETRYABLE_STATUSES: Final = frozenset({429, 500, 502, 503, 504})
QueryParams = Mapping[str, str | int | float | bool | None]


def parse_retry_after(value: str | None, *, now: datetime | None = None) -> float | None:
    """Parse a ``Retry-After`` header given as delta-seconds or as an HTTP date."""
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        when = parsedate_to_datetime(value)
    except TypeError, ValueError:
        return None
    return max(0.0, (when - (now or datetime.now(UTC))).total_seconds())


class ApiClient:
    def __init__(
        self,
        *,
        name: str,
        base_url: str,
        timeout_seconds: float = 10.0,
        max_retries: int = 3,
        max_concurrency: int = 10,
        rate_limit_per_second: float | None = None,
        headers: Mapping[str, str] | None = None,
        backoff_base_seconds: float = 0.25,
        backoff_max_seconds: float = 8.0,
        max_retry_after_seconds: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.name = name
        self._max_retries = max_retries
        self._backoff_base = backoff_base_seconds
        self._backoff_max = backoff_max_seconds
        self._max_retry_after = max_retry_after_seconds
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._rate_limiter = RateLimiter(rate_limit_per_second) if rate_limit_per_second else None
        self._client = httpx.AsyncClient(
            base_url=base_url,
            timeout=httpx.Timeout(timeout_seconds),
            limits=httpx.Limits(max_connections=max_concurrency, max_keepalive_connections=max_concurrency),
            headers={"User-Agent": f"api-ingest/{__version__}", "Accept": "application/json", **(headers or {})},
            follow_redirects=True,
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def get_json(self, path: str, *, params: QueryParams | None = None) -> Any:
        response = await self._request("GET", path, params=params)
        try:
            return response.json()
        except ValueError as exc:
            raise UpstreamBadResponseError(
                f"{self.name} returned a response that is not valid JSON.", upstream=self.name
            ) from exc

    async def get_model[T](self, path: str, model: type[T], *, params: QueryParams | None = None) -> T:
        """GET a JSON payload and validate it into ``model``: a Pydantic model, ``list[Model]``, etc."""
        payload = await self.get_json(path, params=params)
        try:
            return TypeAdapter(model).validate_python(payload)
        except ValidationError as exc:
            logger.warning(
                "upstream payload failed validation",
                extra={"upstream": self.name, "path": path, "errors": exc.errors(include_url=False)[:5]},
            )
            raise UpstreamBadResponseError(
                f"{self.name} returned data in an unexpected shape.", upstream=self.name
            ) from exc

    # ------------------------------------------------------------------------------------------------ #
    async def _request(self, method: str, path: str, *, params: QueryParams | None) -> httpx.Response:
        clean_params = {k: v for k, v in (params or {}).items() if v is not None}
        attempt = 0
        while True:
            error: UpstreamError
            delay: float | None = None
            try:
                response = await self._send(method, path, clean_params)
            except httpx.TimeoutException as exc:
                error = UpstreamTimeoutError(f"{self.name} did not respond in time.", upstream=self.name)
                error.__cause__ = exc
            except httpx.TransportError as exc:
                error = UpstreamError(f"Could not connect to {self.name}.", upstream=self.name)
                error.__cause__ = exc
            else:
                if response.is_success:
                    return response
                if response.status_code not in RETRYABLE_STATUSES:
                    raise self._error_for(response)
                error = self._error_for(response)
                delay = parse_retry_after(response.headers.get("Retry-After"))
                if delay is not None and delay > self._max_retry_after:
                    raise error  # Not worth holding the caller's request open that long.

            if attempt >= self._max_retries:
                raise error
            delay = self._backoff(attempt) if delay is None else delay
            attempt += 1
            metrics.UPSTREAM_RETRIES.labels(self.name, error.code).inc()
            logger.warning(
                "retrying upstream request",
                extra={
                    "upstream": self.name,
                    "path": path,
                    "attempt": attempt,
                    "delay_s": round(delay, 3),
                    "reason": error.code,
                },
            )
            await asyncio.sleep(delay)

    async def _send(self, method: str, path: str, params: Mapping[str, Any]) -> httpx.Response:
        async with self._semaphore:
            if self._rate_limiter:
                await self._rate_limiter.acquire()
            started = time.perf_counter()
            try:
                response = await self._client.request(method, path, params=params)
            except httpx.TimeoutException:
                metrics.UPSTREAM_REQUESTS.labels(self.name, "timeout").inc()
                raise
            except httpx.TransportError:
                metrics.UPSTREAM_REQUESTS.labels(self.name, "connection_error").inc()
                raise
            finally:
                elapsed = time.perf_counter() - started
                metrics.UPSTREAM_LATENCY.labels(self.name).observe(elapsed)
        metrics.UPSTREAM_REQUESTS.labels(self.name, str(response.status_code)).inc()
        logger.debug(
            "upstream request",
            extra={
                "upstream": self.name,
                "http_method": method,
                "path": path,
                "status": response.status_code,
                "duration_ms": round(elapsed * 1000, 2),
            },
        )
        return response

    def _backoff(self, attempt: int) -> float:
        """Exponential backoff with full jitter, so retrying clients don't all hit the upstream together."""
        ceiling = min(self._backoff_max, self._backoff_base * (2**attempt))
        return random.uniform(0, ceiling)  # noqa: S311 - jitter, not cryptography

    def _error_for(self, response: httpx.Response) -> UpstreamError:
        status = response.status_code
        # The upstream body can contain anything, so it goes to logs only, never to the API caller.
        logger.info(
            "upstream error response",
            extra={"upstream": self.name, "status": status, "body": response.text[:500]},
        )
        extra = {"upstream": self.name, "upstream_status": status}
        if status == 429:
            retry_after = parse_retry_after(response.headers.get("Retry-After"))
            return UpstreamRateLimitedError(f"{self.name} is rate limiting requests.", retry_after=retry_after, **extra)
        if status in (401, 403):
            return UpstreamAuthError(f"{self.name} rejected the service's credentials.", **extra)
        if status == 404:
            return UpstreamNotFoundError(f"{self.name} has no such resource.", **extra)
        return UpstreamError(f"{self.name} responded with HTTP {status}.", **extra)
