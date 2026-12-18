"""Open-Meteo plugin definition."""

from __future__ import annotations

from pydantic import Field

from api_ingest.framework import Plugin, PluginSettings, register_plugin
from api_ingest.plugins.open_meteo.modules import Current, DailySummaryModule


class OpenMeteoSettings(PluginSettings):
    """Environment variables: ``APP_OPEN_METEO_<FIELD>``."""

    base_url: str = "https://api.open-meteo.com"
    geocoding_url: str = "https://geocoding-api.open-meteo.com/v1/search"
    geocoding_cache_ttl_seconds: int = Field(default=86_400, ge=0)
    # Free tier: 600 calls per minute. Pace well below that, so one busy pod can't exhaust the quota.
    rate_limit_per_second: float | None = Field(default=5.0, gt=0)


@register_plugin
class OpenMeteoPlugin(Plugin):
    name = "open_meteo"
    title = "Open-Meteo"
    description = "Weather conditions and forecasts from the free Open-Meteo API (no API key required)."
    homepage = "https://open-meteo.com"
    settings_model = OpenMeteoSettings
    modules = (Current, DailySummaryModule)

    settings: OpenMeteoSettings
