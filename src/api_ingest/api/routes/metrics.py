"""Prometheus scrape endpoint.

It is served on the app port but not authenticated. Expose only ``/v1`` and ``/healthz`` through the
public ingress or reverse proxy, so ``/metrics`` stays reachable only from the internal network.
"""

from __future__ import annotations

from fastapi import APIRouter, Response

from api_ingest.core.metrics import render_latest

router = APIRouter(tags=["ops"])


@router.get("/metrics", include_in_schema=False)
async def metrics() -> Response:
    body, content_type = render_latest()
    return Response(body, media_type=content_type)
