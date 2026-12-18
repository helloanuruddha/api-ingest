"""Prometheus metrics.

Label values are always bounded: route *templates* rather than raw paths, plugin and module names
from the registry, and upstream status codes. A caller can't create new time series by varying the URL.

The service runs one process per pod (see ``__main__``), so the default single-process registry is
correct and ``/metrics`` reports the whole pod.
"""

from __future__ import annotations

from typing import Final

from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, Counter, Histogram, generate_latest

_LATENCY_BUCKETS: Final = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30)

HTTP_REQUESTS: Final = Counter(
    "api_ingest_http_requests",
    "Inbound HTTP requests.",
    ["method", "route", "status"],
)
HTTP_LATENCY: Final = Histogram(
    "api_ingest_http_request_duration_seconds",
    "Inbound HTTP request latency.",
    ["method", "route"],
    buckets=_LATENCY_BUCKETS,
)
MODULE_EXECUTIONS: Final = Counter(
    "api_ingest_module_executions",
    "Module executions by outcome (fetched, cache_hit, error).",
    ["plugin", "module", "outcome"],
)
MODULE_LATENCY: Final = Histogram(
    "api_ingest_module_duration_seconds",
    "Module execution latency, including cache lookups.",
    ["plugin", "module"],
    buckets=_LATENCY_BUCKETS,
)
UPSTREAM_REQUESTS: Final = Counter(
    "api_ingest_upstream_requests",
    "Outbound requests to third-party APIs, by HTTP status or failure kind.",
    ["upstream", "status"],
)
UPSTREAM_LATENCY: Final = Histogram(
    "api_ingest_upstream_request_duration_seconds",
    "Outbound request latency to third-party APIs.",
    ["upstream"],
    buckets=_LATENCY_BUCKETS,
)
UPSTREAM_RETRIES: Final = Counter(
    "api_ingest_upstream_retries",
    "Retries of outbound requests, by reason.",
    ["upstream", "reason"],
)


def render_latest() -> tuple[bytes, str]:
    return generate_latest(REGISTRY), CONTENT_TYPE_LATEST
