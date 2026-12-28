"""Runs a module with the cross-cutting concerns plugins shouldn't have to implement themselves:

1. validate request parameters against the module's ``params_model``
2. serve from cache when fresh
3. otherwise run the module, with concurrent identical requests collapsed into one upstream call
4. store the result for the module's TTL, or only briefly when it is partial
"""

from __future__ import annotations

import hashlib
import logging
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final

from pydantic import BaseModel, ValidationError

from api_ingest.core import metrics
from api_ingest.core.context import module_var, plugin_var
from api_ingest.framework.cache import Cache
from api_ingest.framework.concurrency import SingleFlight
from api_ingest.framework.plugin import AnyModule, Plugin

logger = logging.getLogger(__name__)

#: Upper limit on the TTL of partial results: long enough to shield a struggling upstream from repeated
#: calls, short enough that callers get the full result soon after it recovers.
PARTIAL_RESULT_TTL_SECONDS: Final = 10


@dataclass(frozen=True, slots=True)
class Execution:
    plugin: str
    module: str
    params: BaseModel
    data: BaseModel
    cached: bool
    fetched_at: datetime
    duration_ms: float


class ModuleExecutor:
    def __init__(self, cache: Cache, default_ttl_seconds: int) -> None:
        self._cache = cache
        self._default_ttl = default_ttl_seconds
        self._single_flight = SingleFlight()

    async def execute(self, plugin: Plugin, module_name: str, raw_params: Mapping[str, Any]) -> Execution:
        started = time.perf_counter()
        module = plugin.get_module(module_name)
        plugin_token, module_token = plugin_var.set(plugin.name), module_var.set(module.name)
        outcome = "error"
        try:
            params = module.parse_params(raw_params)
            key = self.cache_key(plugin, module, params)
            ttl = self.ttl_for(plugin, module)

            cached = await self._from_cache(module, key) if ttl > 0 else None
            if cached is not None:
                data, fetched_at = cached
                hit = True
            else:
                data, fetched_at = await self._single_flight.do(key, lambda: self._produce(module, params, key, ttl))
                hit = False

            execution = Execution(
                plugin=plugin.name,
                module=module.name,
                params=params,
                data=data,
                cached=hit,
                fetched_at=fetched_at,
                duration_ms=round((time.perf_counter() - started) * 1000, 2),
            )
            outcome = "cache_hit" if hit else "fetched"
            logger.info(
                "module executed",
                extra={"cache_hit": hit, "duration_ms": execution.duration_ms},
            )
            return execution
        finally:
            metrics.MODULE_EXECUTIONS.labels(plugin.name, module.name, outcome).inc()
            metrics.MODULE_LATENCY.labels(plugin.name, module.name).observe(time.perf_counter() - started)
            module_var.reset(module_token)
            plugin_var.reset(plugin_token)

    async def _produce(self, module: AnyModule, params: BaseModel, key: str, ttl: int) -> tuple[BaseModel, datetime]:
        output = await module.run(params)
        data = output.data
        fetched_at = datetime.now(UTC)
        if output.partial:
            ttl = min(ttl, PARTIAL_RESULT_TTL_SECONDS)
        if ttl > 0:
            entry = {"fetched_at": fetched_at.isoformat(), "data": data.model_dump(mode="json")}
            await self._cache.set(key, entry, ttl)
        return data, fetched_at

    async def _from_cache(self, module: AnyModule, key: str) -> tuple[BaseModel, datetime] | None:
        entry = await self._cache.get(key)
        if entry is None:
            return None
        try:
            return module.result_model.model_validate(entry["data"]), datetime.fromisoformat(entry["fetched_at"])
        except KeyError, TypeError, ValueError, ValidationError:
            # An entry written by an incompatible version: treat it as a miss and let it be overwritten.
            logger.warning("discarding unreadable cache entry", extra={"cache_key": key})
            return None

    def ttl_for(self, plugin: Plugin, module: AnyModule) -> int:
        """Plugin setting (operator override) > module default (author's choice) > service default."""
        if plugin.settings.cache_ttl_seconds is not None:
            return plugin.settings.cache_ttl_seconds
        if module.cache_ttl_seconds is not None:
            return module.cache_ttl_seconds
        return self._default_ttl

    @staticmethod
    def cache_key(plugin: Plugin, module: AnyModule, params: BaseModel) -> str:
        digest = hashlib.sha256(params.model_dump_json().encode()).hexdigest()[:32]
        return f"{plugin.name}:{module.name}:v{module.cache_version}:{digest}"
