from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
from asgi_lifespan import LifespanManager

from api_ingest.framework.plugin import Plugin, PluginSettings
from api_ingest.framework.registry import PluginRegistry
from api_ingest.main import create_app
from tests.conftest import make_settings


def load_fixture(directory: Path, name: str) -> Any:
    return json.loads((directory / "fixtures" / name).read_text(encoding="utf-8"))


@asynccontextmanager
async def serve_plugin(plugin_cls: type[Plugin], settings: PluginSettings) -> AsyncIterator[httpx.AsyncClient]:
    """An in-process client for an app serving one real plugin with explicit settings."""
    registry = PluginRegistry()
    registry.register(plugin_cls)
    app = create_app(make_settings(), registry=registry, plugin_settings={plugin_cls.name: settings})
    async with (
        LifespanManager(app) as manager,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=manager.app), base_url="http://test") as client,
    ):
        yield client
