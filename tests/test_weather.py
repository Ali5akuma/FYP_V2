import logging
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
import requests
from fastapi.testclient import TestClient
from shapely.geometry import Point, shape

from app.main import app
from app.services import weather

SQUARE = {"type": "Polygon", "coordinates": [[[72.0, 30.0], [72.01, 30.0], [72.01, 30.01], [72.0, 30.01], [72.0, 30.0]]]}


def make_reply(today=None, **changes):
    """An Open-Meteo style reply; changes maps a daily field to {day offset: value}."""
    today = today or datetime.now(timezone.utc).date()
    offsets = range(-7, 8)
    defaults = dict(weather_code=0, temperature_2m_max=25.0, temperature_2m_min=12.0, precipitation_sum=0.0,
                    precipitation_probability_max=0, relative_humidity_2m_mean=60, wind_speed_10m_max=10.0)
    daily = {name: [changes.get(name, {}).get(o, value) for o in offsets] for name, value in defaults.items()}
    daily["time"] = [(today + timedelta(days=o)).isoformat() for o in offsets]
    return {
        "utc_offset_seconds": 0,
        "current": {"time": f"{today}T14:00", "temperature_2m": 24.0, "relative_humidity_2m": 55,
                    "apparent_temperature": 23.0, "is_day": 1, "precipitation": 0.0, "weather_code": 0,
                    "wind_speed_10m": 8.0},
        "daily": daily,
    }


class FakeResponse:
    def __init__(self, payload, status=200):
        self.payload, self.status_code = payload, status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError("failed for latitude=30.005")

    def json(self):
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


@pytest.fixture(autouse=True)
def empty_cache():
    weather._cache.clear()
    yield
    weather._cache.clear()


@pytest.fixture
def provider(monkeypatch):
    """Replaces the network. Set provider['reply'] to a payload, FakeResponse or exception."""
    state = {"reply": make_reply(), "calls": []}

    def fake_get(url, params, timeout):
        state["calls"].append(params)
        assert timeout
        reply = state["reply"]
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, FakeResponse) else FakeResponse(reply)

    monkeypatch.setattr(weather.requests, "get", fake_get)
    return state


def notes_for(**changes):
    # 2026-06-10 is a Wednesday
    return weather._build(make_reply(today=date(2026, 6, 10), **changes))["notes"]


def text_for(**changes):
    return " ".join(n["text"] for n in notes_for(**changes))


def test_point_is_inside_a_curved_field():
    u_shape = {"type": "Polygon", "coordinates": [[[72, 30], [72.03, 30], [72.03, 30.03], [72.02, 30.03],
                                                    [72.02, 30.01], [72.01, 30.01], [72.01, 30.03], [72, 30.03], [72, 30]]]}
    lat, lon = weather.field_point(u_shape)
    assert shape(u_shape).buffer(0.001).contains(Point(lon, lat))


def test_days_are_split_into_past_today_and_forecast(provider):
    provider["reply"] = make_reply(precipitation_probability_max={-1: 80, 1: 40})
    result = weather.get_field_weather(SQUARE)
    assert [d["period"] for d in result["days"]] == ["past"] * 7 + ["today"] + ["forecast"] * 7
    assert result["days"][6]["rain_chance"] is None  # no "chance" for days already gone
    assert result["days"][8]["rain_chance"] == 40
    sent = provider["calls"][0]
    assert (sent["latitude"], sent["longitude"]) == (30.005, 72.005)
    assert (sent["past_days"], sent["forecast_days"], sent["timezone"]) == (7, 8, "auto")


def test_night_icon_and_unknown_code():
    reply = make_reply(weather_code={1: 1234})
    reply["current"]["is_day"] = 0
    result = weather._build(reply)
    assert result["current"]["icon"] == "clear-night"
    assert result["days"][8]["label"] == "Conditions not reported"


def test_rain_notes():
    likely = {n: 80 for n in range(8)}
    assert "Rain expected in 2 days (Fri) (about 8 mm), consider delaying irrigation." in text_for(
        precipitation_sum={2: 8.0}, precipitation_probability_max=likely)
    heavy = notes_for(precipitation_sum={1: 6.0, 2: 40.0}, precipitation_probability_max=likely)
    assert heavy[0]["level"] == "warning" and "Heavy rain expected in 2 days" in heavy[0]["text"]
    # Unlikely or far-off rain is never stated as certain
    assert "Rain is possible in 2 days" in text_for(precipitation_sum={2: 8.0}, precipitation_probability_max={2: 20})
    assert "Rain is possible in 6 days" in text_for(precipitation_sum={6: 30.0}, precipitation_probability_max=likely)


def test_other_notes():
    assert "Little rain in the past 7 days" in text_for()
    assert "in the last 3 days" in text_for(precipitation_sum={-2: 30.0})
    assert "Light rain forecast over the next 7 days" in text_for(precipitation_sum={n: 2.0 for n in range(1, 8)})
    assert "Frost is possible tomorrow" in text_for(temperature_2m_min={1: 1.0})
    assert "Frost" not in text_for(temperature_2m_min={0: 1.0})
    assert "Very hot today" in text_for(temperature_2m_max={0: 43.0})
    assert "Strong wind tomorrow" in text_for(wind_speed_10m_max={1: 35.0})
    assert "Strong wind" not in text_for(wind_speed_10m_max={5: 35.0})
    assert "No significant rain" in text_for(precipitation_sum={-6: 9.0})
    levels = [n["level"] for n in notes_for(temperature_2m_min={1: 1.0})]
    assert levels == ["warning", "info"]


def test_missing_values_do_not_become_advice():
    text = text_for(precipitation_sum={n: None for n in range(-7, 8)})
    assert "values are missing" in text and "Little rain" not in text


def test_cache_reuse_expiry_and_midnight(provider, monkeypatch):
    weather.get_field_weather(SQUARE)
    weather.get_field_weather(SQUARE)
    assert len(provider["calls"]) == 1
    entry = next(iter(weather._cache.values()))
    entry["weather"]["today"] = "2000-01-01"  # the field has moved on to a new day
    weather.get_field_weather(SQUARE)
    assert len(provider["calls"]) == 2
    monkeypatch.setattr(weather.settings, "WEATHER_CACHE_MINUTES", -1)
    weather.get_field_weather(SQUARE)
    assert len(provider["calls"]) == 3


short_reply = make_reply()
short_reply["daily"]["time"] = short_reply["daily"]["time"][:-1]


@pytest.mark.parametrize("reply", [
    requests.ConnectionError("latitude=30.005"), requests.Timeout("latitude=30.005"),
    FakeResponse({"error": True, "reason": "limit"}, status=429), FakeResponse(ValueError("not json")),
    {"error": True}, [], short_reply,
])
def test_provider_failures(provider, caplog, reply):
    provider["reply"] = reply
    with caplog.at_level(logging.DEBUG), pytest.raises(weather.WeatherUnavailable):
        weather.get_field_weather(SQUARE)
    assert "30.005" not in caplog.text  # field location stays out of the logs
    assert not weather._cache


def test_weather_route(provider):
    owner, other = (TestClient(app) for _ in range(2))
    for client, name in ((owner, "wxowner"), (other, "wxother")):
        client.follow_redirects = False
        client.post("/api/auth/register", data=dict(username=name, email=f"{name}@example.org", password="example123"))
    r = owner.post("/farms/add", data=dict(name="Weather", crop_type="Wheat", planting_date="2025-01-01",
                                           boundary_geojson=Path("demo_boundary.geojson").read_text()))
    page = r.headers["location"]
    url = page + "/weather"

    assert TestClient(app).get(url).status_code == 401
    assert other.get(url).status_code == 404
    assert not provider["calls"]

    html = owner.get(page).text
    assert f'data-url="{url}"' in html and "https://open-meteo.com/" in html
    assert not provider["calls"]  # the page never waits for the weather

    provider["reply"] = requests.ConnectionError("private detail")
    r = owner.get(url)
    assert r.status_code == 502 and "private" not in r.text
    assert owner.get(page).status_code == 200

    provider["reply"] = make_reply()
    r = owner.get(url)
    assert r.status_code == 200 and len(r.json()["days"]) == 15


def hourly(values, today):
    times = [f"{today}T14:00"] + [f"{today}T{h}:00" for h in range(15, 24)]
    times += [f"{today + timedelta(days=1)}T{h:02d}:00" for h in range(24)]
    n = len(values)
    return {"time": times[:n], "relative_humidity_2m": values, "dew_point_2m": [10.0] * n, "temperature_2m": [20.0] * n}


@pytest.mark.parametrize("values,level,words", [
    ([60] * 25, "info", "No very damp"),
    ([95] * 9 + [60] * 16, "warning", "about 9 of the next 24 hours"),
    ([60, 20] + [50] * 23, "info", "dry around 15:00 (20%)"),
])
def test_humidity(values, level, words):
    today = date(2026, 6, 10)
    built = weather._build({**make_reply(today=today), "hourly": hourly(values, today)})["humidity"]
    assert built["now"] == 55 and built["word"] == "Comfortable" and len(built["hours"]) == 25
    assert built["note"]["level"] == level and words in built["note"]["text"]


def test_humidity_with_missing_values():
    built = weather._build(make_reply())["humidity"]
    assert built["hours"] == [] and built["note"] is None
    today = date(2026, 6, 10)
    assert weather._build({**make_reply(today=today), "hourly": hourly([60, None, 60], today)})["humidity"]["note"] is None


def test_weather_includes_the_sky(provider):
    data = weather.get_field_weather(SQUARE)["sky"]
    assert {e["kind"] for e in data["events"]} == {"sunrise", "sunset", "moonrise", "moonset"}
    assert data["moon_phase"]["name"]
