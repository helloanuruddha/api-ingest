"""Business rules for weather data. Pure functions on metric values, with no I/O.

Rules run on metric values, whatever the caller asked for, so thresholds are defined once. Unit
conversion happens last, only for presentation.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from statistics import fmean
from typing import Final

from api_ingest.plugins.open_meteo.models import Alert, Comfort, DayForecast, ForecastStats, Units, UnitSystem

# WMO weather interpretation codes, as documented by Open-Meteo.
WEATHER_CODES: Final[dict[int, str]] = {
    0: "Clear sky",
    1: "Mainly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Fog",
    48: "Depositing rime fog",
    51: "Light drizzle",
    53: "Moderate drizzle",
    55: "Dense drizzle",
    56: "Light freezing drizzle",
    57: "Dense freezing drizzle",
    61: "Slight rain",
    63: "Moderate rain",
    65: "Heavy rain",
    66: "Light freezing rain",
    67: "Heavy freezing rain",
    71: "Slight snowfall",
    73: "Moderate snowfall",
    75: "Heavy snowfall",
    77: "Snow grains",
    80: "Slight rain showers",
    81: "Moderate rain showers",
    82: "Violent rain showers",
    85: "Slight snow showers",
    86: "Heavy snow showers",
    95: "Thunderstorm",
    96: "Thunderstorm with slight hail",
    99: "Thunderstorm with heavy hail",
}
THUNDERSTORM_CODES: Final = frozenset({95, 96, 99})
RAINY_DAY_MM: Final = 1.0


def describe(code: int | None) -> str:
    if code is None:
        return "Unknown"
    return WEATHER_CODES.get(code, f"Unknown (code {code})")


def comfort_level(feels_like_c: float, humidity_percent: float) -> Comfort:
    """Simple comfort band based on the apparent temperature. High humidity pushes warm days up one band."""
    if feels_like_c <= 0:
        return "freezing"
    if feels_like_c < 10:
        return "cold"
    if feels_like_c < 18:
        return "cool"
    if feels_like_c < 26:
        return "warm" if humidity_percent >= 80 and feels_like_c >= 23 else "comfortable"
    if feels_like_c < 32:
        return "warm"
    if feels_like_c < 40:
        return "hot"
    return "extreme_heat"


def current_alerts(
    *, feels_like_c: float, temperature_c: float, gusts_kmh: float, precipitation_mm: float, weather_code: int
) -> list[Alert]:
    alerts: list[Alert] = []

    if feels_like_c >= 40:
        alerts.append(Alert(type="heat", severity="severe", message="Dangerous heat. Avoid outdoor exertion."))
    elif feels_like_c >= 35:
        alerts.append(Alert(type="heat", severity="warning", message="High heat stress. Stay hydrated."))

    if temperature_c <= -10:
        alerts.append(Alert(type="freeze", severity="warning", message="Severe cold. Frostbite risk."))
    elif temperature_c <= 0:
        alerts.append(Alert(type="freeze", severity="advisory", message="Freezing temperatures. Watch for ice."))

    if gusts_kmh >= 90:
        alerts.append(Alert(type="wind", severity="severe", message="Damaging wind gusts."))
    elif gusts_kmh >= 60:
        alerts.append(Alert(type="wind", severity="warning", message="Strong wind gusts."))

    if precipitation_mm >= 7.6:  # Common meteorological threshold for "heavy rain" (mm per hour)
        alerts.append(Alert(type="rain", severity="warning", message="Heavy rain."))

    if weather_code in THUNDERSTORM_CODES:
        alerts.append(Alert(type="storm", severity="warning", message="Thunderstorm in the area."))

    return alerts


def outdoor_score(
    *,
    temperature_max_c: float | None,
    precipitation_probability: int | None,
    wind_speed_max_kmh: float | None,
    weather_code: int | None,
) -> int | None:
    """0-100 score for a day out. Ideal: about 24 °C, dry and calm. ``None`` when key data is missing."""
    if temperature_max_c is None or precipitation_probability is None or wind_speed_max_kmh is None:
        return None
    score = 100.0
    score -= min(40.0, abs(temperature_max_c - 24) * 3)
    score -= precipitation_probability * 0.4
    score -= max(0.0, wind_speed_max_kmh - 20) * 1.5
    if weather_code in THUNDERSTORM_CODES:
        score -= 30
    return max(0, min(100, round(score)))


def forecast_stats(days: Sequence[DayForecast]) -> ForecastStats:
    """Aggregates over the period. ``days`` must still be in metric units."""
    maxima = [(d.temperature_max, d.date) for d in days if d.temperature_max is not None]
    minima = [(d.temperature_min, d.date) for d in days if d.temperature_min is not None]
    scored = [(d.outdoor_score, d.date) for d in days if d.outdoor_score is not None]
    precipitation = [d.precipitation for d in days if d.precipitation is not None]

    return ForecastStats(
        days=len(days),
        average_max=round(fmean(t for t, _ in maxima), 1) if maxima else None,
        average_min=round(fmean(t for t, _ in minima), 1) if minima else None,
        total_precipitation=round(sum(precipitation), 1),
        rainy_days=sum(1 for p in precipitation if p >= RAINY_DAY_MM),
        hottest_day=max(maxima)[1] if maxima else None,
        coldest_day=min(minima)[1] if minima else None,
        # Highest score wins; ties go to the earliest day.
        best_outdoor_day=max(scored, key=lambda s: (s[0], -s[1].toordinal()))[1] if scored else None,
    )


# --- Unit conversion (presentation only) ----------------------------------------------------------- #
METRIC_UNITS: Final = Units(temperature="°C", wind_speed="km/h", precipitation="mm")
IMPERIAL_UNITS: Final = Units(temperature="°F", wind_speed="mph", precipitation="in")


def units_for(system: UnitSystem) -> Units:
    return METRIC_UNITS if system == "metric" else IMPERIAL_UNITS


def temperature(celsius: float, system: UnitSystem) -> float:
    return round(celsius if system == "metric" else celsius * 9 / 5 + 32, 1)


def speed(kmh: float, system: UnitSystem) -> float:
    return round(kmh if system == "metric" else kmh / 1.609344, 1)


def precipitation(mm: float, system: UnitSystem) -> float:
    return round(mm, 1) if system == "metric" else round(mm / 25.4, 2)


def maybe(convert: Callable[[float, UnitSystem], float], value: float | None, system: UnitSystem) -> float | None:
    """Apply a converter to a value that may be missing (null in the upstream data)."""
    return None if value is None else convert(value, system)
