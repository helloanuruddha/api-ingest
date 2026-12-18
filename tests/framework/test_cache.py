from __future__ import annotations

from typing import Any

import pytest

from api_ingest.core.errors import ConfigurationError
from api_ingest.framework import cache as cache_module
from api_ingest.framework.cache import MemoryCache, RedisCache, build_cache
from tests.conftest import make_settings


async def test_memory_cache_round_trip_returns_copies() -> None:
    cache = MemoryCache()
    value = {"a": [1, 2]}
    await cache.set("k", value, ttl_seconds=60)
    first = await cache.get("k")
    assert first == value
    first["a"].append(3)  # mutating a result must not affect the cache
    assert await cache.get("k") == value


async def test_memory_cache_expires_entries(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [1000.0]
    monkeypatch.setattr(cache_module.time, "monotonic", lambda: clock[0])
    cache = MemoryCache()
    await cache.set("k", 1, ttl_seconds=10)
    clock[0] += 9
    assert await cache.get("k") == 1
    clock[0] += 2
    assert await cache.get("k") is None
    assert len(cache) == 0


async def test_memory_cache_evicts_least_recently_used() -> None:
    cache = MemoryCache(max_entries=2)
    await cache.set("a", 1, 60)
    await cache.set("b", 2, 60)
    await cache.get("a")  # "b" is now least recently used
    await cache.set("c", 3, 60)
    assert await cache.get("b") is None
    assert await cache.get("a") == 1
    assert await cache.get("c") == 3


async def test_memory_cache_ignores_zero_ttl_and_closes() -> None:
    cache = MemoryCache()
    await cache.set("k", 1, ttl_seconds=0)
    assert await cache.get("k") is None
    assert await cache.ping()
    await cache.set("k", 1, ttl_seconds=5)
    await cache.close()
    assert len(cache) == 0


class FakeRedis:
    def __init__(self, *, broken: bool = False) -> None:
        self.data: dict[str, Any] = {}
        self.broken = broken
        self.closed = False
        self.expiry: dict[str, int] = {}

    def _check(self) -> None:
        if self.broken:
            raise ConnectionError("redis unavailable")

    async def get(self, key: str) -> Any:
        self._check()
        return self.data.get(key)

    async def set(self, key: str, value: str, ex: int) -> None:
        self._check()
        self.data[key], self.expiry[key] = value, ex

    async def ping(self) -> bool:
        self._check()
        return True

    async def aclose(self) -> None:
        self.closed = True


async def test_redis_cache_namespaces_and_serialises() -> None:
    fake = FakeRedis()
    cache = RedisCache(fake, namespace="svc")
    await cache.set("k", {"x": 1}, ttl_seconds=30)
    assert fake.data == {"svc:k": '{"x": 1}'}
    assert fake.expiry == {"svc:k": 30}
    assert await cache.get("k") == {"x": 1}
    assert await cache.get("missing") is None
    await cache.set("zero", 1, ttl_seconds=0)
    assert "svc:zero" not in fake.data
    assert await cache.ping()
    await cache.close()
    assert fake.closed


async def test_redis_cache_fails_open() -> None:
    cache = RedisCache(FakeRedis(broken=True))
    await cache.set("k", 1, ttl_seconds=30)  # must not raise
    assert await cache.get("k") is None
    assert not await cache.ping()


def test_build_cache_memory() -> None:
    assert isinstance(build_cache(make_settings()), MemoryCache)


async def test_build_cache_redis() -> None:
    cache = build_cache(make_settings(cache_backend="redis", redis_url="redis://localhost:6379/0"))
    assert isinstance(cache, RedisCache)
    await cache.close()


def test_build_cache_redis_requires_url() -> None:
    with pytest.raises(ConfigurationError, match="APP_REDIS_URL"):
        build_cache(make_settings(cache_backend="redis"))
