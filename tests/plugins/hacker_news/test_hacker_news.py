from __future__ import annotations

import re
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from api_ingest.framework.cache import MemoryCache
from api_ingest.framework.executor import PARTIAL_RESULT_TTL_SECONDS
from api_ingest.plugins.hacker_news import HackerNewsPlugin, HackerNewsSettings
from api_ingest.plugins.hacker_news import plugin as plugin_module
from tests.plugins.conftest import load_fixture, serve_plugin

HERE = Path(__file__).parent
API = "https://hacker-news.firebaseio.com/v0"
TOP = "/v1/plugins/hacker_news/modules/top-stories"
USER = "/v1/plugins/hacker_news/modules/user-activity"
NOW = datetime.fromtimestamp(1797550000, tz=UTC)  # shortly after the newest recorded story

RECORDED = load_fixture(HERE, "recorded.json")


def _items_by_id() -> dict[int, dict[str, Any]]:
    return {item["id"]: item for item in RECORDED["items"] + RECORDED["user_items"]}


# The real API answers 200 with the JSON literal `null` for unknown users and items.
NULL = httpx.Response(200, content=b"null", headers={"Content-Type": "application/json"})


def _json(payload: Any) -> httpx.Response:
    return httpx.Response(200, json=payload)


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plugin_module, "_utc_now", lambda: NOW)


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    settings = HackerNewsSettings(_env_file=None, max_retries=0)  # type: ignore[call-arg]
    async with serve_plugin(HackerNewsPlugin, settings) as client:
        yield client


@pytest.fixture
def items() -> dict[int, dict[str, Any] | None]:
    """Mutable item store behind the mocked API. Tests may edit or remove entries."""
    return dict(_items_by_id())


@pytest.fixture
def api(items: dict[int, dict[str, Any] | None]) -> Iterator[respx.MockRouter]:
    def item_route(request: httpx.Request) -> httpx.Response:
        item_id = int(re.search(r"/item/(\d+)\.json", request.url.path).group(1))  # type: ignore[union-attr]
        if items.get(item_id) == "FAIL":
            return httpx.Response(500)
        item = items.get(item_id)
        return _json(item) if item is not None else NULL  # unknown -> literal null, like the real API

    with respx.mock(assert_all_called=False) as router:
        router.get(f"{API}/topstories.json", name="top").respond(json=RECORDED["topstories"])
        router.get(f"{API}/user/pg.json").respond(json=RECORDED["user"])
        router.get(url__regex=rf"{API}/user/.+\.json").mock(return_value=NULL)
        router.get(url__regex=rf"{API}/item/\d+\.json", name="item").mock(side_effect=item_route)
        yield router


# --- top-stories ------------------------------------------------------------------------------------ #
async def test_top_stories_keep_feed_order(client: httpx.AsyncClient, api: respx.MockRouter) -> None:
    response = await client.get(TOP)
    assert response.status_code == 200, response.text
    data = response.json()["data"]

    assert data["feed"] == "top"
    assert (data["scanned"], data["unavailable"]) == (4, 0)
    assert [s["rank"] for s in data["stories"]] == [1, 2, 3, 4]
    first = data["stories"][0]
    assert first["title"] == "Mistral 5 Nano and Flash"
    assert first["domain"] == "mistral.ai"
    assert first["score"] == 1117
    assert first["comments"] == 308
    assert first["kind"] == "story"
    assert first["age_hours"] == 4.88  # (1797550000 - 1797532437) / 3600
    assert first["discussion_url"] == "https://news.ycombinator.com/item?id=50940325"
    assert data["stats"]["stories"] == 4
    assert data["stats"]["kinds"] == {"story": 4}


async def test_top_stories_sorted_by_trending(client: httpx.AsyncClient, api: respx.MockRouter) -> None:
    stories = (await client.get(TOP, params={"sort": "trending"})).json()["data"]["stories"]
    scores = [s["trending_score"] for s in stories]
    assert scores == sorted(scores, reverse=True)
    # Age decay changes the order: it must differ from ranking by raw points.
    by_score = [s["id"] for s in sorted(stories, key=lambda s: s["score"], reverse=True)]
    assert [s["id"] for s in stories] != by_score


async def test_min_score_and_limit(client: httpx.AsyncClient, api: respx.MockRouter) -> None:
    data = (await client.get(TOP, params={"min_score": 200})).json()["data"]
    assert all(s["score"] >= 200 for s in data["stories"])
    assert len(data["stories"]) == 3  # the 140-point story is dropped

    api["item"].calls.reset()
    data = (await client.get(TOP, params={"limit": 2})).json()["data"]
    assert data["scanned"] == 2
    assert len(data["stories"]) == 2


async def test_partial_failures_are_reported_not_fatal(
    client: httpx.AsyncClient, api: respx.MockRouter, items: dict[int, Any]
) -> None:
    first, second, third, *_ = RECORDED["topstories"]
    items[first] = "FAIL"  # upstream error for one item
    items[second] = None  # item vanished
    items[third] = {**items[third], "deleted": True}
    data = (await client.get(TOP)).json()["data"]
    assert data["unavailable"] == 2
    assert [s["rank"] for s in data["stories"]] == [4]


@pytest.mark.parametrize(
    ("path", "params", "item_id", "full_ttl"),
    [
        (TOP, {}, RECORDED["topstories"][0], 120),
        (USER, {"username": "pg", "limit": 4}, RECORDED["user"]["submitted"][0], 600),
    ],
)
@pytest.mark.parametrize("state", ["FAIL", None])
async def test_only_failed_items_shorten_the_cache_ttl(
    client: httpx.AsyncClient,
    api: respx.MockRouter,
    items: dict[int, Any],
    monkeypatch: pytest.MonkeyPatch,
    path: str,
    params: dict[str, Any],
    item_id: int,
    full_ttl: int,
    state: str | None,
) -> None:
    ttls: dict[str, int] = {}
    original_set = MemoryCache.set

    async def recording_set(self: MemoryCache, key: str, value: Any, ttl_seconds: int) -> None:
        ttls[key] = ttl_seconds
        await original_set(self, key, value, ttl_seconds)

    monkeypatch.setattr(MemoryCache, "set", recording_set)
    items[item_id] = state
    response = await client.get(path, params=params)
    assert response.json()["data"]["unavailable"] == 1

    # A failed item may load next time; a vanished one never will, so that result is as good as it gets.
    module = path.rsplit("/", 1)[-1]
    [ttl] = [ttl for key, ttl in ttls.items() if key.startswith(f"hacker_news:{module}:")]
    assert ttl == (PARTIAL_RESULT_TTL_SECONDS if state == "FAIL" else full_ttl)


async def test_all_items_failing_is_an_upstream_error(
    client: httpx.AsyncClient, api: respx.MockRouter, items: dict[int, Any]
) -> None:
    for item_id in RECORDED["topstories"]:
        items[item_id] = "FAIL"
    response = await client.get(TOP)
    assert response.status_code == 502


async def test_items_are_cached_across_requests(client: httpx.AsyncClient, api: respx.MockRouter) -> None:
    await client.get(TOP, params={"sort": "score"})
    await client.get(TOP, params={"sort": "comments"})  # new module cache key, but items come from cache
    assert api["top"].call_count == 2
    assert api["item"].call_count == 4


async def test_invalid_feed(client: httpx.AsyncClient) -> None:
    assert (await client.get(TOP, params={"feed": "worst"})).status_code == 422


# --- user-activity ---------------------------------------------------------------------------------- #
async def test_user_activity(client: httpx.AsyncClient, api: respx.MockRouter) -> None:
    response = await client.get(USER, params={"username": "pg", "limit": 4})
    assert response.status_code == 200, response.text
    data = response.json()["data"]

    profile = data["profile"]
    assert profile["username"] == "pg"
    assert profile["karma"] == 157316
    assert profile["created_at"] == "2006-10-09T18:21:32Z"
    assert profile["account_age_days"] == 7374

    activity = data["activity"]
    assert (activity["items_analysed"], activity["stories"], activity["comments"]) == (4, 2, 2)
    assert activity["total_story_points"] == 516
    assert activity["average_story_score"] == 258.0
    assert activity["active_days"] == 3  # two submissions share 2023-08-27

    assert [s["score"] for s in data["top_stories"]] == [374, 142]
    assert data["top_stories"][0]["rank"] is None
    assert data["unavailable"] == 0


async def test_unknown_user(client: httpx.AsyncClient, api: respx.MockRouter) -> None:
    response = await client.get(USER, params={"username": "nobody_here"})
    assert response.status_code == 404
    assert response.json()["code"] == "user_not_found"


@pytest.mark.parametrize("username", ["a", "has space", "x" * 16, "../etc"])
async def test_invalid_username(client: httpx.AsyncClient, username: str) -> None:
    assert (await client.get(USER, params={"username": username})).status_code == 422


def test_plugin_is_discovered() -> None:
    from api_ingest.framework.registry import discover_plugins, registry

    discover_plugins(include_entry_points=False)
    assert registry.get("hacker_news") is HackerNewsPlugin
