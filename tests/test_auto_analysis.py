import json
from datetime import datetime, timedelta
from threading import Thread
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from app.config import settings
from app.database import Base, SessionLocal
from app.main import app
from app.models import (Acquisition, Alert, Farm, FieldImage, FieldSchedule, LandCheck, Observation, StressResult, User,
                        ZoneStat)
from app.services import alerts, geospatial, pipeline, satellite, scheduler
from fakes import BOUNDARY, CRS, day_ago


@pytest.fixture
def db():
    scheduler._stop.clear()  # left set by a test that stopped the server
    with SessionLocal() as session:
        # Other test files leave fields behind; the scheduler would pick those up too.
        for table in reversed(Base.metadata.sorted_tables):
            if table.name != "users":
                session.execute(table.delete())
        session.commit()
        yield session


@pytest.fixture
def farm(db):
    return make_farm(db)


def make_farm(db, planted=200, name="North"):
    user = db.query(User).filter_by(username="auto").first()
    if not user:
        user = User(username="auto", email="auto@example.org", hashed_password="x")
    farm = Farm(owner=user, name=name, crop_type="wheat", planting_date=str(day_ago(planted)),
                boundary_geojson=json.dumps(BOUNDARY), area_ha=200)
    db.add(farm)
    db.commit()
    return farm


def run(db):
    scheduler.run_due()
    db.expire_all()


def next_day(db):
    """Make every field due again, as the daily hour does."""
    for schedule in db.query(FieldSchedule):
        schedule.last_checked_at -= timedelta(days=1)
    db.commit()


def due_now(db):
    """Let every planned retry come due."""
    past = datetime.utcnow() - timedelta(minutes=1)
    for table in (FieldImage, FieldSchedule, Alert):
        db.query(table).filter(table.next_try_at.isnot(None)).update({"next_try_at": past})
    db.commit()


def statuses(db, farm):
    rows = db.query(FieldImage).filter_by(farm_id=farm.id).order_by(FieldImage.image_date)
    return {(datetime.utcnow().date() - row.image_date).days: row.status for row in rows}


# --- backfill, daily check, duplicates -------------------------------------------------------

def test_backfill_then_only_new_pictures(db, farm, sky):
    for days in (120, 80, 50, 20):
        sky.add(days)
    run(db)
    assert statuses(db, farm) == {80: "DONE", 50: "DONE", 20: "DONE"}  # 120 days is outside the backfill
    assert farm.schedule.backfilled_at and {i.source for i in farm.images} == {"backfill"}

    reads = sky.reads
    run(db)  # not due
    next_day(db)
    run(db)  # due, but nothing new
    assert sky.reads == reads and db.query(Observation).filter_by(farm_id=farm.id).count() == 3

    sky.add(1)
    next_day(db)
    run(db)
    assert statuses(db, farm)[1] == "DONE" and farm.images[0].source == "daily"


def test_a_date_is_stored_once(db, farm, sky):
    sky.add(5, tile="A")
    sky.add(5, tile="B")
    threads = [Thread(target=analyse_newest, args=(farm.id,)) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    run(db)
    db.expire_all()
    assert db.query(Observation).filter_by(farm_id=farm.id).count() == 1
    assert statuses(db, farm) == {5: "DONE"}
    db.add(FieldImage(farm_id=farm.id, image_date=day_ago(5), status="DONE", source="daily"))
    with pytest.raises(IntegrityError):  # the database itself refuses a duplicate
        db.commit()
    db.rollback()


def analyse_newest(farm_id):
    with SessionLocal() as db:
        pipeline.newest_result(db, db.get(Farm, farm_id))


def test_results_from_before_this_feature_are_analysed_again(db, farm, sky):
    sky.add(100)
    old = Acquisition(farm_id=farm.id, scene_id="old", status="COMPLETED",
                      acquisition_date=datetime.combine(day_ago(100), datetime.min.time()))
    db.add(old)
    db.flush()
    db.add(Observation(farm_id=farm.id, acquisition_id=old.id))
    db.commit()
    run(db)
    assert statuses(db, farm) == {100: "DONE"}  # older than 90 days, but it had a result


def test_missed_days_are_caught_up(db, farm, sky):
    run(db)
    farm.schedule.last_checked_at -= timedelta(days=40)
    db.commit()
    sky.add(35)
    run(db)
    assert statuses(db, farm) == {35: "DONE"}


def test_daily_slot():
    assert scheduler.last_daily_slot(datetime(2026, 1, 10, 2, 59)) == datetime(2026, 1, 9, 3)
    assert scheduler.last_daily_slot(datetime(2026, 1, 10, 3, 0)) == datetime(2026, 1, 10, 3)


# --- clouds and tiles ------------------------------------------------------------------------

def test_cloudy_pictures_are_skipped_with_a_reason(db, farm, sky):
    sky.add(10, cloudy=0.5)
    sky.add(5, start_at=0.6)
    run(db)
    cover, cloud = farm.images
    assert (cloud.status, cover.status) == ("SKIPPED", "SKIPPED")
    assert cloud.reason.startswith("Clouds, shadow or snow: only 5") or cloud.reason.startswith(
        "Clouds, shadow or snow: only 4")
    assert "covers only" in cover.reason
    assert db.query(Observation).filter_by(farm_id=farm.id).count() == 0


def test_a_better_tile_that_is_published_later_is_used(db, farm, sky):
    sky.add(3, start_at=0.6, tile="A")  # covers only part of the field
    run(db)
    assert statuses(db, farm) == {3: "SKIPPED"}
    clear = sky.add(3, tile="B")
    next_day(db)
    run(db)
    assert statuses(db, farm) == {3: "DONE"}
    assert farm.images[0].observation.acquisition.scene_id == clear.id


def test_haze_seen_by_only_one_of_two_tiles(db, farm, sky):
    sky.add(3, tile="A")
    sky.add(3, tile="B", cloudy=0.9)
    run(db)
    assert statuses(db, farm) == {3: "SKIPPED"} and "disagree" in farm.images[0].reason


def test_field_at_a_tile_edge_keeps_its_position(sky):
    whole, cut = sky.add(4, weak=0.5), sky.add(4, weak=0.5, start_at=0.2, tile="B")
    indices = []
    for item in (whole, cut):
        scl = satellite.read_band(item, "SCL", BOUNDARY)
        grid = geospatial.field_grid(BOUNDARY, scl[2])
        clear, ratio, _ = geospatial.clear_pixels(scl, grid)
        bands = {b: satellite.read_band(item, b, BOUNDARY) for b in satellite.REFLECTANCE_BANDS}
        indices.append(geospatial.process_scene(bands, clear, grid, 1000)["ndvi"])
    assert ratio == pytest.approx(0.8, abs=0.03)
    both = ~np.isnan(indices[1])
    assert both.any() and np.allclose(indices[0][both], indices[1][both])


@pytest.mark.parametrize("baseline", ["03.01", "05.11"])
def test_reflectance_offset(db, farm, sky, baseline):
    sky.add(5, baseline=baseline)
    run(db)
    mean = db.query(ZoneStat.mean).filter_by(observation_id=farm.images[0].observation_id, index_type="NDVI").first()[0]
    assert mean == pytest.approx(0.5, abs=0.001)  # (5000 - 1667) / (5000 + 1667)


# --- failures --------------------------------------------------------------------------------

def test_failed_picture_is_retried_then_given_up(db, farm, sky, caplog):
    bad = sky.add(20)
    sky.add(10)
    sky.broken.add(bad.id)
    run(db)
    assert statuses(db, farm) == {20: "FAILED", 10: "DONE"}  # the others are not held up
    assert "SECRET" not in caplog.text and "ConnectionError" in caplog.text
    reads = sky.reads
    run(db)
    assert sky.reads == reads  # not before its time
    for _ in settings.RETRY_HOURS:
        due_now(db)
        run(db)
    assert statuses(db, farm)[20] == "GAVE_UP"
    reads = sky.reads
    next_day(db)
    run(db)
    assert sky.reads == reads


def test_retry_succeeds_and_later_pictures_are_judged_again(db, farm, sky):
    items = [sky.add(days) for days in (40, 30, 20)] + [sky.add(10, green=2500)]
    sky.broken.add(items[0].id)
    run(db)

    def z_scores():
        newest = farm.images[0].observation_id
        return {z for z, in db.query(StressResult.z_score).filter_by(observation_id=newest)}
    assert z_scores() == {None}  # only two earlier pictures
    sky.broken.clear()
    due_now(db)
    run(db)
    assert set(statuses(db, farm).values()) == {"DONE"}
    assert None not in z_scores()
    zones = db.query(ZoneStat).filter_by(observation_id=farm.images[0].observation_id).count()
    assert db.query(StressResult).filter_by(observation_id=farm.images[0].observation_id).count() == zones


def test_search_outage_is_retried(db, farm, sky):
    sky.add(5)
    sky.error = TimeoutError()
    run(db)
    assert "could not be reached" in farm.schedule.last_error and not farm.schedule.backfilled_at
    sky.error = None
    run(db)
    assert statuses(db, farm) == {}  # waits for the planned time
    due_now(db)
    run(db)
    assert statuses(db, farm) == {5: "DONE"} and farm.schedule.last_error is None


def test_a_full_outage_stops_early(db, farm, sky):
    sky.broken.update(sky.add(days).id for days in (50, 40, 30, 20, 10))
    run(db)
    assert statuses(db, farm) == {50: "FAILED", 40: "FAILED", 30: "FAILED"}
    assert not farm.schedule.backfilled_at


def test_one_bad_field_does_not_stop_the_others(db, sky):
    bad, good = make_farm(db), make_farm(db, name="Good")
    bad.boundary_geojson = "broken"
    db.commit()
    sky.add(5)
    run(db)
    assert statuses(db, good) == {5: "DONE"} and bad.schedule.last_error


def test_interrupted_picture_is_picked_up_after_a_restart(db, farm, sky, monkeypatch):
    sky.add(5)
    monkeypatch.setattr(pipeline, "_measure", lambda *_: (_ for _ in ()).throw(SystemExit()))
    with pytest.raises(SystemExit):
        scheduler.run_due()  # the server dies half-way
    monkeypatch.undo()
    db.expire_all()
    assert statuses(db, farm) == {5: "RUNNING"} and db.query(Observation).filter_by(farm_id=farm.id).count() == 0
    scheduler.recover()
    db.expire_all()
    assert statuses(db, farm) == {5: "FAILED"} and "restart" in farm.images[0].reason


def test_vanished_picture_is_not_searched_forever(db, farm, sky):
    sky.broken.add(sky.add(5).id)
    run(db)
    sky.items.clear()
    due_now(db)
    run(db)
    assert statuses(db, farm) == {5: "GAVE_UP"}


# --- planting date and land check ------------------------------------------------------------

def test_previous_crop_stays_out_of_history_and_alerts(db, sky):
    farm = make_farm(db, planted=15)
    for days in (60, 50, 40, 30):
        sky.add(days)
    sky.add(10, green=1500)
    sky.add(5, green=1500)
    run(db)
    for image in farm.images:
        assert {z for z, in db.query(StressResult.z_score).filter_by(observation_id=image.observation_id)} == {None}


def test_land_that_is_not_a_field_waits_for_the_farmer(db, farm, sky, monkeypatch):
    monkeypatch.setattr(settings, "LAND_CHECK_ENABLED", True)
    land = LandCheck(farm_id=farm.id, verdict="not_farmland", crop_share=0, detail_json="{}")
    db.merge(land)
    db.commit()
    sky.add(5)
    run(db)
    assert farm.schedule.on_hold and statuses(db, farm) == {}
    db.get(LandCheck, farm.id).confirmed = True
    db.commit()
    run(db)
    assert not farm.schedule.on_hold and statuses(db, farm) == {5: "DONE"}
    db.query(LandCheck).filter_by(farm_id=farm.id).delete()
    db.commit()


# --- alerts ----------------------------------------------------------------------------------

@pytest.mark.parametrize("confirm,shares,expected", [
    (1, [.05, .05], None),
    (1, [.40, .45], None),            # already so at the start: nothing appeared
    (1, [.05, .19], None),
    (1, [.05, .25], (1, "NEW")),
    (1, [.05, .25, .30], (1, "NEW")),       # still the same alert
    (1, [.05, .25, .45], (2, "WORSE")),
    (1, [.05, .25, .15, .25], (1, "NEW")),  # hovering near the limit is not new stress
    (1, [.05, .25, .05], None),
    (1, [.05, .25, .05, .30], (3, "NEW")),
    (1, [], None),
    (2, [.05, .60], None),                  # one bad picture may be haze
    (2, [.05, .60, .05], None),
    (2, [.05, .60, .25], (2, "NEW")),
    (2, [.05, .25, .25, .60], (2, "NEW")),
    (2, [.05, .25, .25, .60, .50], (4, "WORSE")),
    (2, [.40, .40, .40], None),
    (2, [.40, .70, .70], (2, "WORSE")),
])
def test_when_to_alert(monkeypatch, confirm, shares, expected):
    monkeypatch.setattr(settings, "ALERT_CONFIRM_PICTURES", confirm)
    images = [SimpleNamespace(n=n, stressed_share=s) for n, s in enumerate(shares)]
    event = alerts.current_event(images)
    assert (event and (event[0].n, event[1])) == expected


@pytest.fixture
def outbox(monkeypatch):
    sent = []
    monkeypatch.setattr(settings, "SMTP_USER", "sender@example.org")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "x")
    monkeypatch.setattr(settings, "PUBLIC_URL", "https://crop.example.org/")
    monkeypatch.setattr(alerts, "deliver", sent.append)
    return sent


def test_one_email_when_stress_appears(db, farm, sky, outbox):
    farm.name = "North\r\nBcc: x@example.org"
    db.commit()
    for days in (60, 50, 40, 30):
        sky.add(days)
    run(db)
    sky.add(5, weak=0.4)
    next_day(db)
    run(db)
    assert outbox == []  # waits for the next picture
    sky.add(3, weak=0.4)
    next_day(db)
    run(db)
    assert len(outbox) == 1
    mail = outbox[0]
    assert mail["To"] == "auto@example.org" and mail["Bcc"] is None and "has appeared" in mail["Subject"]
    assert f"https://crop.example.org/farms/{farm.id}" in mail.get_content()
    sky.add(1, weak=0.4)  # still stressed, no worse
    next_day(db)
    run(db)
    assert len(outbox) == 1 and db.query(Alert).one().status == "SENT"


def test_backfill_never_sends_email(db, farm, sky, outbox):
    for days in (60, 50, 40, 30):
        sky.add(days)
    sky.add(5, weak=0.4)
    sky.add(3, weak=0.4)
    run(db)
    next_day(db)
    run(db)
    assert farm.images[0].stressed_share > 0.2 and outbox == [] and db.query(Alert).count() == 0


def queue(db, farm, **values):
    db.add(Alert(farm_id=farm.id, image_date=day_ago(1), kind="NEW", stressed_share=.3, **values))
    db.commit()
    return db.query(Alert).one()


def test_email_failure_is_retried(db, farm, outbox, monkeypatch):
    alert = queue(db, farm)
    monkeypatch.setattr(alerts, "deliver", lambda _: (_ for _ in ()).throw(ConnectionError()))
    alerts.send_pending(db)
    assert (alert.status, alert.error) == ("PENDING", "ConnectionError") and alert.next_try_at
    monkeypatch.setattr(alerts, "deliver", outbox.append)
    alerts.send_pending(db)
    assert outbox == []
    due_now(db)
    alerts.send_pending(db)
    assert len(outbox) == 1 and alert.status == "SENT"


def test_without_email_settings_alerts_wait_then_expire(db, farm):
    alert = queue(db, farm)
    alerts.send_pending(db)
    assert alert.status == "PENDING" and alert.attempts == 0
    alert.created_at -= timedelta(days=4)
    db.commit()
    alerts.send_pending(db)
    assert alert.status == "EXPIRED"


@pytest.mark.parametrize("address", ["nobody", "a@x.org, b@x.org", "a@x.org\nBcc: b@x.org"])
def test_bad_address_is_not_used(db, farm, outbox, address):
    farm.owner.email = address
    alert = queue(db, farm)
    alerts.send_pending(db)
    assert alert.status == "FAILED" and outbox == []
    farm.owner.email = "auto@example.org"
    db.commit()


# --- server and pages ------------------------------------------------------------------------

def test_runs_in_the_background_without_a_browser(db, sky, monkeypatch):
    farm = make_farm(db)
    sky.add(5)
    monkeypatch.setattr(settings, "AUTO_ANALYSIS_ENABLED", True)
    with TestClient(app):  # only starts the server; no page is opened
        for _ in range(200):
            db.expire_all()
            if farm.schedule and farm.schedule.backfilled_at:
                break
            scheduler._stop.wait(0.05)
    assert statuses(db, farm) == {5: "DONE"}
    assert scheduler._thread is None


def test_pages(db, sky):
    client = TestClient(app)
    client.post("/api/auth/register", data=dict(username="pages", email="pages@example.org", password="example123"))
    r = client.post("/farms/add", data=dict(name="Page", crop_type="wheat", planting_date=str(day_ago(7)),
                                            boundary_geojson=json.dumps(BOUNDARY)))
    url = r.url.path
    sky.add(20)
    sky.add(10, cloudy=0.9)
    sky.broken.add(sky.add(8).id)
    sky.add(4)
    run(db)
    page = client.get(url).text
    for text in ("Before planting", "Clouds, shadow or snow:", "Will try again", "Done"):
        assert text in page
    farm_id = int(url.rsplit("/", 1)[1])
    newest, *_, oldest = db.get(Farm, farm_id).images
    assert "shows the previous crop" in client.get(f"/analysis/{farm_id}/results?obs_id={oldest.observation_id}").text
    assert str(newest.image_date) in client.get(f"/analysis/{farm_id}/results").text
    assert client.get("/").status_code == 200


def test_email_password_is_only_sent_over_tls(db, farm, monkeypatch):
    steps = []

    class Server:
        def __init__(self, host, port, timeout):
            steps.append((host, port))

        def __enter__(self):
            return self

        def __exit__(self, *_):
            steps.append("quit")

        def __getattr__(self, name):
            return lambda *_, **__: steps.append(name)

    monkeypatch.setattr(alerts.smtplib, "SMTP", Server)
    alerts.deliver(alerts.compose(queue(db, farm)))
    assert steps == [("smtp.gmail.com", 587), "starttls", "login", "send_message", "quit"]
