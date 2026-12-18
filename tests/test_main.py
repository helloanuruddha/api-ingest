from __future__ import annotations

import pytest
from asgi_lifespan import LifespanManager

from api_ingest.core.errors import ConfigurationError
from api_ingest.main import create_app
from tests.conftest import make_settings


async def test_startup_fails_fast_on_bad_plugin_configuration() -> None:
    app = create_app(make_settings(enabled_plugins=["does_not_exist"]))
    with pytest.raises(ConfigurationError, match="does_not_exist"):
        async with LifespanManager(app):
            pass
