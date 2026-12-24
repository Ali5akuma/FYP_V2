from pathlib import Path
import numpy as np
import pytest
import rasterio
from fastapi.testclient import TestClient
from app.main import app
from app.config import settings
from app.routers.farms import validate_boundary
from app.services import stress
from app.auth import hash_password, verify_password


@pytest.mark.parametrize("score,label", [(None,"UNDETERMINED"),(-1.49,"NO_STRESS"),
                                         (-1.5,"LOW"),(-2,"MODERATE"),(-3,"HIGH")])
def test_stress(score,label):
    assert stress.classify_severity(score,None,score is not None)[1] == label


def test_password():
    encoded = hash_password("sample")
    assert verify_password("sample",encoded)
    assert not verify_password("other",encoded)


@pytest.mark.parametrize("value", ["invalid","null","[]", '{"type":"Polygon"}','{"type":"FeatureCollection","features":[]}',
    '{"type":"Polygon","coordinates":[[[0,0],[0.00001,0],[0,0.00001],[0,0]]]}'])
def test_invalid(value):
    with pytest.raises(ValueError):
        validate_boundary(value)


def test_workflow(sky):
    c = TestClient(app)
    c.follow_redirects = False
    assert c.get("/health").json() == {"status":"healthy"}
    assert c.get("/ready").status_code == 200
    assert c.get("/farms/add").status_code == 401
    info = dict(username="farmer",password="example123")
    assert c.post("/api/auth/register",data=dict(info,email="a@example.org")).status_code == 302
    c.get("/api/auth/logout")
    assert c.post("/api/auth/login",data=dict(info,password="bad")).status_code == 400
    assert c.post("/api/auth/login",data=info).status_code == 302
    data = dict(name="North",crop_type="Wheat",planting_date="2025-01-01")
    assert c.post("/farms/add",data=dict(data,boundary_geojson="bad")).status_code == 400
    r = c.post("/farms/add",data=data,files={"boundary_file":("demo.geojson",Path("demo_boundary.geojson").read_bytes())})
    assert r.status_code == 302
    url = r.headers["location"]
    assert c.get(url).status_code == 200
    run = url.replace("/farms/","/analysis/") + "/run"
    sky.error = TimeoutError("private")
    r = c.post(run)
    assert r.status_code == 502 and "private" not in r.text
    sky.error = None
    assert c.post(run).status_code == 404
    sky.add(days_ago=3)
    r = c.post(run)
    assert r.status_code == 302, r.text
    page = c.get(r.headers["location"])
    assert page.status_code == 200 and "no newer clear picture" not in page.text
    for index,expected in [("ndvi",0.5),("ndwi",0.2)]:
        with rasterio.open(next((settings.RASTER_DIR / url.split("/")[-1]).glob(index+"_*.tif"))) as src:
            assert np.nanmedian(src.read(1)) == pytest.approx(expected, abs=0.001)
    r = c.post(run)
    assert "no newer clear picture" in c.get(r.headers["location"]).text
    c.get("/api/auth/logout")
    c.post("/api/auth/register",data=dict(username="second",email="b@example.org",password="demo12345"))
    assert c.get(url).status_code == 404
    assert c.post(run).status_code == 404


