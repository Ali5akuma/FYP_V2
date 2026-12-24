import pytest
import requests
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.services import place


def hit(name, kind="village", county="Sargodha District", state="Punjab", country="PK"):
    return {"properties": {"name": name, "osm_value": kind, "county": county, "state": state, "countrycode": country},
            "geometry": {"coordinates": [72.839, 32.335]}}


@pytest.fixture
def photon(monkeypatch):
    """Replaces the network: state['reply'] is the list of matches, or an exception."""
    state = {"reply": [hit("Nabi Shah Bala")], "calls": []}

    class Reply:
        def raise_for_status(self):
            pass

        def json(self):
            return {"features": state["reply"]}

    def fake_get(url, params, timeout, headers):
        state["calls"].append(params)
        if isinstance(state["reply"], Exception):
            raise state["reply"]
        return Reply()

    monkeypatch.setattr(place.requests, "get", fake_get)
    place._search.cache_clear()
    yield state
    place._search.cache_clear()


def test_village_is_found_and_remembered(photon):
    expected = {"name": "Nabi Shah Bala", "detail": "Village · Sargodha District, Punjab", "zoom": 15, "lat": 32.335, "lon": 72.839}
    assert place.search_places("Nabi Shah Bala") == [expected]
    assert place.search_places("  nabi  shah bala ") == [expected]
    assert len(photon["calls"]) == 1


def test_other_countries_repeats_and_non_places_are_left_out(photon):
    photon["reply"] = [hit("Miani", country="IN"), hit("Miani"), hit("Miani"), hit("Miani", county="Chakwal District"),
                       hit("Miani", kind="island"), hit("Miani District", kind="district", county=None)]
    assert [p["detail"] for p in place.search_places("miani")] == [
        "Village · Sargodha District, Punjab", "Village · Chakwal District, Punjab", "District · Punjab"]


def test_chosen_district_ranks_nearby_places_first(photon):
    place.search_places("miani", 32.0836, 72.6711)
    assert (photon["calls"][0]["lat"], photon["calls"][0]["lon"]) == (32.1, 72.7)


def test_route(photon, monkeypatch, caplog):
    client = TestClient(app)
    url = "/farms/places"
    assert client.get(url, params={"q": "nabi"}).status_code == 401
    client.post("/api/auth/register", data=dict(username="searcher", email="se@example.org", password="example123"))
    assert client.get(url, params={"q": "nabi"}).json()[0]["name"] == "Nabi Shah Bala"
    assert client.get(url, params={"q": "n"}).status_code == 422
    photon["reply"] = requests.ConnectionError("private q=secretplace")
    r = client.get(url, params={"q": "secretplace"})
    assert r.status_code == 502 and "private" not in r.text and "secretplace" not in caplog.text
    photon["reply"] = [hit("Secretplace")]
    assert client.get(url, params={"q": "secretplace"}).json()  # a failure is not remembered
    monkeypatch.setattr(settings, "PLACE_SEARCH_URL", "")
    assert client.get(url, params={"q": "nabi"}).status_code == 502
