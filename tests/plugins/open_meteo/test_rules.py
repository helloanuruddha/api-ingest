from __future__ import annotations

from datetime import date

import pytest

from api_ingest.plugins.open_meteo import rules
from api_ingest.plugins.open_meteo.models import DayForecast


@pytest.mark.parametrize(
    ("feels_like", "humidity", "expected"),
    [
        (-3, 50, "freezing"),
        (5, 50, "cold"),
        (15, 50, "cool"),
        (22, 50, "comfortable"),
        (24, 85, "warm"),  # humid air makes a mild day feel warm
        (22, 85, "comfortable"),
        (29, 50, "warm"),
        (35, 50, "hot"),
        (41, 50, "extreme_heat"),
    ],
)
def test_comfort_level(feels_like: float, humidity: float, expected: str) -> None:
    assert rules.comfort_level(feels_like, humidity) == expected


def _alerts(**overrides: float) -> list[tuple[str, str]]:
    values = {"feels_like_c": 22, "temperature_c": 20, "gusts_kmh": 10, "precipitation_mm": 0, "weather_code": 0}
    values |= overrides
    return [(a.type, a.severity) for a in rules.current_alerts(**values)]  # type: ignore[arg-type]


def test_calm_day_has_no_alerts() -> None:
    assert _alerts() == []


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"feels_like_c": 36}, ("heat", "warning")),
        ({"feels_like_c": 42}, ("heat", "severe")),
        ({"temperature_c": -2, "feels_like_c": -5}, ("freeze", "advisory")),
        ({"temperature_c": -15, "feels_like_c": -20}, ("freeze", "warning")),
        ({"gusts_kmh": 65}, ("wind", "warning")),
        ({"gusts_kmh": 95}, ("wind", "severe")),
        ({"precipitation_mm": 8}, ("rain", "warning")),
        ({"weather_code": 95}, ("storm", "warning")),
    ],
)
def test_alert_thresholds(overrides: dict[str, float], expected: tuple[str, str]) -> None:
    assert _alerts(**overrides) == [expected]


def test_alerts_combine() -> None:
    assert _alerts(gusts_kmh=70, precipitation_mm=10, weather_code=99) == [
        ("wind", "warning"),
        ("rain", "warning"),
        ("storm", "warning"),
    ]


def test_describe_weather_codes() -> None:
    assert rules.describe(0) == "Clear sky"
    assert rules.describe(95) == "Thunderstorm"
    assert rules.describe(42) == "Unknown (code 42)"
    assert rules.describe(None) == "Unknown"


def _score(t_max: float | None = 24, rain_chance: int | None = 0, wind: float | None = 10, code: int = 0) -> int | None:
    return rules.outdoor_score(
        temperature_max_c=t_max, precipitation_probability=rain_chance, wind_speed_max_kmh=wind, weather_code=code
    )


def test_outdoor_score_is_perfect_on_an_ideal_day() -> None:
    assert _score() == 100


def test_outdoor_score_penalises_heat_rain_wind_and_storms() -> None:
    assert (_score(t_max=34), _score(rain_chance=80), _score(wind=40), _score(code=95)) == (70, 68, 70, 70)


def test_outdoor_score_is_clamped_and_handles_missing_data() -> None:
    assert _score(t_max=45, rain_chance=100, wind=80, code=99) == 0
    assert _score(t_max=None) is None


def _day(day: int, t_max: float | None, t_min: float | None, rain: float | None, score: int | None) -> DayForecast:
    return DayForecast(
        date=date(2026, 1, day),
        condition="x",
        temperature_max=t_max,
        temperature_min=t_min,
        precipitation=rain,
        precipitation_probability_percent=None,
        wind_speed_max=None,
        outdoor_score=score,
    )


def test_forecast_stats() -> None:
    stats = rules.forecast_stats(
        [_day(1, 30, 20, 5.0, 40), _day(2, 25, 15, 0.2, 80), _day(3, None, None, None, 80), _day(4, 28, 18, 1.0, 10)]
    )
    assert stats.days == 4
    assert stats.average_max == pytest.approx(27.7)
    assert stats.average_min == pytest.approx(17.7)
    assert stats.total_precipitation == 6.2
    assert stats.rainy_days == 2
    assert stats.hottest_day == date(2026, 1, 1)
    assert stats.coldest_day == date(2026, 1, 2)
    assert stats.best_outdoor_day == date(2026, 1, 2)  # tie with day 3: earliest wins


def test_forecast_stats_with_no_data() -> None:
    stats = rules.forecast_stats([_day(1, None, None, None, None)])
    assert (stats.average_max, stats.hottest_day, stats.best_outdoor_day, stats.total_precipitation) == (
        None,
        None,
        None,
        0,
    )


def test_unit_conversion() -> None:
    assert rules.temperature(100, "imperial") == 212.0
    assert rules.temperature(21.24, "metric") == 21.2
    assert rules.speed(16.09344, "imperial") == 10.0
    assert rules.precipitation(25.4, "imperial") == 1.0
    assert rules.maybe(rules.speed, None, "imperial") is None
    assert rules.units_for("imperial").temperature == "°F"
