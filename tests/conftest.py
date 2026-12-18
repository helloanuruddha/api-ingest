from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI

from api_ingest.core.config import Settings
from api_ingest.main import create_app
from tests.fakes import EchoSettings, make_registry


def build_app(**overrides: Any) -> FastAPI:
    """An app serving only the fake ``echo`` plugin, so tests never depend on real third parties."""
    return create_app(
        make_settings(**overrides),
        registry=make_registry(),
        plugin_settings={"echo": EchoSettings(_env_file=None)},  # type: ignore[call-arg]
    )


def make_settings(**overrides: Any) -> Settings:
    """Settings isolated from the developer's shell environment and any local .env file."""
    defaults: dict[str, Any] = {"environment": "test", "log_format": "json", "log_level": "DEBUG"}
    return Settings(_env_file=None, **(defaults | overrides))  # type: ignore[call-arg]


@pytest.fixture
def settings() -> Settings:
    return make_settings()


@pytest.fixture
def app_factory() -> Callable[..., FastAPI]:
    def _factory(**overrides: Any) -> FastAPI:
        return build_app(**overrides)

    return _factory


@pytest.fixture
def app() -> FastAPI:
    return build_app()


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    """An HTTP client bound to the app in-process, with startup and shutdown actually run."""
    async with (
        LifespanManager(app) as manager,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=manager.app), base_url="http://test") as client,
    ):
        yield client
