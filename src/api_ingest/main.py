"""Application factory.

``create_app`` builds a fresh app from explicit ``Settings``. Nothing happens at import time, so tests
can build isolated apps with different configurations, and startup work runs in the lifespan where
failures stop the pod before it becomes ready.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from api_ingest import __version__
from api_ingest.api.middleware import RequestContextMiddleware
from api_ingest.api.problems import register_exception_handlers
from api_ingest.api.routes import health
from api_ingest.core.config import Settings, get_settings
from api_ingest.core.logging import configure_logging

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_format)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.readiness_checks = {}
        app.state.ready = True
        logger.info("service started", extra={"environment": settings.environment, "version": __version__})
        try:
            yield
        finally:
            app.state.ready = False
            logger.info("service stopped")

    app = FastAPI(
        title="api-ingest",
        version=__version__,
        summary="Pluggable third-party API ingestion and processing service.",
        lifespan=lifespan,
        docs_url="/docs" if settings.docs_enabled else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.docs_enabled else None,
    )
    app.state.settings = settings
    app.state.ready = False

    register_exception_handlers(app)
    app.add_middleware(RequestContextMiddleware)
    app.include_router(health.router)

    @app.get("/", include_in_schema=False)
    async def root() -> dict[str, str | None]:
        return {
            "service": settings.service_name,
            "version": __version__,
            "docs": "/docs" if settings.docs_enabled else None,
        }

    return app
