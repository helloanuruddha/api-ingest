"""Open-Meteo weather plugin. Importing this package registers it."""

from api_ingest.plugins.open_meteo.plugin import OpenMeteoPlugin, OpenMeteoSettings

__all__ = ["OpenMeteoPlugin", "OpenMeteoSettings"]
