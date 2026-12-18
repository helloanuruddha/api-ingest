"""A small fake plugin that exercises the framework end to end without any real third party."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from api_ingest.framework import Module, Plugin, PluginSettings
from api_ingest.framework.registry import PluginRegistry

ECHO_URL = "https://echo.test"


class EchoSettings(PluginSettings):
    base_url: str = ECHO_URL
    max_retries: int | None = 0


class GreetParams(BaseModel):
    name: str = Field(min_length=1, max_length=20)
    excited: bool = False


class Greeting(BaseModel):
    message: str


class Greet(Module[GreetParams, dict[str, Any], Greeting]):
    name = "greet"
    summary = "Greets someone."
    params_model = GreetParams
    result_model = Greeting
    cache_ttl_seconds = 60

    async def fetch(self, params: GreetParams) -> dict[str, Any]:
        result: dict[str, Any] = await self.http.get_json("/greet", params={"name": params.name})
        return result

    def process(self, raw: dict[str, Any], params: GreetParams) -> Greeting:
        return Greeting(message=raw["greeting"] + ("!" if params.excited else ""))


class Uncached(Greet):
    name = "uncached"
    summary = "Never cached."
    cache_ttl_seconds = 0


class EchoPlugin(Plugin):
    name = "echo"
    title = "Echo"
    description = "Test double."
    settings_model = EchoSettings
    modules = (Greet, Uncached)

    started = False
    stopped = False

    async def startup(self) -> None:
        self.started = True

    async def shutdown(self) -> None:
        self.stopped = True


def make_registry(*plugins: type[Plugin]) -> PluginRegistry:
    registry = PluginRegistry()
    for plugin in plugins or (EchoPlugin,):
        registry.register(plugin)
    return registry
