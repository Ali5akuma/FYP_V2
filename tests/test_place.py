import json
from pathlib import Path

import pytest
import requests
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import PlaceLookup
from app.services import place

SQUARE = {"type": "Polygon", "coordinates": [[[72.0, 30.0], [72.01, 30.0], [72.01, 30.01], [72.0, 30.01], [72.0, 30.0]]]}
KHANEWAL = {"address": {"village": "Chak 14/9 R", "city": "Khanewal Tehsil", "district": "Khanewal District",
                        "state": "Punjab", "country": "Pakistan"}}


class Reply:
    def __init__(self, payload, status=200):
        self.payload, self.status = payload, status

    def raise_for_status(self):
        if self.status >= 400:
            raise requests.HTTPError("lat=30.005")

    def json(self):
        return self.payload


@pytest.fixture
def db():
    with SessionLocal() as session:
        session.query(PlaceLookup).delete()
        session.commit()
        yield session
        session.rollback()
        session.query(PlaceLookup).delete()
        session.commit()


@pytest.fixture
def geocoder(monkeypatch):
    """Replaces the network: state['replies'] maps zoom to a payload, Reply or exception."""
    state = {"replies": {18: KHANEWAL}, "calls": []}

    def fake_get(url, params, timeout, headers):
        state["calls"].append(params)
        assert headers["User-Agent"] and timeout
        reply = state["replies"][params["zoom"]]
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, Reply) else Reply(reply)

    monkeypatch.setattr(place.requests, "get", fake_get)
    monkeypatch.setattr(place, "MIN_INTERVAL_SECONDS", 0)
    return state


def test_province_district_village_and_saved_result(db, geocoder):
    first = place.get_field_place(db, SQUARE)
    assert first == {"province": "Punjab", "country": "Pakistan", "city": "Khanewal District",
                     "nearest": ["Chak 14/9 R"], "nearest_km": None, "tehsil": "Khanewal Tehsil"}
    assert place.get_field_place(db, SQUARE) == first
    assert len(geocoder["calls"]) == 1


def test_city_is_named_with_a_different_district(db, geocoder):
    geocoder["replies"][18] = {"address": {"city": "Gojra", "district": "Toba Tek Singh District", "suburb": "North"}}
    assert place.get_field_place(db, SQUARE)["city"] == "Gojra, Toba Tek Singh District"


def test_nearest_settlement_fallback_gives_distance(db, geocoder):
    bare = {"address": {"city": "Mardan", "municipality": "Mardan Tehsil", "county": "Mardan District",
                        "state": "Khyber Pakhtunkhwa"}}
    geocoder["replies"] = {18: bare, 14: {"lat": "30.05", "lon": "72.005", "address": {"town": "Baghdada"}}}
    result = place.get_field_place(db, SQUARE)
    assert (result["city"], result["nearest"]) == ("Mardan", ["Baghdada"])
    assert result["nearest_km"] == pytest.approx(5.0, abs=0.1)


def test_no_village_mapped_keeps_the_taluka(db, geocoder):
    rural = {"address": {"municipality": "Tando Ghulam Hyder Taluka", "county": "Tando Muhammad Khan District",
                         "state": "Sindh"}}
    geocoder["replies"] = {18: rural, 14: rural}
    result = place.get_field_place(db, SQUARE)
    assert result["nearest"] == [] and result["tehsil"] == "Tando Ghulam Hyder Taluka"


def test_nowhere_is_saved_as_unknown(db, geocoder):
    geocoder["replies"][18] = {"error": "Unable to geocode"}
    assert place.get_field_place(db, SQUARE)["province"] is None
    place.get_field_place(db, SQUARE)
    assert len(geocoder["calls"]) == 1


@pytest.mark.parametrize("reply", [requests.Timeout("lat=30.005"), Reply({}, status=429), {}, [],
                                   {"error": {"code": 500}}])
def test_failures_are_not_saved(db, geocoder, caplog, reply):
    geocoder["replies"][18] = reply
    with pytest.raises(place.PlaceUnavailable):
        place.get_field_place(db, SQUARE)
    assert db.query(PlaceLookup).count() == 0
    assert "30.005" not in caplog.text
    geocoder["replies"][18] = KHANEWAL
    assert place.get_field_place(db, SQUARE)["province"] == "Punjab"


def test_requests_are_spaced_out(db, geocoder, monkeypatch):
    waits = []
    monkeypatch.setattr(place, "MIN_INTERVAL_SECONDS", 100)
    monkeypatch.setattr(place.time, "sleep", waits.append)
    place._last_request = place.time.monotonic()
    place.get_field_place(db, SQUARE)
    assert 99 < waits[0] <= 100


def test_can_be_switched_off(db, geocoder, monkeypatch):
    monkeypatch.setattr(place.settings, "GEOCODER_URL", "")
    with pytest.raises(place.PlaceUnavailable):
        place.get_field_place(db, SQUARE)
    assert not geocoder["calls"]


def test_place_route(db, geocoder):
    owner, other = TestClient(app), TestClient(app)
    for client, name in ((owner, "plowner"), (other, "plother")):
        client.follow_redirects = False
        client.post("/api/auth/register", data=dict(username=name, email=f"{name}@example.org", password="example123"))
    r = owner.post("/farms/add", data=dict(name="Place", crop_type="Wheat", planting_date="2025-01-01",
                                           boundary_geojson=json.dumps(json.loads(Path("demo_boundary.geojson").read_text()))))
    page = r.headers["location"]
    assert TestClient(app).get(page + "/place").status_code == 401
    assert other.get(page + "/place").status_code == 404
    assert not geocoder["calls"]
    html = owner.get(page).text
    assert "° N, 72." in html and "openstreetmap.org/copyright" in html
    geocoder["replies"][18] = requests.ConnectionError("private")
    r = owner.get(page + "/place")
    assert r.status_code == 502 and "private" not in r.text
    geocoder["replies"][18] = KHANEWAL
    assert owner.get(page + "/place").json()["city"] == "Khanewal District"
