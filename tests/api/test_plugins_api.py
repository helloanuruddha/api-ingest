from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest
import respx
from asgi_lifespan import LifespanManager

from tests.conftest import build_app
from tests.fakes import ECHO_URL

GREET = "/v1/plugins/echo/modules/greet"


async def _client(**settings: object) -> AsyncIterator[httpx.AsyncClient]:
    app = build_app(**settings)
    async with (
        LifespanManager(app) as manager,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=manager.app), base_url="http://test") as client,
    ):
        yield client


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    async for c in _client():
        yield c


@pytest.fixture
async def secured_client() -> AsyncIterator[httpx.AsyncClient]:
    async for c in _client(api_keys=["key-old", "key-new"]):
        yield c


@pytest.fixture
def upstream() -> AsyncIterator[respx.MockRouter]:
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{ECHO_URL}/greet").mock(
            side_effect=lambda req: httpx.Response(200, json={"greeting": f"Hello {req.url.params['name']}"})
        )
        yield router


# --- Catalogue ------------------------------------------------------------------------------------- #
async def test_list_plugins(client: httpx.AsyncClient) -> None:
    response = await client.get("/v1/plugins")
    assert response.status_code == 200
    [plugin] = response.json()
    assert plugin["name"] == "echo"
    greet = plugin["modules"][0]
    assert greet["path"] == GREET
    assert greet["cache_ttl_seconds"] == 60
    assert greet["params_schema"]["required"] == ["name"]


async def test_get_plugin(client: httpx.AsyncClient) -> None:
    response = await client.get("/v1/plugins/echo")
    assert response.json()["title"] == "Echo"


async def test_get_unknown_plugin(client: httpx.AsyncClient) -> None:
    response = await client.get("/v1/plugins/nope")
    assert response.status_code == 404
    assert response.json()["code"] == "plugin_not_found"
    assert response.json()["extra"]["available"] == ["echo"]


# --- Module execution ------------------------------------------------------------------------------ #
async def test_run_module_then_cache_hit(client: httpx.AsyncClient, upstream: respx.MockRouter) -> None:
    first = await client.get(GREET, params={"name": "Ada", "excited": "true"}, headers={"X-Request-ID": "r1"})
    second = await client.get(GREET, params={"name": "Ada", "excited": "true"})

    assert first.status_code == 200
    body = first.json()
    assert body["plugin"] == "echo"
    assert body["module"] == "greet"
    assert body["params"] == {"name": "Ada", "excited": True}
    assert body["data"] == {"message": "Hello Ada!"}
    assert body["meta"]["cached"] is False
    assert body["meta"]["request_id"] == "r1"
    assert first.headers["X-Cache"] == "MISS"

    assert second.json()["meta"]["cached"] is True
    assert second.headers["X-Cache"] == "HIT"
    assert upstream.calls.call_count == 1


async def test_invalid_query_params(client: httpx.AsyncClient) -> None:
    response = await client.get(GREET, params={"name": "x" * 50})
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "invalid_parameters"
    assert body["errors"][0]["loc"] == ["query", "name"]


async def test_missing_required_param(client: httpx.AsyncClient) -> None:
    response = await client.get(GREET)
    assert response.status_code == 422


async def test_unknown_module(client: httpx.AsyncClient) -> None:
    response = await client.get("/v1/plugins/echo/modules/nope")
    assert response.status_code == 404
    assert response.json()["code"] == "module_not_found"


async def test_unknown_plugin_module_route(client: httpx.AsyncClient) -> None:
    response = await client.get("/v1/plugins/nope/modules/greet")
    assert response.status_code == 404
    assert response.json()["code"] == "plugin_not_found"


@respx.mock
async def test_upstream_failure_maps_to_bad_gateway(client: httpx.AsyncClient) -> None:
    respx.get(f"{ECHO_URL}/greet").respond(500, text="stack trace from upstream")
    response = await client.get(GREET, params={"name": "Ada"})
    assert response.status_code == 502
    assert response.json()["code"] == "upstream_error"
    assert "stack trace" not in response.text


@respx.mock
async def test_upstream_rate_limit_passes_retry_after(client: httpx.AsyncClient) -> None:
    respx.get(f"{ECHO_URL}/greet").respond(429, headers={"Retry-After": "120"})
    response = await client.get(GREET, params={"name": "Ada"})
    assert response.status_code == 503
    assert response.headers["Retry-After"] == "120"


# --- Authentication -------------------------------------------------------------------------------- #
async def test_auth_disabled_by_default(client: httpx.AsyncClient) -> None:
    assert (await client.get("/v1/plugins")).status_code == 200


async def test_missing_api_key(secured_client: httpx.AsyncClient) -> None:
    response = await secured_client.get("/v1/plugins")
    assert response.status_code == 401
    assert response.json()["code"] == "unauthenticated"


async def test_wrong_api_key(secured_client: httpx.AsyncClient) -> None:
    response = await secured_client.get("/v1/plugins", headers={"X-API-Key": "guess"})
    assert response.status_code == 401


@pytest.mark.parametrize("key", ["key-old", "key-new"])
async def test_any_configured_key_is_accepted(secured_client: httpx.AsyncClient, key: str) -> None:
    assert (await secured_client.get("/v1/plugins", headers={"X-API-Key": key})).status_code == 200


async def test_probes_and_metrics_need_no_key(secured_client: httpx.AsyncClient) -> None:
    for path in ("/healthz", "/readyz", "/metrics"):
        assert (await secured_client.get(path)).status_code == 200


# --- Metrics and OpenAPI --------------------------------------------------------------------------- #
async def test_metrics_use_route_templates(client: httpx.AsyncClient, upstream: respx.MockRouter) -> None:
    await client.get(GREET, params={"name": "Metrics"})
    await client.get("/some/random/path/123")
    text = (await client.get("/metrics")).text

    assert 'route="/v1/plugins/echo/modules/greet"' in text
    assert 'route="<unmatched>"' in text
    assert "/some/random/path/123" not in text
    assert 'api_ingest_module_executions_total{module="greet",outcome="fetched",plugin="echo"}' in text
    assert 'api_ingest_upstream_requests_total{status="200",upstream="Echo"}' in text


async def test_openapi_documents_each_module(client: httpx.AsyncClient) -> None:
    spec = (await client.get("/openapi.json")).json()
    operation = spec["paths"][GREET]["get"]
    assert operation["operationId"] == "echo__greet"
    assert operation["tags"] == ["Echo"]
    assert {p["name"] for p in operation["parameters"]} == {"name", "excited"}
    schema_ref = operation["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]
    assert "Greeting" in schema_ref
    assert "/v1/plugins/{plugin_name}/modules/{module_name}" not in spec["paths"]
    assert "APIKeyHeader" in spec["components"]["securitySchemes"]


async def test_disabled_plugin_has_no_routes() -> None:
    from api_ingest.main import create_app
    from tests.conftest import make_settings
    from tests.fakes import make_registry

    app = create_app(make_settings(enabled_plugins=["other"]), registry=make_registry())
    paths = {getattr(r, "path", "") for r in app.routes}
    assert GREET not in paths
