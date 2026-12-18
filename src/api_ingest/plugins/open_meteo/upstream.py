"""Models of the Open-Meteo payloads we consume (https://open-meteo.com/en/docs).

Only the fields we use are declared. Validating at the boundary means a change on their side shows up
as a clear ``upstream_bad_response`` instead of a ``KeyError`` deep in the business rules.
"""

from __future__ import annotations

from datetime import date
from typing import Self

from pydantic import BaseModel, model_validator

CURRENT_FIELDS = (
    "temperature_2m",
    "relative_humidity_2m",
    "apparent_temperature",
    "is_day",
    "precipitation",
    "weather_code",
    "wind_speed_10m",
    "wind_gusts_10m",
)
DAILY_FIELDS = (
    "weather_code",
    "temperature_2m_max",
    "temperature_2m_min",
    "precipitation_sum",
    "precipitation_probability_max",
    "wind_speed_10m_max",
)


class CurrentBlock(BaseModel):
    time: str  # local time, e.g. "2026-12-18T10:00"; the offset is in ForecastResponse
    temperature_2m: float
    relative_humidity_2m: float
    apparent_temperature: float
    is_day: int
    precipitation: float
    weather_code: int
    wind_speed_10m: float
    wind_gusts_10m: float


class DailyBlock(BaseModel):
    """Column-oriented: one list per variable. Values can be null where the model has no data."""

    time: list[date]
    weather_code: list[int | None]
    temperature_2m_max: list[float | None]
    temperature_2m_min: list[float | None]
    precipitation_sum: list[float | None]
    precipitation_probability_max: list[int | None]
    wind_speed_10m_max: list[float | None]

    @model_validator(mode="after")
    def _columns_align(self) -> Self:
        lengths = {len(getattr(self, name)) for name in ("time", *DAILY_FIELDS)}
        if len(lengths) != 1:
            raise ValueError("daily columns have different lengths")
        return self


class ForecastResponse(BaseModel):
    latitude: float
    longitude: float
    timezone: str
    utc_offset_seconds: int
    current: CurrentBlock | None = None
    daily: DailyBlock | None = None


class GeocodingResult(BaseModel):
    name: str
    latitude: float
    longitude: float
    country: str | None = None
    admin1: str | None = None
    timezone: str | None = None


class GeocodingResponse(BaseModel):
    results: list[GeocodingResult] = []  # Open-Meteo omits the key entirely when nothing matches
