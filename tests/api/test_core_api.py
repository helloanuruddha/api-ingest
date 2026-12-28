from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI, Query

from api_ingest.core.errors import PluginNotFoundError, UpstreamRateLimitedError
from tests.conftest import build_app


@pytest.fixture
def app() -> FastAPI:
    app = build_app()

    @app.get("/_test/boom")
    async def boom() -> None:
        raise RuntimeError("secret internal detail")

    @app.get("/_test/missing-plugin")
    async def missing() -> None:
        raise PluginNotFoundError("Plugin 'nope' is not registered.", plugin="nope")

    @app.get("/_test/rate-limited")
    async def rate_limited() -> None:
        raise UpstreamRateLimitedError(retry_after=12.4)

    @app.get("/_test/validated")
    async def validated(count: int = Query(ge=1)) -> dict[str, int]:
        return {"count": count}

    return app


async def test_root_describes_service(client: httpx.AsyncClient) -> None:
    body = (await client.get("/")).json()
    assert body["service"] == "api-ingest"
    assert body["docs"] == "/docs"


async def test_liveness(client: httpx.AsyncClient) -> None:
    response = await client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_readiness_when_started(client: httpx.AsyncClient) -> None:
    response = await client.get("/readyz")
    assert response.status_code == 200
    assert response.json()["status"] == "ready"


async def test_readiness_before_startup(app: FastAPI) -> None:
    # No lifespan: the app has not finished starting.
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/readyz")
    assert response.status_code == 503
    assert response.json() == {"status": "starting"}


@pytest.mark.parametrize(
    ("failing", "status_code", "status"),
    [
        ("cache", 200, "degraded"),  # the cache fails open: keep receiving traffic
        ("plugins", 503, "not_ready"),
    ],
)
async def test_readiness_when_a_check_fails(app: FastAPI, failing: str, status_code: int, status: str) -> None:
    async def ok() -> bool:
        return True

    async def broken() -> bool:
        raise ConnectionError("down")

    async with LifespanManager(app) as manager:
        # Replace the checks the app registered itself, so this also covers which ones are optional.
        for checks in (app.state.readiness_checks, app.state.optional_checks):
            for name in checks:
                checks[name] = broken if name == failing else ok
        transport = httpx.ASGITransport(app=manager.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/readyz")

    assert response.status_code == status_code
    expected = {name: "fail" if name == failing else "ok" for name in ("plugins", "cache")}
    assert response.json() == {"status": status, "checks": expected}


async def test_request_id_is_generated(client: httpx.AsyncClient) -> None:
    response = await client.get("/healthz")
    assert len(response.headers["X-Request-ID"]) == 32


async def test_request_id_is_propagated(client: httpx.AsyncClient) -> None:
    response = await client.get("/healthz", headers={"X-Request-ID": "trace-abc"})
    assert response.headers["X-Request-ID"] == "trace-abc"


async def test_unknown_route_returns_problem(client: httpx.AsyncClient) -> None:
    response = await client.get("/nope")
    assert response.status_code == 404
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["code"] == "http_404"


async def test_app_error_rendered_as_problem(client: httpx.AsyncClient) -> None:
    response = await client.get("/_test/missing-plugin", headers={"X-Request-ID": "rid-1"})
    body = response.json()
    assert response.status_code == 404
    assert body == {
        "type": "about:blank",
        "title": "Plugin not found",
        "status": 404,
        "detail": "Plugin 'nope' is not registered.",
        "instance": "/_test/missing-plugin",
        "code": "plugin_not_found",
        "request_id": "rid-1",
        "extra": {"plugin": "nope"},
    }


async def test_rate_limit_sets_retry_after(client: httpx.AsyncClient) -> None:
    response = await client.get("/_test/rate-limited")
    assert response.status_code == 503
    assert response.headers["Retry-After"] == "12"


async def test_validation_error_lists_fields(client: httpx.AsyncClient) -> None:
    response = await client.get("/_test/validated", params={"count": 0})
    body = response.json()
    assert response.status_code == 422
    assert body["code"] == "invalid_parameters"
    assert body["errors"][0]["loc"] == ["query", "count"]


async def test_unhandled_exception_hides_details(client: httpx.AsyncClient) -> None:
    response = await client.get("/_test/boom", headers={"X-Request-ID": "rid-500"})
    body = response.json()
    assert response.status_code == 500
    assert body["code"] == "internal_error"
    assert body["request_id"] == "rid-500"
    assert response.headers["X-Request-ID"] == "rid-500"
    assert "secret internal detail" not in response.text


async def test_docs_can_be_disabled() -> None:
    app = build_app(docs_enabled=False)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/docs")).status_code == 404
        assert (await client.get("/openapi.json")).status_code == 404


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    async with (
        LifespanManager(app) as manager,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=manager.app), base_url="http://test") as client,
    ):
        yield client
