"""Open-Meteo modules: ``current`` and ``daily-summary``."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

from api_ingest.core.errors import UpstreamBadResponseError
from api_ingest.framework import Module
from api_ingest.plugins.open_meteo import rules
from api_ingest.plugins.open_meteo.models import (
    CurrentWeather,
    DailySummary,
    DailySummaryParams,
    DayForecast,
    Location,
    LocationNotFoundError,
    LocationParams,
)
from api_ingest.plugins.open_meteo.upstream import (
    CURRENT_FIELDS,
    DAILY_FIELDS,
    ForecastResponse,
    GeocodingResponse,
    GeocodingResult,
)

if TYPE_CHECKING:
    from api_ingest.plugins.open_meteo.plugin import OpenMeteoPlugin


@dataclass(frozen=True, slots=True)
class Fetched:
    """What ``fetch`` hands to ``process``: the resolved place plus the raw forecast."""

    place: GeocodingResult | None
    forecast: ForecastResponse


class _WeatherModule[ParamsT: LocationParams, ResultT: CurrentWeather | DailySummary](
    Module[ParamsT, Fetched, ResultT]
):
    """Shared behaviour: resolve the location, then query the forecast endpoint."""

    plugin: OpenMeteoPlugin

    async def _geocode(self, city: str) -> GeocodingResult:
        """City name to coordinates. Cached for a day, since places don't move."""
        settings = self.plugin.settings
        key = f"open_meteo:geocode:{city.casefold()}"
        if (cached := await self.cache.get(key)) is not None:
            return GeocodingResult.model_validate(cached)

        found = await self.http.get_model(
            settings.geocoding_url,  # absolute URL: a different host than the forecast API
            GeocodingResponse,
            params={"name": city, "count": 1, "language": "en", "format": "json"},
        )
        if not found.results:
            raise LocationNotFoundError(f"No place called '{city}' was found.", city=city)
        place = found.results[0]
        await self.cache.set(key, place.model_dump(mode="json"), settings.geocoding_cache_ttl_seconds)
        return place

    async def _forecast(self, params: LocationParams, **query: Any) -> Fetched:
        place = await self._geocode(params.city) if params.city else None
        latitude = place.latitude if place else params.latitude
        longitude = place.longitude if place else params.longitude
        forecast = await self.http.get_model(
            "/v1/forecast",
            ForecastResponse,
            # Always metric: business rules are defined in metric, and conversion happens on output.
            params={"latitude": latitude, "longitude": longitude, "timezone": "auto", **query},
        )
        return Fetched(place=place, forecast=forecast)

    @staticmethod
    def _location(fetched: Fetched) -> Location:
        place, forecast = fetched.place, fetched.forecast
        return Location(
            name=place.name if place else None,
            country=place.country if place else None,
            region=place.admin1 if place else None,
            latitude=forecast.latitude,
            longitude=forecast.longitude,
            timezone=forecast.timezone,
        )


class Current(_WeatherModule[LocationParams, CurrentWeather]):
    name = "current"
    summary = "Current conditions with a comfort level and weather alerts"
    description = (
        "Current temperature, feels-like, humidity, wind and precipitation for a city or coordinates, "
        "plus a comfort band and alerts for heat, freezing, wind, heavy rain and thunderstorms."
    )
    params_model = LocationParams
    result_model = CurrentWeather
    cache_ttl_seconds = 600  # Open-Meteo refreshes current conditions every 15 minutes

    async def fetch(self, params: LocationParams) -> Fetched:
        return await self._forecast(params, current=",".join(CURRENT_FIELDS))

    def process(self, raw: Fetched, params: LocationParams) -> CurrentWeather:
        now = raw.forecast.current
        if now is None:
            raise UpstreamBadResponseError("Open-Meteo returned no current conditions.", upstream="Open-Meteo")
        units = params.units
        offset = timezone(timedelta(seconds=raw.forecast.utc_offset_seconds))
        return CurrentWeather(
            location=self._location(raw),
            observed_at=datetime.fromisoformat(now.time).replace(tzinfo=offset),
            condition=rules.describe(now.weather_code),
            is_day=bool(now.is_day),
            temperature=rules.temperature(now.temperature_2m, units),
            feels_like=rules.temperature(now.apparent_temperature, units),
            humidity_percent=now.relative_humidity_2m,
            precipitation=rules.precipitation(now.precipitation, units),
            wind_speed=rules.speed(now.wind_speed_10m, units),
            wind_gusts=rules.speed(now.wind_gusts_10m, units),
            comfort=rules.comfort_level(now.apparent_temperature, now.relative_humidity_2m),
            alerts=rules.current_alerts(
                feels_like_c=now.apparent_temperature,
                temperature_c=now.temperature_2m,
                gusts_kmh=now.wind_gusts_10m,
                precipitation_mm=now.precipitation,
                weather_code=now.weather_code,
            ),
            units=rules.units_for(units),
        )


class DailySummaryModule(_WeatherModule[DailySummaryParams, DailySummary]):
    name = "daily-summary"
    summary = "Multi-day forecast with period statistics and the best day to be outside"
    description = (
        "Daily forecast for up to 16 days, with an outdoor score per day (temperature, rain chance, wind, "
        "storms), plus averages, total rain, rainy days, the hottest and coldest days, and the best outdoor day."
    )
    params_model = DailySummaryParams
    result_model = DailySummary
    cache_ttl_seconds = 1800  # Forecast models update hourly at best

    async def fetch(self, params: DailySummaryParams) -> Fetched:
        return await self._forecast(params, daily=",".join(DAILY_FIELDS), forecast_days=params.days)

    def process(self, raw: Fetched, params: DailySummaryParams) -> DailySummary:
        daily = raw.forecast.daily
        if daily is None:
            raise UpstreamBadResponseError("Open-Meteo returned no daily forecast.", upstream="Open-Meteo")

        metric_days = [
            DayForecast(
                date=day,
                condition=rules.describe(code),
                temperature_max=t_max,
                temperature_min=t_min,
                precipitation=rain,
                precipitation_probability_percent=rain_chance,
                wind_speed_max=wind,
                outdoor_score=rules.outdoor_score(
                    temperature_max_c=t_max,
                    precipitation_probability=rain_chance,
                    wind_speed_max_kmh=wind,
                    weather_code=code,
                ),
            )
            for day, code, t_max, t_min, rain, rain_chance, wind in zip(
                daily.time,
                daily.weather_code,
                daily.temperature_2m_max,
                daily.temperature_2m_min,
                daily.precipitation_sum,
                daily.precipitation_probability_max,
                daily.wind_speed_10m_max,
                strict=True,
            )
        ]
        stats = rules.forecast_stats(metric_days)  # computed on metric values, before conversion

        units = params.units
        if units == "imperial":
            stats = stats.model_copy(
                update={
                    "average_max": rules.maybe(rules.temperature, stats.average_max, units),
                    "average_min": rules.maybe(rules.temperature, stats.average_min, units),
                    "total_precipitation": rules.precipitation(stats.total_precipitation, units),
                }
            )
        days = [
            day.model_copy(
                update={
                    "temperature_max": rules.maybe(rules.temperature, day.temperature_max, units),
                    "temperature_min": rules.maybe(rules.temperature, day.temperature_min, units),
                    "precipitation": rules.maybe(rules.precipitation, day.precipitation, units),
                    "wind_speed_max": rules.maybe(rules.speed, day.wind_speed_max, units),
                }
            )
            for day in metric_days
        ]
        return DailySummary(location=self._location(raw), units=rules.units_for(units), stats=stats, days=days)
