from __future__ import annotations

import sys
import textwrap
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import BaseModel

from api_ingest.core.errors import ConfigurationError
from api_ingest.framework import registry as registry_module
from api_ingest.framework.cache import MemoryCache
from api_ingest.framework.registry import PluginRegistry, discover_plugins
from tests.conftest import make_settings
from tests.fakes import EchoPlugin, EchoSettings, Greet


def _plugin(**attrs: Any) -> type[EchoPlugin]:
    """A variant of the echo plugin with some class attributes replaced."""
    return type("Variant", (EchoPlugin,), attrs)


def test_register_and_lookup() -> None:
    registry = PluginRegistry()
    assert registry.register(EchoPlugin) is EchoPlugin
    assert registry.get("echo") is EchoPlugin
    assert registry.names() == ["echo"]
    assert "echo" in registry
    assert list(registry) == [EchoPlugin]
    assert len(registry) == 1


def test_unregister() -> None:
    registry = PluginRegistry()
    registry.register(EchoPlugin)
    registry.unregister("echo")
    registry.unregister("never-registered")
    assert len(registry) == 0


def test_registering_same_class_twice_is_idempotent() -> None:
    registry = PluginRegistry()
    registry.register(EchoPlugin)
    registry.register(EchoPlugin)
    assert len(registry) == 1


def test_name_collision_is_rejected() -> None:
    registry = PluginRegistry()
    registry.register(EchoPlugin)
    with pytest.raises(ConfigurationError, match="used by both"):
        registry.register(_plugin())


def test_unknown_plugin() -> None:
    with pytest.raises(ConfigurationError, match="Unknown plugin 'nope'"):
        PluginRegistry().get("nope")


class _NotAModel:
    pass


class _OtherSettings(BaseModel):
    pass


@pytest.mark.parametrize(
    ("attrs", "message"),
    [
        ({"name": "Bad-Name"}, "plugin name"),
        ({"modules": ()}, "at least one module"),
        ({"settings_model": _OtherSettings}, "subclass PluginSettings"),
        ({"modules": (Greet, Greet)}, "duplicate module name 'greet'"),
        ({"modules": (type("M", (Greet,), {"name": "Bad Name"}),)}, "module name"),
        ({"modules": (type("M", (Greet,), {"params_model": _NotAModel}),)}, "params_model must be a Pydantic"),
    ],
)
def test_invalid_declarations_fail_fast(attrs: dict[str, Any], message: str) -> None:
    with pytest.raises(ConfigurationError, match=message):
        PluginRegistry().register(_plugin(**attrs))


def test_missing_plugin_attribute() -> None:
    class Incomplete:
        __qualname__ = "Incomplete"

    with pytest.raises(ConfigurationError, match="must define 'name'"):
        PluginRegistry().register(Incomplete)  # type: ignore[type-var]


def test_missing_module_attribute() -> None:
    class Bare:
        name = "bare"

    with pytest.raises(ConfigurationError, match="must define 'summary'"):
        PluginRegistry().register(_plugin(modules=(Bare,)))


async def test_factory_builds_configured_instance() -> None:
    registry = PluginRegistry()
    registry.register(EchoPlugin)
    settings = EchoSettings(_env_file=None, timeout_seconds=3)  # type: ignore[call-arg]
    plugin = registry.create("echo", app_settings=make_settings(), cache=MemoryCache(), plugin_settings=settings)
    try:
        assert isinstance(plugin, EchoPlugin)
        assert plugin.settings is settings
        assert plugin.http.name == "Echo"
        assert [m.name for m in plugin.iter_modules()] == ["greet", "uncached"]
        assert "echo" in repr(plugin)
    finally:
        await plugin.http.aclose()


def test_settings_are_read_from_prefixed_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ECHO_MAX_CONCURRENCY", "7")
    assert PluginRegistry.load_settings(EchoPlugin).max_concurrency == 7


def test_invalid_env_settings_are_a_configuration_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ECHO_MAX_CONCURRENCY", "lots")
    with pytest.raises(ConfigurationError, match="APP_ECHO_"):
        PluginRegistry.load_settings(EchoPlugin)


def test_discovery_imports_packages_and_skips_private_ones(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "fake_plugins"
    (root / "alpha").mkdir(parents=True)
    (root / "_template").mkdir()
    (root / "__init__.py").write_text("")
    (root / "alpha" / "__init__.py").write_text("LOADED = True\n")
    (root / "_template" / "__init__.py").write_text(textwrap.dedent("raise RuntimeError('must not be imported')\n"))
    monkeypatch.syspath_prepend(str(tmp_path))

    loaded: list[str] = []
    fake_ep = SimpleNamespace(name="ext", value="ext:plugin", load=lambda: loaded.append("ext"))
    monkeypatch.setattr(registry_module, "entry_points", lambda group: [fake_ep])

    discover_plugins("fake_plugins")

    assert sys.modules["fake_plugins.alpha"].LOADED is True
    assert "fake_plugins._template" not in sys.modules
    assert loaded == ["ext"]


def test_discovery_can_skip_entry_points(monkeypatch: pytest.MonkeyPatch) -> None:
    def explode(group: str) -> list[Any]:
        raise AssertionError("entry points should not be read")

    monkeypatch.setattr(registry_module, "entry_points", explode)
    discover_plugins(include_entry_points=False)
