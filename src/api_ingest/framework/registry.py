"""Plugin registry and factory.

* **Registration**: ``@register_plugin`` records a plugin *class* when its package is imported, after
  checking its declaration (names, modules, models). A broken plugin fails at startup, not when its
  first request arrives.
* **Discovery**: ``discover_plugins`` imports every package under ``api_ingest.plugins``, plus any
  installed distribution that advertises the ``api_ingest.plugins`` entry-point group. New products
  can then ship as separate packages without changing this service.
* **Factory**: ``PluginRegistry.create`` builds a configured plugin *instance*: it resolves the
  plugin's settings and builds its HTTP client.

The registry only holds classes. Live instances belong to a ``PluginManager`` owned by each app.
"""

from __future__ import annotations

import importlib
import logging
import pkgutil
import re
from collections.abc import Iterator
from importlib.metadata import entry_points
from typing import TYPE_CHECKING, Final

from pydantic import BaseModel

from api_ingest.core.errors import ConfigurationError
from api_ingest.framework.http import ApiClient
from api_ingest.framework.plugin import Plugin, PluginSettings

if TYPE_CHECKING:
    from api_ingest.core.config import Settings
    from api_ingest.framework.cache import Cache

logger = logging.getLogger(__name__)

ENTRY_POINT_GROUP: Final = "api_ingest.plugins"
BUILTIN_PLUGINS_PACKAGE: Final = "api_ingest.plugins"
_PLUGIN_NAME: Final = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
_MODULE_NAME: Final = re.compile(r"^[a-z][a-z0-9-]{1,39}$")


class PluginRegistry:
    def __init__(self) -> None:
        self._plugins: dict[str, type[Plugin]] = {}

    def register[P: type[Plugin]](self, plugin_cls: P) -> P:
        self._validate(plugin_cls)
        existing = self._plugins.get(plugin_cls.name)
        if existing is not None and existing is not plugin_cls:
            raise ConfigurationError(
                f"Plugin name '{plugin_cls.name}' is used by both {existing.__qualname__} "
                f"and {plugin_cls.__qualname__}."
            )
        self._plugins[plugin_cls.name] = plugin_cls
        return plugin_cls

    def unregister(self, name: str) -> None:
        """Forget a plugin class (mainly for tests). Unknown names are ignored."""
        self._plugins.pop(name, None)

    def get(self, name: str) -> type[Plugin]:
        try:
            return self._plugins[name]
        except KeyError:
            raise ConfigurationError(f"Unknown plugin '{name}'. Registered: {self.names()}") from None

    def names(self) -> list[str]:
        return sorted(self._plugins)

    def __contains__(self, name: object) -> bool:
        return name in self._plugins

    def __iter__(self) -> Iterator[type[Plugin]]:
        return iter(self._plugins.values())

    def __len__(self) -> int:
        return len(self._plugins)

    # --- Factory ------------------------------------------------------------------------------------ #
    def create(
        self,
        name: str,
        *,
        app_settings: Settings,
        cache: Cache,
        plugin_settings: PluginSettings | None = None,
    ) -> Plugin:
        plugin_cls = self.get(name)
        settings = plugin_settings or self.load_settings(plugin_cls)
        http = ApiClient(
            name=plugin_cls.title,
            base_url=settings.base_url,
            timeout_seconds=settings.timeout_seconds or app_settings.http_timeout_seconds,
            max_retries=(settings.max_retries if settings.max_retries is not None else app_settings.http_max_retries),
            max_concurrency=min(settings.max_concurrency, app_settings.http_max_connections),
            rate_limit_per_second=settings.rate_limit_per_second,
            headers=plugin_cls.http_headers(settings),
        )
        return plugin_cls(settings=settings, http=http, cache=cache)

    @staticmethod
    def load_settings(plugin_cls: type[Plugin]) -> PluginSettings:
        prefix = f"APP_{plugin_cls.name.upper()}_"
        try:
            return plugin_cls.settings_model(_env_prefix=prefix)
        except ValueError as exc:
            raise ConfigurationError(f"Invalid settings for plugin '{plugin_cls.name}' ({prefix}*): {exc}") from exc

    # --- Validation --------------------------------------------------------------------------------- #
    @staticmethod
    def _validate(plugin_cls: type[Plugin]) -> None:
        where = plugin_cls.__qualname__
        for attr in ("name", "title", "description", "settings_model", "modules"):
            if not hasattr(plugin_cls, attr):
                raise ConfigurationError(f"{where} must define '{attr}'.")
        if not _PLUGIN_NAME.fullmatch(plugin_cls.name):
            raise ConfigurationError(f"{where}: plugin name '{plugin_cls.name}' must match {_PLUGIN_NAME.pattern}")
        if not issubclass(plugin_cls.settings_model, PluginSettings):
            raise ConfigurationError(f"{where}: settings_model must subclass PluginSettings.")
        if not plugin_cls.modules:
            raise ConfigurationError(f"{where}: a plugin must expose at least one module.")

        seen: set[str] = set()
        for module in plugin_cls.modules:
            m_where = f"{where}.{module.__qualname__}"
            for attr in ("name", "summary", "params_model", "result_model"):
                if not hasattr(module, attr):
                    raise ConfigurationError(f"{m_where} must define '{attr}'.")
            if not _MODULE_NAME.fullmatch(module.name):
                raise ConfigurationError(f"{m_where}: module name '{module.name}' must match {_MODULE_NAME.pattern}")
            if module.name in seen:
                raise ConfigurationError(f"{where}: duplicate module name '{module.name}'.")
            for attr in ("params_model", "result_model"):
                model = getattr(module, attr)
                if not (isinstance(model, type) and issubclass(model, BaseModel)):
                    raise ConfigurationError(f"{m_where}.{attr} must be a Pydantic model class.")
            seen.add(module.name)


#: Default registry that the ``@register_plugin`` decorator writes to.
registry: Final = PluginRegistry()


def register_plugin[P: type[Plugin]](plugin_cls: P) -> P:
    """Class decorator: make a plugin known to the service."""
    return registry.register(plugin_cls)


def discover_plugins(package: str = BUILTIN_PLUGINS_PACKAGE, *, include_entry_points: bool = True) -> None:
    """Import built-in plugin packages and installed third-party plugins, triggering their registration.

    Sub-packages whose name starts with ``_`` (e.g. ``_template``) are skipped.
    """
    pkg = importlib.import_module(package)
    for info in pkgutil.iter_modules(pkg.__path__):
        if info.ispkg and not info.name.startswith("_"):
            importlib.import_module(f"{package}.{info.name}")

    if include_entry_points:
        for ep in entry_points(group=ENTRY_POINT_GROUP):
            logger.info("loading external plugin", extra={"entry_point": ep.name, "value": ep.value})
            ep.load()
