from __future__ import annotations

import pytest

from api_ingest.core.errors import ConfigurationError, PluginNotFoundError
from api_ingest.framework.cache import MemoryCache
from api_ingest.framework.manager import PluginManager
from tests.conftest import make_settings
from tests.fakes import EchoPlugin, EchoSettings, make_registry


def _manager(**settings: object) -> PluginManager:
    return PluginManager(
        make_registry(),
        make_settings(**settings),
        MemoryCache(),
        plugin_settings={"echo": EchoSettings(_env_file=None)},  # type: ignore[call-arg]
    )


async def test_start_get_and_stop() -> None:
    manager = _manager()
    await manager.start()
    plugin = manager.get("echo")
    assert isinstance(plugin, EchoPlugin)
    assert plugin.started
    assert list(manager) == [plugin]
    assert len(manager) == 1
    assert await manager.is_ready()

    await manager.stop()
    assert plugin.stopped
    assert len(manager) == 0
    assert not await manager.is_ready()


async def test_unknown_plugin_lookup() -> None:
    manager = _manager()
    await manager.start()
    with pytest.raises(PluginNotFoundError):
        manager.get("nope")
    await manager.stop()


async def test_enabling_an_unknown_plugin_fails_startup() -> None:
    with pytest.raises(ConfigurationError, match="not found"):
        await _manager(enabled_plugins=["echo", "typo"]).start()


async def test_disabling_every_plugin_fails_startup() -> None:
    manager = PluginManager(make_registry(), make_settings(), MemoryCache())
    manager._settings.enabled_plugins = []
    with pytest.raises(ConfigurationError, match="No plugins enabled"):
        await manager.start()


async def test_failed_startup_releases_resources() -> None:
    class Broken(EchoPlugin):
        async def startup(self) -> None:
            raise RuntimeError("cannot warm up")

    manager = PluginManager(
        make_registry(Broken),
        make_settings(),
        MemoryCache(),
        plugin_settings={"echo": EchoSettings(_env_file=None)},  # type: ignore[call-arg]
    )
    with pytest.raises(RuntimeError, match="cannot warm up"):
        await manager.start()
    assert len(manager) == 0


async def test_shutdown_errors_are_logged_not_raised(caplog: pytest.LogCaptureFixture) -> None:
    class NoisyShutdown(EchoPlugin):
        async def shutdown(self) -> None:
            raise RuntimeError("cleanup failed")

    manager = PluginManager(
        make_registry(NoisyShutdown),
        make_settings(),
        MemoryCache(),
        plugin_settings={"echo": EchoSettings(_env_file=None)},  # type: ignore[call-arg]
    )
    await manager.start()
    await manager.stop()
    assert "plugin shutdown failed" in caplog.text
