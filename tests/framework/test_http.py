from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import httpx
import pytest
import respx
from pydantic import BaseModel

from api_ingest.core.errors import (
    UpstreamAuthError,
    UpstreamBadResponseError,
    UpstreamError,
    UpstreamNotFoundError,
    UpstreamRateLimitedError,
    UpstreamTimeoutError,
)
from api_ingest.framework.http import ApiClient, parse_retry_after

BASE = "https://api.example.test"


class Item(BaseModel):
    id: int
    title: str


@pytest.fixture
async def client() -> AsyncIterator[ApiClient]:
    client = ApiClient(
        name="Example",
        base_url=BASE,
        max_retries=2,
        backoff_base_seconds=0.001,
        backoff_max_seconds=0.002,
        max_retry_after_seconds=5,
        headers={"X-Api-Key": "k"},
    )
    yield client
    await client.aclose()


@pytest.fixture(autouse=True)
def no_real_sleep(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Record retry delays instead of waiting them out."""
    delays: list[float] = []

    async def fake_sleep(delay: float) -> None:
        delays.append(delay)

    monkeypatch.setattr("api_ingest.framework.http.asyncio.sleep", fake_sleep)
    return delays


@respx.mock
async def test_get_json_sends_default_and_plugin_headers(client: ApiClient) -> None:
    route = respx.get(f"{BASE}/items", params={"q": "x"}).respond(json={"ok": True})
    assert await client.get_json("/items", params={"q": "x", "skip": None}) == {"ok": True}
    request = route.calls.last.request
    assert request.headers["X-Api-Key"] == "k"
    assert request.headers["User-Agent"].startswith("api-ingest/")
    assert "skip" not in str(request.url)  # None-valued params are dropped


@respx.mock
async def test_get_model_validates_payload(client: ApiClient) -> None:
    respx.get(f"{BASE}/items").respond(json=[{"id": 1, "title": "a"}])
    assert await client.get_model("/items", list[Item]) == [Item(id=1, title="a")]


@respx.mock
async def test_get_model_rejects_unexpected_shape(client: ApiClient) -> None:
    respx.get(f"{BASE}/items").respond(json=[{"id": "not-a-number"}])
    with pytest.raises(UpstreamBadResponseError):
        await client.get_model("/items", list[Item])


@respx.mock
async def test_non_json_body_is_a_bad_response(client: ApiClient) -> None:
    respx.get(f"{BASE}/items").respond(text="<html>oops</html>")
    with pytest.raises(UpstreamBadResponseError, match="not valid JSON"):
        await client.get_json("/items")


@respx.mock
async def test_retries_server_errors_then_succeeds(client: ApiClient, no_real_sleep: list[float]) -> None:
    route = respx.get(f"{BASE}/items").mock(
        side_effect=[httpx.Response(503), httpx.Response(500), httpx.Response(200, json=[])]
    )
    assert await client.get_json("/items") == []
    assert route.call_count == 3
    assert len(no_real_sleep) == 2


@respx.mock
async def test_gives_up_after_max_retries(client: ApiClient) -> None:
    route = respx.get(f"{BASE}/items").respond(502)
    with pytest.raises(UpstreamError) as exc_info:
        await client.get_json("/items")
    assert route.call_count == 3  # first try + 2 retries
    assert exc_info.value.extra["upstream_status"] == 502


@respx.mock
async def test_honours_short_retry_after(client: ApiClient, no_real_sleep: list[float]) -> None:
    respx.get(f"{BASE}/items").mock(
        side_effect=[httpx.Response(429, headers={"Retry-After": "2"}), httpx.Response(200, json={})]
    )
    await client.get_json("/items")
    assert no_real_sleep == [2.0]


@respx.mock
async def test_long_retry_after_fails_fast(client: ApiClient, no_real_sleep: list[float]) -> None:
    route = respx.get(f"{BASE}/items").respond(429, headers={"Retry-After": "600"})
    with pytest.raises(UpstreamRateLimitedError) as exc_info:
        await client.get_json("/items")
    assert route.call_count == 1
    assert exc_info.value.retry_after == 600
    assert no_real_sleep == []


@respx.mock
async def test_timeouts_are_retried_then_mapped(client: ApiClient) -> None:
    route = respx.get(f"{BASE}/items").mock(side_effect=httpx.ReadTimeout("slow"))
    with pytest.raises(UpstreamTimeoutError):
        await client.get_json("/items")
    assert route.call_count == 3


@respx.mock
async def test_connection_errors_are_mapped(client: ApiClient) -> None:
    respx.get(f"{BASE}/items").mock(side_effect=httpx.ConnectError("refused"))
    with pytest.raises(UpstreamError, match="Could not connect"):
        await client.get_json("/items")


@pytest.mark.parametrize(
    ("status", "error"),
    [(401, UpstreamAuthError), (403, UpstreamAuthError), (404, UpstreamNotFoundError), (400, UpstreamError)],
)
@respx.mock
async def test_client_errors_are_not_retried(client: ApiClient, status: int, error: type[Exception]) -> None:
    route = respx.get(f"{BASE}/items").respond(status, text="secret upstream body")
    with pytest.raises(error) as exc_info:
        await client.get_json("/items")
    assert route.call_count == 1
    assert "secret upstream body" not in str(exc_info.value)


@respx.mock
async def test_rate_limited_client_still_completes() -> None:
    client = ApiClient(name="Paced", base_url=BASE, rate_limit_per_second=1000)
    respx.get(f"{BASE}/x").respond(json=1)
    try:
        assert await client.get_json("/x") == 1
    finally:
        await client.aclose()


def test_parse_retry_after_seconds() -> None:
    assert parse_retry_after("120") == 120.0


def test_parse_retry_after_http_date() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    header = format_datetime(now + timedelta(seconds=30), usegmt=True)
    assert parse_retry_after(header, now=now) == 30.0


@pytest.mark.parametrize("value", [None, "", "soon", "-5"])
def test_parse_retry_after_invalid(value: str | None) -> None:
    assert parse_retry_after(value) is None


def test_parse_retry_after_past_date_is_zero() -> None:
    assert parse_retry_after("Wed, 21 Oct 2015 07:28:00 GMT") == 0.0
