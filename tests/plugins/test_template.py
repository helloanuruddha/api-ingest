"""Keeps the copy-me template working: if the framework changes, this test breaks before a new plugin does."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator

import httpx
import pytest
import respx

from api_ingest.framework.registry import discover_plugins, registry
from api_ingest.plugins._template import TemplatePlugin, TemplateSettings
from api_ingest.plugins._template.rules import is_notable
from tests.plugins.conftest import serve_plugin

URL = "/v1/plugins/template/modules/items"


@pytest.fixture(autouse=True, scope="module")
def _isolate_global_registry() -> Iterator[None]:
    """Importing the template registers it globally; undo that so other tests never see it."""
    yield
    registry.unregister("template")


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    settings = TemplateSettings(_env_file=None, api_key="test-key", max_retries=0)  # type: ignore[call-arg]
    async with serve_plugin(TemplatePlugin, settings) as client:
        yield client


@respx.mock
async def test_template_module_runs_end_to_end(client: httpx.AsyncClient) -> None:
    route = respx.get("https://api.example.com/v1/items").respond(
        json={"items": [{"id": 1, "name": " a ", "value": 150}, {"id": 2, "name": "b"}]}
    )
    response = await client.get(URL, params={"query": "x", "limit": 5})

    assert response.status_code == 200, response.text
    assert response.json()["data"] == {
        "items": [
            {"id": 1, "name": "a", "value": 150.0, "is_notable": True},
            {"id": 2, "name": "b", "value": None, "is_notable": False},
        ],
        "total_value": 150.0,
    }
    assert route.calls.last.request.headers["Authorization"] == "Bearer test-key"


@respx.mock
async def test_template_not_found(client: httpx.AsyncClient) -> None:
    respx.get("https://api.example.com/v1/items").respond(json={"items": []})
    response = await client.get(URL, params={"query": "x"})
    assert response.status_code == 404
    assert response.json()["code"] == "template_thing_not_found"


def test_template_without_api_key_sends_no_auth_header() -> None:
    settings = TemplateSettings(_env_file=None)  # type: ignore[call-arg]
    assert TemplatePlugin.http_headers(settings) == {}


def test_rules() -> None:
    assert is_notable(100)
    assert not is_notable(99.9)
    assert not is_notable(None)


def test_template_is_never_discovered(monkeypatch: pytest.MonkeyPatch) -> None:
    from api_ingest.framework import registry as registry_module

    imported: list[str] = []
    real_import = registry_module.importlib.import_module

    def spy(name: str) -> object:
        imported.append(name)
        return real_import(name)

    monkeypatch.setattr(registry_module.importlib, "import_module", spy)
    discover_plugins(include_entry_points=False)

    assert "api_ingest.plugins.open_meteo" in imported
    assert not any("_template" in name for name in imported)
