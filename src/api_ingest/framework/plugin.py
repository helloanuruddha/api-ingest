"""The contracts every integration implements.

A **Plugin** represents one third-party product (e.g. a weather API). It owns that product's settings
and its HTTP client, and exposes one or more **Modules**.

A **Module** is one data set the product offers (e.g. "current conditions"). Each module is a class
with typed input and output models, so routing, validation and API docs come from its declaration
rather than from ``if module == ...`` branches.

A module's work is split by the Template Method ``run``:

    fetch(params)        -> raw     # I/O only: call the third party, validate its payload
    process(raw, params) -> result  # pure: normalise + business rules, unit-testable without HTTP

The framework adds caching, single-flight de-duplication, metrics and logging around ``run``, so
plugin code contains only product-specific logic.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, ClassVar, final

from pydantic import BaseModel, Field, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from api_ingest.core.errors import InvalidParametersError, ModuleNotFoundInPluginError

if TYPE_CHECKING:
    from api_ingest.framework.cache import Cache
    from api_ingest.framework.http import ApiClient


class PluginSettings(BaseSettings):
    """Base settings every plugin gets. Subclass it to add product-specific options.

    Values are read from ``APP_<PLUGIN_NAME>_<FIELD>``, e.g. ``APP_OPEN_METEO_TIMEOUT_SECONDS=5``.
    Unset optional fields fall back to the service-wide defaults.
    """

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    base_url: str
    timeout_seconds: float | None = Field(default=None, gt=0)
    max_retries: int | None = Field(default=None, ge=0, le=10)
    max_concurrency: int = Field(default=10, ge=1, le=200)
    rate_limit_per_second: float | None = Field(default=None, gt=0)
    cache_ttl_seconds: int | None = Field(default=None, ge=0, description="Overrides module defaults.")


@dataclass(frozen=True, slots=True)
class ModuleOutput[ResultT: BaseModel]:
    data: ResultT
    partial: bool
    """Some upstream data failed to load, so the framework caches this result only briefly."""


class Module[ParamsT: BaseModel, RawT, ResultT: BaseModel](ABC):
    """One data set offered by a plugin."""

    name: ClassVar[str]
    """URL slug, unique within the plugin, e.g. ``"daily-summary"``."""
    summary: ClassVar[str]
    description: ClassVar[str] = ""
    params_model: ClassVar[type[BaseModel]]
    result_model: ClassVar[type[BaseModel]]
    cache_ttl_seconds: ClassVar[int | None] = None
    """Default freshness of results. ``None`` uses the service default; ``0`` disables caching."""
    cache_version: ClassVar[int] = 1
    """Bump when the result model changes shape, so stale cached entries are never served."""

    def __init__(self, plugin: Plugin) -> None:
        self.plugin = plugin

    @property
    def http(self) -> ApiClient:
        return self.plugin.http

    @property
    def cache(self) -> Cache:
        return self.plugin.cache

    def parse_params(self, raw: Mapping[str, Any]) -> ParamsT:
        try:
            return self.params_model.model_validate(raw)  # type: ignore[return-value]
        except ValidationError as exc:
            errors = [
                {"loc": ["query", *map(str, e["loc"])], "msg": e["msg"], "type": e["type"]}
                for e in exc.errors(include_url=False)
            ]
            raise InvalidParametersError(f"Invalid parameters for module '{self.name}'.", errors=errors) from exc

    @final
    async def run(self, params: ParamsT) -> ModuleOutput[ResultT]:
        raw = await self.fetch(params)
        return ModuleOutput(data=self.process(raw, params), partial=self.is_partial(raw))

    def is_partial(self, raw: RawT) -> bool:
        """Whether a temporary upstream failure left gaps in ``raw``. Override in modules that tolerate them."""
        return False

    @abstractmethod
    async def fetch(self, params: ParamsT) -> RawT:
        """Call the third party and return its (validated) payload. No business logic here."""

    @abstractmethod
    def process(self, raw: RawT, params: ParamsT) -> ResultT:
        """Turn the raw payload into the result. Pure: no I/O, so it is unit-testable on fixtures."""


type AnyModule = Module[Any, Any, Any]


class Plugin(ABC):
    """One third-party product."""

    name: ClassVar[str]
    """Identifier used in URLs and settings, e.g. ``"open_meteo"``."""
    title: ClassVar[str]
    description: ClassVar[str]
    homepage: ClassVar[str | None] = None
    settings_model: ClassVar[type[PluginSettings]]
    modules: ClassVar[tuple[type[AnyModule], ...]]

    def __init__(self, settings: PluginSettings, http: ApiClient, cache: Cache) -> None:
        self.settings = settings
        self.http = http
        self.cache = cache
        self._modules: dict[str, AnyModule] = {module.name: module(self) for module in self.modules}

    @classmethod
    def http_headers(cls, settings: PluginSettings) -> Mapping[str, str]:
        """Extra headers for every outbound request, e.g. an API key taken from ``settings``."""
        return {}

    # Lifecycle hooks. Override when a plugin needs to warm up or release resources. ------------------ #
    async def startup(self) -> None:  # noqa: B027 - intentionally optional hook
        """Called once when the service starts. Raise to fail startup."""

    async def shutdown(self) -> None:  # noqa: B027 - intentionally optional hook
        """Called once when the service stops."""

    async def is_ready(self) -> bool:
        """Readiness of this plugin. Keep it cheap and don't call the third party: probes run often."""
        return True

    # ------------------------------------------------------------------------------------------------ #
    def get_module(self, name: str) -> AnyModule:
        try:
            return self._modules[name]
        except KeyError:
            raise ModuleNotFoundInPluginError(
                f"Plugin '{self.name}' has no module '{name}'.",
                plugin=self.name,
                available=sorted(self._modules),
            ) from None

    def iter_modules(self) -> Iterator[AnyModule]:
        return iter(self._modules.values())

    def __repr__(self) -> str:
        return f"<{type(self).__name__} name={self.name!r} modules={sorted(self._modules)}>"
