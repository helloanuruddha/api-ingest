"""Runtime owner of live plugin instances: builds them at startup and tears them down at shutdown."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterator, Mapping

from api_ingest.core.config import Settings
from api_ingest.core.errors import ConfigurationError, PluginNotFoundError
from api_ingest.framework.cache import Cache
from api_ingest.framework.plugin import Plugin, PluginSettings
from api_ingest.framework.registry import PluginRegistry

logger = logging.getLogger(__name__)


class PluginManager:
    def __init__(
        self,
        registry: PluginRegistry,
        settings: Settings,
        cache: Cache,
        *,
        plugin_settings: Mapping[str, PluginSettings] | None = None,
    ) -> None:
        self._registry = registry
        self._settings = settings
        self._cache = cache
        self._plugin_settings = dict(plugin_settings or {})
        self._plugins: dict[str, Plugin] = {}

    async def start(self) -> None:
        requested = [n for n in self._settings.enabled_plugins if n != "*"]
        if unknown := sorted(set(requested) - set(self._registry.names())):
            raise ConfigurationError(f"Enabled plugins not found: {unknown}. Available: {self._registry.names()}")

        names = [n for n in self._registry.names() if self._settings.plugin_enabled(n)]
        if not names:
            raise ConfigurationError("No plugins enabled; check APP_ENABLED_PLUGINS.")

        try:
            for name in names:
                plugin = self._registry.create(
                    name,
                    app_settings=self._settings,
                    cache=self._cache,
                    plugin_settings=self._plugin_settings.get(name),
                )
                self._plugins[name] = plugin
                await plugin.startup()
                logger.info(
                    "plugin started",
                    extra={"plugin_name": name, "modules": [m.name for m in plugin.iter_modules()]},
                )
        except Exception:
            await self.stop()  # Release clients already opened before failing startup.
            raise

    async def stop(self) -> None:
        plugins, self._plugins = list(self._plugins.values()), {}
        results = await asyncio.gather(*(self._stop_one(p) for p in plugins), return_exceptions=True)
        for plugin, result in zip(plugins, results, strict=True):
            if isinstance(result, BaseException):
                logger.error("plugin shutdown failed", extra={"plugin_name": plugin.name}, exc_info=result)

    @staticmethod
    async def _stop_one(plugin: Plugin) -> None:
        try:
            await plugin.shutdown()
        finally:
            await plugin.http.aclose()

    async def is_ready(self) -> bool:
        results = await asyncio.gather(*(p.is_ready() for p in self._plugins.values()))
        return bool(self._plugins) and all(results)

    def get(self, name: str) -> Plugin:
        try:
            return self._plugins[name]
        except KeyError:
            raise PluginNotFoundError(
                f"Plugin '{name}' is not available.", plugin=name, available=sorted(self._plugins)
            ) from None

    def __iter__(self) -> Iterator[Plugin]:
        return iter(self._plugins.values())

    def __len__(self) -> int:
        return len(self._plugins)
