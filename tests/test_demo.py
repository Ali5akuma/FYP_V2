from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
import numpy as np
import pytest
import rasterio
from fastapi.testclient import TestClient
from rasterio.transform import from_bounds
from app.main import app
from app.config import settings
from app.routers.farms import validate_boundary
from app.services import satellite, stress, geospatial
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


def fake_bands(item, farm_id, **kwargs):
    folder = settings.RASTER_DIR / str(farm_id)
    folder.mkdir(parents=True,exist_ok=True)
    paths = {}
    for name,value in dict(B04=2,B08=6,B11=4,SCL=4).items():
        paths[name] = str(folder / (name + ".tif"))
        data = np.full((140,160),value,dtype="float32")
        if name == "SCL":
            data[20:30,20:30] = 9
        if name == "B08":
            data[50,50] = -2
        with rasterio.open(paths[name],"w",driver="GTiff",width=160,height=140,
                           count=1,dtype="float32",crs="EPSG:4326",
                           transform=from_bounds(72.049,30.399,72.065,30.413,160,140)) as dest:
            dest.write(data,1)
    return paths


def test_workflow(monkeypatch):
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
    run = "/analysis/1/run"
    def outage(*args):
        raise TimeoutError("private")
    monkeypatch.setattr(satellite,"search_scenes",outage)
    r = c.post(run)
    assert r.status_code == 502 and "private" not in r.text
    monkeypatch.setattr(satellite,"search_scenes",lambda *_: [])
    assert c.post(run).status_code == 404
    scene = SimpleNamespace(id="demo",datetime=datetime(2025,4,1),properties={})
    monkeypatch.setattr(satellite,"search_scenes",lambda *_: [scene])
    monkeypatch.setattr(satellite,"download_bands",fake_bands)
    with np.errstate(divide="ignore",invalid="ignore"):
        r = c.post(run)
    assert r.status_code == 302, r.text
    assert c.get(r.headers["location"]).status_code == 200
    for index,expected in [("ndvi",0.5),("ndwi",0.2)]:
        with rasterio.open(settings.RASTER_DIR / "1" / (index+"_latest.tif")) as src:
            a = src.read(1)
            assert np.nanmedian(a) == pytest.approx(expected)
            assert np.isnan(a).sum() >= 100
            if index == "ndvi":
                with rasterio.open(settings.RASTER_DIR / "1" / "B08.tif") as src_band:
                    point = src_band.xy(50,50)
                assert np.isnan(a[src.index(*point)])
    c.get("/api/auth/logout")
    c.post("/api/auth/register",data=dict(username="second",email="b@example.org",password="demo12345"))
    assert c.get(url).status_code == 404
    assert c.post(run).status_code == 404


