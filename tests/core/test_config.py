from __future__ import annotations

import pytest
from pydantic import ValidationError

from tests.conftest import make_settings


def test_list_settings_accept_comma_separated_values() -> None:
    settings = make_settings(enabled_plugins="open_meteo, hacker_news", api_keys="k1,k2")
    assert settings.enabled_plugins == ["open_meteo", "hacker_news"]
    assert [k.get_secret_value() for k in settings.api_keys] == ["k1", "k2"]


def test_list_settings_read_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENABLED_PLUGINS", "hacker_news")
    assert make_settings().enabled_plugins == ["hacker_news"]


def test_wildcard_enables_every_plugin() -> None:
    settings = make_settings()
    assert settings.plugin_enabled("anything")


def test_explicit_plugin_list_filters() -> None:
    settings = make_settings(enabled_plugins=["open_meteo"])
    assert settings.plugin_enabled("open_meteo")
    assert not settings.plugin_enabled("hacker_news")


def test_auth_is_disabled_without_keys() -> None:
    assert not make_settings().auth_enabled
    assert make_settings(api_keys=["secret"]).auth_enabled


def test_api_keys_are_not_leaked_in_repr() -> None:
    assert "super-secret" not in repr(make_settings(api_keys=["super-secret"]))


@pytest.mark.parametrize("url", ["redis://localhost:6379/0", "rediss://user:pw@host:6380"])
def test_valid_redis_urls(url: str) -> None:
    assert make_settings(redis_url=url).redis_url is not None


def test_invalid_redis_url_is_rejected() -> None:
    with pytest.raises(ValidationError, match="redis://"):
        make_settings(redis_url="http://localhost")
