"""Cache abstraction with in-memory and Redis backends.

The cache is an optimisation, never a dependency. If Redis is unavailable, reads miss and writes are
dropped, so requests still succeed by calling the third party. ``/readyz`` reports the degradation.

Values are stored as JSON in both backends, so they behave the same: callers always get a fresh copy
and never a shared mutable object.
"""

from __future__ import annotations

import json
import logging
import time
from collections import OrderedDict
from typing import TYPE_CHECKING, Any, Protocol

from api_ingest.core.errors import ConfigurationError

if TYPE_CHECKING:
    from api_ingest.core.config import Settings

logger = logging.getLogger(__name__)


class Cache(Protocol):
    async def get(self, key: str) -> Any | None: ...
    async def set(self, key: str, value: Any, ttl_seconds: int) -> None: ...
    async def ping(self) -> bool: ...
    async def close(self) -> None: ...


class MemoryCache:
    """Per-process LRU cache with per-entry TTL. Good for local runs and single-replica deployments."""

    def __init__(self, max_entries: int = 10_000) -> None:
        self._max_entries = max_entries
        self._data: OrderedDict[str, tuple[float, str]] = OrderedDict()

    def __len__(self) -> int:
        return len(self._data)

    async def get(self, key: str) -> Any | None:
        entry = self._data.get(key)
        if entry is None:
            return None
        expires_at, payload = entry
        if expires_at <= time.monotonic():
            del self._data[key]
            return None
        self._data.move_to_end(key)
        return json.loads(payload)

    async def set(self, key: str, value: Any, ttl_seconds: int) -> None:
        if ttl_seconds <= 0:
            return
        self._data[key] = (time.monotonic() + ttl_seconds, json.dumps(value))
        self._data.move_to_end(key)
        while len(self._data) > self._max_entries:
            self._data.popitem(last=False)

    async def ping(self) -> bool:
        return True

    async def close(self) -> None:
        self._data.clear()


class RedisCache:
    """Shared cache across replicas. Every operation fails open: errors are logged and treated as a miss."""

    def __init__(self, client: Any, namespace: str = "api-ingest") -> None:
        self._client = client
        self._namespace = namespace

    @classmethod
    def from_url(cls, url: str, namespace: str = "api-ingest") -> RedisCache:
        try:
            from redis.asyncio import Redis
        except ImportError as exc:  # pragma: no cover - depends on installed extras
            raise ConfigurationError("cache_backend=redis needs the 'redis' extra: uv sync --extra redis") from exc
        client = Redis.from_url(url, socket_timeout=1.0, socket_connect_timeout=1.0, health_check_interval=30)
        return cls(client, namespace)

    def _key(self, key: str) -> str:
        return f"{self._namespace}:{key}"

    async def get(self, key: str) -> Any | None:
        try:
            payload = await self._client.get(self._key(key))
        except Exception:
            logger.warning("cache read failed", extra={"cache_key": key}, exc_info=True)
            return None
        return None if payload is None else json.loads(payload)

    async def set(self, key: str, value: Any, ttl_seconds: int) -> None:
        if ttl_seconds <= 0:
            return
        try:
            await self._client.set(self._key(key), json.dumps(value), ex=ttl_seconds)
        except Exception:
            logger.warning("cache write failed", extra={"cache_key": key}, exc_info=True)

    async def ping(self) -> bool:
        try:
            return bool(await self._client.ping())
        except Exception:
            return False

    async def close(self) -> None:
        await self._client.aclose()


def build_cache(settings: Settings) -> Cache:
    if settings.cache_backend == "memory":
        return MemoryCache(max_entries=settings.cache_max_entries)
    if settings.redis_url is None:
        raise ConfigurationError("cache_backend=redis requires APP_REDIS_URL")
    return RedisCache.from_url(settings.redis_url.get_secret_value(), namespace=settings.service_name)
