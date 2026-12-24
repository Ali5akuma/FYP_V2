from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.database import SessionLocal
from app.main import app
from app.models import Acquisition, LandCheck
from app.routers import analysis
from app.services import land_check
from app.services.land_check import BUILT, CROP, FLOODED, GRASS, TREES

ESA, IO = land_check.MAPS


def use_maps(monkeypatch, esa, io):
    """Replace the two map readers. A value may be a dict of shares or an exception."""
    calls = []

    def fake(collection, boundary):
        calls.append(collection)
        value = {ESA: (2021, esa), IO: (2023, io)}[collection]
        if isinstance(value[1], Exception):
            raise value[1]
        return value

    monkeypatch.setattr(land_check, "_read_shares", fake)
    return calls


@pytest.mark.parametrize("esa,io,verdict", [
    ({CROP: .83, GRASS: .17}, {CROP: .99, BUILT: .01}, "farmland"),
    ({CROP: .48, BUILT: .28, TREES: .24}, {CROP: .59, BUILT: .41}, "mixed"),
    ({CROP: .90, GRASS: .10}, {CROP: .10, GRASS: .90}, "mixed"),  # the maps disagree
    ({GRASS: .60, TREES: .32, CROP: .08}, {GRASS: 1.0}, "not_farmland"),
    ({BUILT: 1.0}, {BUILT: 1.0}, "not_farmland"),
    (TimeoutError(), {CROP: 1.0}, "farmland"),  # one map is enough
])
def test_verdicts(monkeypatch, esa, io, verdict):
    use_maps(monkeypatch, esa, io)
    assert land_check.assess({})["verdict"] == verdict


def test_flooded_land_counts_as_crop_only_for_rice(monkeypatch):
    use_maps(monkeypatch, {FLOODED: 1.0}, {FLOODED: 1.0})
    assert land_check.assess({}, "rice")["verdict"] == "farmland"
    assert land_check.assess({}, "wheat")["verdict"] == "not_farmland"


def test_unavailable_when_both_maps_fail(monkeypatch):
    use_maps(monkeypatch, TimeoutError(), {})
    with pytest.raises(land_check.LandCheckUnavailable):
        land_check.assess({})


@pytest.fixture
def farm(monkeypatch, request):
    """A signed-in client and its new farm; satellite search is stubbed to find nothing."""
    monkeypatch.setattr(settings, "LAND_CHECK_ENABLED", True)
    monkeypatch.setattr(analysis.satellite, "search_scenes", lambda *_: [])
    name = request.node.name[:40]
    client = TestClient(app)
    client.follow_redirects = False
    client.post("/api/auth/register", data=dict(username=name, email=f"{name}@example.org", password="example123"))
    r = client.post("/farms/add", data=dict(name="Land", crop_type="wheat", planting_date="2025-01-01",
                                            boundary_geojson=Path("demo_boundary.geojson").read_text()))
    return client, int(r.headers["location"].rsplit("/", 1)[1])


def searches(farm_id):
    with SessionLocal() as db:
        return db.query(Acquisition).filter(Acquisition.farm_id == farm_id).count()


def test_grass_is_stopped_until_confirmed(farm, monkeypatch):
    client, fid = farm
    calls = use_maps(monkeypatch, {GRASS: .95, CROP: .05}, {GRASS: 1.0})
    r = client.post(f"/analysis/{fid}/run")
    assert (r.status_code, r.headers["location"]) == (303, f"/farms/{fid}?land=stopped")
    assert searches(fid) == 0  # nothing was analysed
    page = client.get(r.headers["location"]).text
    assert "The analysis was not run." in page and "mostly grass or scrub" in page
    assert "The analysis was not run." not in client.get(f"/farms/{fid}").text

    assert client.post(f"/analysis/{fid}/run", data={"confirm_field": "true"}).status_code == 404  # no scenes found
    assert searches(fid) == 1
    client.post(f"/analysis/{fid}/run")  # the answer is remembered
    assert searches(fid) == 2
    assert "You confirmed this is a field" in client.get(f"/farms/{fid}").text
    assert len(calls) == 2  # both maps read once


@pytest.mark.parametrize("esa,io", [({CROP: 1.0}, {CROP: 1.0}), ({CROP: .5, BUILT: .5}, {CROP: .5, BUILT: .5}),
                                    (TimeoutError(), TimeoutError())])
def test_other_land_is_not_stopped(farm, monkeypatch, esa, io):
    client, fid = farm
    use_maps(monkeypatch, esa, io)
    assert client.post(f"/analysis/{fid}/run").status_code == 404
    assert searches(fid) == 1


def test_failed_check_is_retried(farm, monkeypatch):
    client, fid = farm
    use_maps(monkeypatch, TimeoutError(), TimeoutError())
    assert "could not check the land type" in client.get(f"/farms/{fid}/land-check").text
    with SessionLocal() as db:
        assert db.get(LandCheck, fid) is None
    use_maps(monkeypatch, {CROP: 1.0}, {CROP: 1.0})
    assert "This looks like farmland" in client.get(f"/farms/{fid}/land-check").text


def test_land_check_is_private(farm):
    client, fid = farm
    assert f'data-url="/farms/{fid}/land-check"' in client.get(f"/farms/{fid}").text
    assert TestClient(app).get(f"/farms/{fid}/land-check").status_code == 401
    other = TestClient(app)
    other.follow_redirects = False
    other.post("/api/auth/register", data=dict(username="landother", email="lo@example.org", password="example123"))
    assert other.get(f"/farms/{fid}/land-check").status_code == 404
