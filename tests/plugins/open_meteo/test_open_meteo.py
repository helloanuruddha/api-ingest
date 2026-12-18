from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
import respx
from pydantic import ValidationError

from api_ingest.plugins.open_meteo import OpenMeteoPlugin, OpenMeteoSettings
from api_ingest.plugins.open_meteo.models import DailySummaryParams, LocationParams
from tests.plugins.conftest import load_fixture, serve_plugin

HERE = Path(__file__).parent
FORECAST = "https://api.open-meteo.com/v1/forecast"
GEOCODE = "https://geocoding-api.open-meteo.com/v1/search"
CURRENT = "/v1/plugins/open_meteo/modules/current"
DAILY = "/v1/plugins/open_meteo/modules/daily-summary"


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    settings = OpenMeteoSettings(_env_file=None, rate_limit_per_second=None, max_retries=0)  # type: ignore[call-arg]
    async with serve_plugin(OpenMeteoPlugin, settings) as client:
        yield client


def _forecast_for(request: httpx.Request) -> httpx.Response:
    """Answer with the recorded payload matching the block the plugin asked for."""
    name = "forecast_current.json" if "current" in request.url.params else "forecast_daily.json"
    return httpx.Response(200, json=load_fixture(HERE, name))


@pytest.fixture
def api() -> AsyncIterator[respx.MockRouter]:
    with respx.mock(assert_all_called=False) as router:
        router.get(GEOCODE, params={"name": "Colombo"}).respond(json=load_fixture(HERE, "geocoding_colombo.json"))
        router.get(GEOCODE).respond(json=load_fixture(HERE, "geocoding_empty.json"))
        router.get(FORECAST).mock(side_effect=_forecast_for)
        yield router


# --- Parameters ------------------------------------------------------------------------------------- #
def test_params_accept_city_or_coordinates() -> None:
    assert LocationParams(city="  New   York ").city == "New York"
    assert LocationParams(latitude=6.927123, longitude=79.861244).latitude == 6.927


@pytest.mark.parametrize(
    "kwargs",
    [{}, {"latitude": 1.0}, {"city": "Colombo", "latitude": 1.0, "longitude": 2.0}, {"latitude": 91, "longitude": 0}],
)
def test_params_reject_ambiguous_or_invalid_locations(kwargs: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        LocationParams.model_validate(kwargs)


def test_daily_params_bound_days() -> None:
    with pytest.raises(ValidationError):
        DailySummaryParams(city="Colombo", days=17)


# --- current ---------------------------------------------------------------------------------------- #
async def test_current_by_coordinates(client: httpx.AsyncClient, api: respx.MockRouter) -> None:
    response = await client.get(CURRENT, params={"latitude": 6.9271, "longitude": 79.8612})
    assert response.status_code == 200, response.text
    data = response.json()["data"]

    assert data["location"] == {
        "name": None,
        "country": None,
        "region": None,
        "latitude": 6.924429,
        "longitude": 79.90725,
        "timezone": "Asia/Colombo",
    }
    assert data["observed_at"] == "2026-12-18T10:00:00+05:30"
    assert data["condition"] == "Overcast"
    assert data["temperature"] == 28.2
    assert data["feels_like"] == 33.4
    assert data["comfort"] == "hot"
    assert data["alerts"] == []
    assert data["units"] == {"temperature": "°C", "wind_speed": "km/h", "precipitation": "mm"}

    sent = api.calls.last.request.url.params
    assert sent["latitude"] == "6.927"  # rounded for cache-friendliness
    assert sent["timezone"] == "auto"
    assert "temperature_2m" in sent["current"]


async def test_current_by_city_in_imperial(client: httpx.AsyncClient, api: respx.MockRouter) -> None:
    response = await client.get(CURRENT, params={"city": "Colombo", "units": "imperial"})
    data = response.json()["data"]
    assert data["location"]["name"] == "Colombo"
    assert data["location"]["country"] == "Sri Lanka"
    assert data["location"]["region"] == "Western Province"
    assert data["temperature"] == 82.8
    assert data["wind_speed"] == 5.3
    assert data["units"]["temperature"] == "°F"
    assert api.calls.call_count == 2  # geocode + forecast


async def test_geocoding_is_cached_across_requests(client: httpx.AsyncClient, api: respx.MockRouter) -> None:
    await client.get(CURRENT, params={"city": "Colombo"})
    await client.get(DAILY, params={"city": "Colombo"})  # different module, same city
    geocode_calls = [c for c in api.calls if c.request.url.host == "geocoding-api.open-meteo.com"]
    assert len(geocode_calls) == 1


async def test_unknown_city(client: httpx.AsyncClient, api: respx.MockRouter) -> None:
    response = await client.get(CURRENT, params={"city": "Atlantis"})
    assert response.status_code == 404
    body = response.json()
    assert body["code"] == "location_not_found"
    assert body["extra"] == {"city": "Atlantis"}


async def test_ambiguous_location_is_a_validation_error(client: httpx.AsyncClient) -> None:
    response = await client.get(CURRENT, params={"city": "Colombo", "latitude": 1, "longitude": 2})
    assert response.status_code == 422
    assert "either city" in response.text


@respx.mock
async def test_missing_block_is_a_bad_upstream_response(client: httpx.AsyncClient) -> None:
    payload = load_fixture(HERE, "forecast_current.json")
    del payload["current"]
    respx.get(FORECAST).respond(json=payload)
    response = await client.get(CURRENT, params={"latitude": 1, "longitude": 2})
    assert response.status_code == 502
    assert response.json()["code"] == "upstream_bad_response"


# --- daily-summary ---------------------------------------------------------------------------------- #
async def test_daily_summary(client: httpx.AsyncClient, api: respx.MockRouter) -> None:
    response = await client.get(DAILY, params={"latitude": 6.93, "longitude": 79.85, "days": 3})
    assert response.status_code == 200, response.text
    data = response.json()["data"]

    assert [d["date"] for d in data["days"]] == ["2026-12-18", "2026-12-19", "2026-12-20"]
    assert [d["condition"] for d in data["days"]] == ["Slight rain showers", "Thunderstorm", "Light drizzle"]
    assert [d["outdoor_score"] for d in data["days"]] == [45, 32, 54]
    assert data["stats"] == {
        "days": 3,
        "average_max": 28.7,
        "average_min": 24.1,
        "total_precipitation": 19.2,
        "rainy_days": 3,
        "hottest_day": "2026-12-18",
        "coldest_day": "2026-12-18",
        "best_outdoor_day": "2026-12-20",
    }
    assert api.calls.last.request.url.params["forecast_days"] == "3"


async def test_daily_summary_imperial_converts_after_rules(client: httpx.AsyncClient, api: respx.MockRouter) -> None:
    data = (await client.get(DAILY, params={"latitude": 6.93, "longitude": 79.85, "units": "imperial"})).json()["data"]
    assert data["stats"]["average_max"] == 83.7
    assert data["stats"]["total_precipitation"] == 0.76
    assert data["days"][0]["temperature_max"] == 86.5
    assert data["days"][0]["outdoor_score"] == 45  # scores are unit-independent
    assert data["stats"]["rainy_days"] == 3  # threshold applied in mm, before conversion


@respx.mock
async def test_misaligned_daily_columns_are_rejected(client: httpx.AsyncClient) -> None:
    payload = load_fixture(HERE, "forecast_daily.json")
    payload["daily"]["temperature_2m_max"].pop()
    respx.get(FORECAST).respond(json=payload)
    response = await client.get(DAILY, params={"latitude": 1, "longitude": 2})
    assert response.status_code == 502


@respx.mock
async def test_missing_daily_block(client: httpx.AsyncClient) -> None:
    payload = load_fixture(HERE, "forecast_daily.json")
    del payload["daily"]
    respx.get(FORECAST).respond(json=payload)
    assert (await client.get(DAILY, params={"latitude": 1, "longitude": 2})).status_code == 502


def test_plugin_is_discovered() -> None:
    from api_ingest.framework.registry import discover_plugins, registry

    discover_plugins(include_entry_points=False)
    assert registry.get("open_meteo") is OpenMeteoPlugin
