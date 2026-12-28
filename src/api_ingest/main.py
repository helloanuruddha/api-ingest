"""Application factory.

``create_app`` builds a fresh app from explicit ``Settings``. Nothing happens at import time, so tests
can build isolated apps with different configurations. Startup work runs in the lifespan, so a
misconfigured plugin fails the pod before it ever becomes ready.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager

from fastapi import FastAPI

from api_ingest import __version__
from api_ingest.api.middleware import RequestContextMiddleware
from api_ingest.api.problems import register_exception_handlers
from api_ingest.api.routes import health, metrics, plugins
from api_ingest.core.config import Settings, get_settings
from api_ingest.core.logging import configure_logging
from api_ingest.framework.cache import build_cache
from api_ingest.framework.executor import ModuleExecutor
from api_ingest.framework.manager import PluginManager
from api_ingest.framework.plugin import PluginSettings
from api_ingest.framework.registry import PluginRegistry, discover_plugins
from api_ingest.framework.registry import registry as default_registry

logger = logging.getLogger(__name__)


def create_app(
    settings: Settings | None = None,
    *,
    registry: PluginRegistry | None = None,
    plugin_settings: Mapping[str, PluginSettings] | None = None,
) -> FastAPI:
    """Build the application.

    :param settings: service settings; read from the environment when omitted.
    :param registry: plugin classes to serve; defaults to auto-discovered built-in and installed plugins.
    :param plugin_settings: explicit settings per plugin name (tests); otherwise read from the environment.
    """
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_format)

    if registry is None:
        discover_plugins()
        registry = default_registry

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        cache = build_cache(settings)
        plugins = PluginManager(registry, settings, cache, plugin_settings=plugin_settings)
        try:
            await plugins.start()
            app.state.plugins = plugins
            app.state.executor = ModuleExecutor(cache, settings.cache_default_ttl_seconds)
            app.state.readiness_checks = {"plugins": plugins.is_ready}
            app.state.optional_checks = {"cache": cache.ping}  # fails open, so it never blocks readiness
            app.state.ready = True
            logger.info(
                "service started",
                extra={"environment": settings.environment, "version": __version__, "plugins": len(plugins)},
            )
            yield
        finally:
            app.state.ready = False
            await plugins.stop()
            await cache.close()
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
    app.include_router(metrics.router)
    app.include_router(plugins.build_router(registry, settings))

    @app.get("/", include_in_schema=False)
    async def root() -> dict[str, str | None]:
        return {
            "service": settings.service_name,
            "version": __version__,
            "docs": "/docs" if settings.docs_enabled else None,
        }

    return app
