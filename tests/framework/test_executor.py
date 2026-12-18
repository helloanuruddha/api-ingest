from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import httpx
import pytest
import respx

from api_ingest.core.errors import InvalidParametersError, ModuleNotFoundInPluginError
from api_ingest.framework.cache import MemoryCache
from api_ingest.framework.executor import ModuleExecutor
from api_ingest.framework.manager import PluginManager
from api_ingest.framework.plugin import Plugin
from tests.conftest import make_settings
from tests.fakes import ECHO_URL, EchoSettings, Greeting, make_registry


@pytest.fixture
def cache() -> MemoryCache:
    return MemoryCache()


@pytest.fixture
async def plugin(cache: MemoryCache) -> AsyncIterator[Plugin]:
    manager = PluginManager(
        make_registry(),
        make_settings(),
        cache,
        plugin_settings={"echo": EchoSettings(_env_file=None)},  # type: ignore[call-arg]
    )
    await manager.start()
    yield manager.get("echo")
    await manager.stop()


@pytest.fixture
def executor(cache: MemoryCache) -> ModuleExecutor:
    return ModuleExecutor(cache, default_ttl_seconds=300)


@respx.mock
async def test_runs_module_then_serves_from_cache(plugin: Plugin, executor: ModuleExecutor) -> None:
    route = respx.get(f"{ECHO_URL}/greet", params={"name": "Ada"}).respond(json={"greeting": "Hello Ada"})

    first = await executor.execute(plugin, "greet", {"name": "Ada", "excited": "true"})
    second = await executor.execute(plugin, "greet", {"name": "Ada", "excited": "true"})

    assert first.data == Greeting(message="Hello Ada!")
    assert (first.cached, second.cached) == (False, True)
    assert second.data == first.data
    assert second.fetched_at == first.fetched_at  # cached responses report when data was really fetched
    assert route.call_count == 1


@respx.mock
async def test_different_params_are_cached_separately(plugin: Plugin, executor: ModuleExecutor) -> None:
    route = respx.get(f"{ECHO_URL}/greet").mock(
        side_effect=lambda req: httpx.Response(200, json={"greeting": f"Hi {req.url.params['name']}"})
    )
    a = await executor.execute(plugin, "greet", {"name": "Ada"})
    b = await executor.execute(plugin, "greet", {"name": "Bob"})
    assert (a.data.message, b.data.message) == ("Hi Ada", "Hi Bob")  # type: ignore[attr-defined]
    assert route.call_count == 2


@respx.mock
async def test_concurrent_identical_requests_hit_upstream_once(plugin: Plugin, executor: ModuleExecutor) -> None:
    async def slow(_: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.02)
        return httpx.Response(200, json={"greeting": "Hello"})

    route = respx.get(f"{ECHO_URL}/greet").mock(side_effect=slow)
    results = await asyncio.gather(*(executor.execute(plugin, "uncached", {"name": "Ada"}) for _ in range(5)))
    assert {r.data.message for r in results} == {"Hello"}  # type: ignore[attr-defined]
    assert route.call_count == 1


@respx.mock
async def test_zero_ttl_module_is_never_cached(plugin: Plugin, executor: ModuleExecutor, cache: MemoryCache) -> None:
    route = respx.get(f"{ECHO_URL}/greet").respond(json={"greeting": "Hello"})
    await executor.execute(plugin, "uncached", {"name": "Ada"})
    second = await executor.execute(plugin, "uncached", {"name": "Ada"})
    assert not second.cached
    assert route.call_count == 2
    assert len(cache) == 0


async def test_invalid_params_are_reported_per_field(plugin: Plugin, executor: ModuleExecutor) -> None:
    with pytest.raises(InvalidParametersError) as exc_info:
        await executor.execute(plugin, "greet", {"name": ""})
    assert exc_info.value.extra["errors"][0]["loc"] == ["query", "name"]


async def test_unknown_module(plugin: Plugin, executor: ModuleExecutor) -> None:
    with pytest.raises(ModuleNotFoundInPluginError) as exc_info:
        await executor.execute(plugin, "nope", {})
    assert exc_info.value.extra["available"] == ["greet", "uncached"]


@respx.mock
async def test_unreadable_cache_entry_is_treated_as_miss(
    plugin: Plugin, executor: ModuleExecutor, cache: MemoryCache
) -> None:
    route = respx.get(f"{ECHO_URL}/greet").respond(json={"greeting": "Hello"})
    params = plugin.get_module("greet").parse_params({"name": "Ada"})
    await cache.set(ModuleExecutor.cache_key(plugin, plugin.get_module("greet"), params), {"bad": 1}, 60)

    result = await executor.execute(plugin, "greet", {"name": "Ada"})
    assert not result.cached
    assert route.call_count == 1


def test_ttl_precedence(plugin: Plugin, executor: ModuleExecutor) -> None:
    greet, uncached = plugin.get_module("greet"), plugin.get_module("uncached")
    assert executor.ttl_for(plugin, greet) == 60  # module default
    assert executor.ttl_for(plugin, uncached) == 0
    type(greet).cache_ttl_seconds = None
    try:
        assert executor.ttl_for(plugin, greet) == 300  # service default
    finally:
        type(greet).cache_ttl_seconds = 60
    plugin.settings.cache_ttl_seconds = 5
    assert executor.ttl_for(plugin, greet) == 5  # operator override wins


def test_cache_key_includes_version_and_params(plugin: Plugin) -> None:
    module = plugin.get_module("greet")
    key_a = ModuleExecutor.cache_key(plugin, module, module.parse_params({"name": "Ada"}))
    key_b = ModuleExecutor.cache_key(plugin, module, module.parse_params({"name": "Bob"}))
    assert key_a.startswith("echo:greet:v1:")
    assert key_a != key_b
