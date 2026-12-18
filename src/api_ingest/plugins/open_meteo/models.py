"""Public input and output models of the Open-Meteo plugin."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal, Self

from pydantic import BaseModel, Field, field_validator, model_validator

from api_ingest.core.errors import NotFoundError

UnitSystem = Literal["metric", "imperial"]
Comfort = Literal["freezing", "cold", "cool", "comfortable", "warm", "hot", "extreme_heat"]


class LocationNotFoundError(NotFoundError):
    code = "location_not_found"
    title = "Location not found"


# --- Parameters ------------------------------------------------------------------------------------- #
class LocationParams(BaseModel):
    """Either a ``city`` name, or a ``latitude`` and ``longitude`` pair."""

    city: str | None = Field(default=None, min_length=2, max_length=80, examples=["Colombo"])
    latitude: float | None = Field(default=None, ge=-90, le=90, examples=[6.9271])
    longitude: float | None = Field(default=None, ge=-180, le=180, examples=[79.8612])
    units: UnitSystem = "metric"

    @field_validator("city")
    @classmethod
    def _normalise_city(cls, value: str | None) -> str | None:
        return " ".join(value.split()) if value else value

    @field_validator("latitude", "longitude")
    @classmethod
    def _round_coordinates(cls, value: float | None) -> float | None:
        # About 110 m of precision: weather doesn't change at that scale, and nearby callers share cache entries.
        return round(value, 3) if value is not None else None

    @model_validator(mode="after")
    def _exactly_one_location(self) -> Self:
        has_coords = self.latitude is not None and self.longitude is not None
        partial_coords = (self.latitude is None) != (self.longitude is None)
        if partial_coords:
            raise ValueError("latitude and longitude must be given together")
        if bool(self.city) == has_coords:
            raise ValueError("give either city, or latitude and longitude (not both)")
        return self


class DailySummaryParams(LocationParams):
    days: int = Field(default=7, ge=1, le=16, description="Number of forecast days, including today.")


# --- Results ---------------------------------------------------------------------------------------- #
class Location(BaseModel):
    name: str | None = Field(description="Resolved place name, when the request used a city.")
    country: str | None = None
    region: str | None = None
    latitude: float
    longitude: float
    timezone: str


class Units(BaseModel):
    temperature: Literal["°C", "°F"]
    wind_speed: Literal["km/h", "mph"]
    precipitation: Literal["mm", "in"]


class Alert(BaseModel):
    type: Literal["heat", "freeze", "wind", "rain", "storm"]
    severity: Literal["advisory", "warning", "severe"]
    message: str


class CurrentWeather(BaseModel):
    location: Location
    observed_at: datetime
    condition: str
    is_day: bool
    temperature: float
    feels_like: float
    humidity_percent: float
    precipitation: float
    wind_speed: float
    wind_gusts: float
    comfort: Comfort
    alerts: list[Alert]
    units: Units


class DayForecast(BaseModel):
    date: date
    condition: str
    temperature_max: float | None
    temperature_min: float | None
    precipitation: float | None
    precipitation_probability_percent: int | None
    wind_speed_max: float | None
    outdoor_score: int | None = Field(description="0 (stay in) to 100 (perfect day out); null if data is missing.")


class ForecastStats(BaseModel):
    days: int
    average_max: float | None
    average_min: float | None
    total_precipitation: float
    rainy_days: int = Field(description="Days with at least 1 mm of precipitation.")
    hottest_day: date | None
    coldest_day: date | None
    best_outdoor_day: date | None


class DailySummary(BaseModel):
    location: Location
    units: Units
    stats: ForecastStats
    days: list[DayForecast]
