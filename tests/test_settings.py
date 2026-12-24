"""Settings page: units, account changes, alert preferences, renaming and deleting fields."""
import json
import re
import shutil
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.database import Base, SessionLocal, engine
from app.main import app
from app.models import (Acquisition, Alert, Farm, FieldImage, FieldSchedule, FieldVisit, LandCheck, Observation,
                        StressResult, User, Zone, ZoneStat)
from app.services import alerts, pipeline
from app.units import format_area, format_clock
from fakes import BOUNDARY, day_ago

FIELD_TABLES = (Acquisition, Alert, FieldImage, FieldSchedule, FieldVisit, LandCheck, Observation, Zone)
PREFERENCES = dict(area_unit="kanal", temp_unit="F", time_format="12", alerts_on="true", alert_level="normal", map_base="osm",
                   home_province="Sindh", usual_crop="cotton")


@pytest.fixture
def db():
    Base.metadata.create_all(engine)
    session = SessionLocal()
    for table in reversed(Base.metadata.sorted_tables):
        session.execute(table.delete())
    session.commit()
    yield session
    session.close()


def sign_up(name="ali"):
    client = TestClient(app)
    client.post("/api/auth/register", data=dict(username=name, email=f"{name}@example.org", password="example123"))
    return client


@pytest.fixture
def client(db):
    return sign_up()


def user(db, name="ali"):
    db.expire_all()
    return db.query(User).filter_by(username=name).one()


def add_field(db, owner="ali", name="North"):
    farm = Farm(user_id=user(db, owner).id, name=name, crop_type="wheat", boundary_geojson=json.dumps(BOUNDARY),
                area_ha=32.4, planting_date=datetime.utcnow() - timedelta(days=200))
    db.add(farm)
    db.commit()
    return farm


@pytest.mark.parametrize("ha,unit,text", [
    (0.404686, "acre", "1.0 acres"),
    (0.404686, "kanal", "8 kanal"),
    (0.0025293, "kanal", "1 marla"),
    (0.404686 / 8 * 1.25, "kanal", "1 kanal 5 marla"),
    (0, "kanal", "0 marla"),
    (1234.56, "ha", "1,234.6 ha"),
])
def test_area(ha, unit, text):
    assert format_area(ha, unit) == text


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node.js")
def test_browser_shows_the_same_areas():
    sizes = [0, 0.0025, 0.05, 0.4047, 1, 32.4, 999.99]
    script = Path("app/static/units.js").read_text(encoding="utf-8")
    for unit in ("ha", "acre", "kanal"):
        code = (f"globalThis.window = {{USER_PREFS: {{area: '{unit}', temp: 'F'}}}};\n{script}\n"
                f"console.log(JSON.stringify([{sizes}.map(h => Units.area(h, 1)), Units.tempText('Down to -2°C, then 40°C.')]))")
        out = subprocess.run(["node", "-e", code], capture_output=True, encoding="utf-8", check=True).stdout
        assert json.loads(out) == [[format_area(h, unit) for h in sizes], "Down to 28°F, then 104°F."]


def test_defaults_and_page(db, client):
    page = client.get("/settings").text
    assert "ali@example.org" in page and "You have not added a field yet" in page
    assert user(db).settings is None  # looking changes nothing
    assert TestClient(app).get("/settings").status_code == 401


def test_preferences_are_used_everywhere(db, client):
    farm = add_field(db)
    assert "32.4 ha" in client.get("/").text
    assert client.post("/settings/preferences", data=PREFERENCES).status_code == 200
    shown = format_area(32.4, "kanal")
    for path in ("/", "/settings", f"/farms/{farm.id}"):
        page = client.get(path).text
        assert shown in page and "32.4 ha" not in page, path
    page = client.get("/farms/add").text
    assert '<option value="cotton" selected>' in page
    prefs = json.loads(re.search(r"USER_PREFS = (\{.*?\});", page)[1])
    assert prefs == {"area": "kanal", "temp": "F", "clock": "12", "base": "osm", "province": "Sindh"}


def test_every_province_is_known_to_the_map(client):
    from app.routers.settings import PROVINCES
    page = client.get("/farms/add").text
    for province in PROVINCES:
        assert f"'{province}': {{" in page or f'"{province}": {{' in page, province


@pytest.mark.parametrize("change", [{"area_unit": "bigha"}, {"temp_unit": "K"}, {"temp_unit": "CF"}, {"time_format": "1"}, {"alert_level": "x"},
                                    {"map_base": "x"}, {"home_province": "x"}, {"usual_crop": "x"}])
def test_unknown_options_are_refused(db, client, change):
    assert client.post("/settings/preferences", data={**PREFERENCES, **change}).status_code in (400, 422)
    assert user(db).settings is None


def test_name(db, client):
    page = client.post("/settings/name", data=dict(full_name="  Ali   <b>Hassan</b> ")).text
    assert user(db).display_name == "Ali <b>Hassan</b>" and "<b>Hassan" not in page
    client.post("/settings/name", data=dict(full_name=""))
    assert user(db).display_name == "ali"
    assert client.post("/settings/name", data=dict(full_name="x" * 81)).status_code == 400


def test_email_needs_the_password_and_a_free_address(db, client):
    sign_up("sara")

    def change(email, password="example123"):
        return client.post("/settings/email", data=dict(email=email, password=password)).status_code
    assert change("new@example.org", "wrong") == 400
    assert change("not an address") == 400
    assert change("SARA@example.org") == 400
    assert user(db).email == "ali@example.org"
    assert change("new@example.org") == 200
    assert user(db).email == "new@example.org"


def test_password_change_signs_out_other_devices(db, client):
    other = TestClient(app)
    assert other.post("/api/auth/login", data=dict(username="ali", password="example123")).status_code == 200

    def change(old, new, repeat):
        return client.post("/settings/password", data=dict(password=old, new_password=new, repeat_password=repeat)).status_code
    assert change("wrong", "newpass1", "newpass1") == 400
    assert change("example123", "short", "short") == 400
    assert change("example123", "newpass1", "newpass2") == 400
    assert other.get("/settings").status_code == 200
    assert change("example123", "newpass1", "newpass1") == 200
    assert client.get("/settings").status_code == 200
    assert other.get("/settings").status_code == 401
    assert other.post("/api/auth/login", data=dict(username="ali", password="newpass1")).status_code == 200


def test_rename_and_ownership(db, client):
    farm = add_field(db)
    stranger = sign_up("sara")
    for action in ("rename", "delete"):
        assert stranger.post(f"/settings/fields/{farm.id}/{action}", data=dict(name="Mine")).status_code == 404
    assert client.post(f"/settings/fields/{farm.id}/rename", data=dict(name="  ")).status_code == 400
    client.post(f"/settings/fields/{farm.id}/rename", data=dict(name="River field"))
    db.expire_all()
    assert db.get(Farm, farm.id).name == "River field"


def test_delete_removes_everything_of_that_field_only(db, client, sky):
    first, second = add_field(db), add_field(db, name="South")
    sky.add(3)
    for farm in (first, second):
        pipeline.newest_result(db, farm)
        image = db.query(FieldImage).filter_by(farm_id=farm.id, status="DONE").first()
        db.add(Alert(farm_id=farm.id, kind="NEW", image_date=image.image_date,
                     stressed_share=0.3, status="SENT"))
        db.add(FieldVisit(farm_id=farm.id, image_date=image.image_date, zone_code="Z001", predicted="HIGH", seen="weak",
                          visited_on=image.image_date))
        db.commit()
    ids = first.id, second.id
    kept = {t: db.query(t).filter_by(farm_id=ids[1]).count() for t in FIELD_TABLES}
    assert (settings.RASTER_DIR / str(ids[0])).exists()
    assert client.post(f"/settings/fields/{ids[0]}/delete").status_code == 200
    db.expire_all()
    assert db.get(Farm, ids[0]) is None
    for table in FIELD_TABLES:
        assert db.query(table).filter_by(farm_id=ids[0]).count() == 0, table
        assert db.query(table).filter_by(farm_id=ids[1]).count() == kept[table], table
    observations = [i for i, in db.query(Observation.id)]
    for table in (StressResult, ZoneStat):
        rows = db.query(table).all()
        assert rows and all(row.observation_id in observations for row in rows)
    assert not (settings.RASTER_DIR / str(ids[0])).exists() and (settings.RASTER_DIR / str(ids[1])).exists()


def test_delete_waits_for_a_running_check(db, client, monkeypatch):
    farm = add_field(db)

    def busy(*args, **kwargs):
        raise pipeline.Busy
    monkeypatch.setattr(pipeline, "delete_field", busy)
    assert client.post(f"/settings/fields/{farm.id}/delete").status_code == 429
    db.expire_all()
    assert db.get(Farm, farm.id)


def stressed_field(db, shares):
    """A field whose pictures, oldest first, show these stressed shares."""
    farm = add_field(db)
    for age, share in zip(range(len(shares) * 5, 0, -5), shares):
        day = day_ago(age)
        shot = Acquisition(farm_id=farm.id, scene_id=f"S{age}", acquisition_date=datetime.utcnow() - timedelta(days=age),
                           cloud_cover=0)
        db.add(shot)
        db.flush()
        seen = Observation(farm_id=farm.id, acquisition_id=shot.id)
        db.add(seen)
        db.flush()
        db.add(FieldImage(farm_id=farm.id, image_date=day, status="DONE", source="daily", stressed_share=share,
                          observation_id=seen.id))
    db.commit()
    return farm


@pytest.mark.parametrize("level,share,expected", [
    ("early", 0.12, 1), ("normal", 0.12, 0), ("normal", 0.25, 1), ("serious", 0.25, 0), ("serious", 0.45, 1)])
def test_alert_sensitivity(db, client, level, share, expected):
    farm = stressed_field(db, [0, 0, share, share])
    client.post("/settings/preferences", data={**PREFERENCES, "alert_level": level})
    row = user(db).settings
    row.alerts_from = None  # the pictures here are older than this change of settings
    db.commit()
    alerts.record(db, db.get(Farm, farm.id))
    db.commit()
    assert db.query(Alert).count() == expected


def test_changing_alert_settings_does_not_bring_up_old_stress(db, client):
    farm = stressed_field(db, [0, 0, 0.12, 0.12])
    client.post("/settings/preferences", data={**PREFERENCES, "alert_level": "early"})
    db.expire_all()
    # The clock can give both the same time: then the picture still counts as the older one.
    user(db).settings.alerts_from = max(image.observation.created_at for image in db.get(Farm, farm.id).images)
    db.commit()
    alerts.record(db, db.get(Farm, farm.id))
    db.commit()
    assert db.query(Alert).count() == 0


def test_no_email_when_alerts_are_off(db, client, monkeypatch):
    farm = stressed_field(db, [0, 0, 0.5, 0.5])
    alerts.record(db, farm)
    db.commit()
    assert db.query(Alert).count() == 1
    sent = []
    monkeypatch.setattr(alerts, "deliver", sent.append)
    client.post("/settings/preferences", data={k: v for k, v in PREFERENCES.items() if k != "alerts_on"})
    db.expire_all()
    alerts.send_pending(db)
    db.expire_all()
    assert not sent and db.query(Alert).one().status == "EXPIRED"
    db.query(Alert).delete()
    db.commit()
    alerts.record(db, db.get(Farm, farm.id))
    assert db.query(Alert).count() == 0


@pytest.mark.parametrize("hour,minute,text", [(0, 5, "12:05 AM"), (9, 0, "9:00 AM"), (12, 0, "12:00 PM"), (17, 17, "5:17 PM")])
def test_twelve_hour_clock(hour, minute, text):
    at = datetime(2026, 12, 24, hour, minute)
    assert format_clock(at, "12") == text
    assert format_clock(at, "24") == f"{hour:02d}:{minute:02d}"


def test_settings_saved_by_an_older_version_are_kept(tmp_path, monkeypatch):
    from sqlalchemy import create_engine, text
    from app import database
    old = create_engine(f"sqlite:///{(tmp_path / 'old.db').as_posix()}")
    monkeypatch.setattr(database, "engine", old)
    database.prepare_tables()
    with old.begin() as c:
        c.execute(text("ALTER TABLE user_settings DROP COLUMN time_format"))
        c.execute(text("INSERT INTO user_settings (user_id, full_name, temp_unit, area_unit, alerts_on, alert_level, map_base, "
                       "home_province, usual_crop, session_version) VALUES (1, 'Ali', 'F', 'acre', 1, 'early', 'sat', '', '', 3)"))
    database.prepare_tables()
    database.prepare_tables()  # starting again changes nothing
    with old.connect() as c:
        assert c.execute(text("SELECT full_name, area_unit, time_format FROM user_settings")).all() == [("Ali", "acre", "24")]
    old.dispose()
