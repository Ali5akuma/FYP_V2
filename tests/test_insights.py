"""Health over time, comparing dates, reports, field visits, sign-in limits, password reset and the phone app."""
import json
import re
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import auth
from app.config import settings
from app.main import app
from app.models import FieldVisit, Zone, ZoneStat
from app.routers.insights import local_today
from app.services import alerts, attempts, history, pipeline
from fakes import BOUNDARY, day_ago
from test_settings import add_field, client, db, sign_up, user  # noqa: F401  (fixtures)


@pytest.fixture(autouse=True)
def no_old_attempts():
    attempts._tries.clear()


@pytest.fixture
def field(db, client, sky):
    """Healthy 20 days ago; 3 days ago the east had become weak."""
    farm = add_field(db)
    sky.add(20)
    pipeline.newest_result(db, farm)
    sky.add(3, weak=0.3)
    pipeline.newest_result(db, farm)
    assert [i.image_date for i in history.done_images(db, farm)] == [day_ago(3), day_ago(20)]
    return farm


# --- Health over time and comparing dates ---

def test_trend(db, client, field):
    old, new = history.trend(db, field)
    assert (old["date"], new["date"]) == (day_ago(20).isoformat(), day_ago(3).isoformat())
    assert old["greenness"] == pytest.approx(0.5, abs=0.02)
    assert new["greenness"] < old["greenness"] - 0.05 and new["weak"] > 0.1
    page = client.get(f"/farms/{field.id}").text
    data = json.loads(re.search(r'id="trend-data">(.*?)</script>', page, re.S)[1])
    assert data == history.trend(db, field)


def test_trend_average_follows_zone_size(db, client, field):
    point = history.trend(db, field)[-1]
    pairs = db.query(ZoneStat.mean, Zone.area_ha).join(Zone, Zone.id == ZoneStat.zone_id).filter(
        ZoneStat.observation_id == point["obs"], ZoneStat.index_type == "NDVI").all()
    assert point["greenness"] == pytest.approx(sum(m * a for m, a in pairs) / sum(a for _, a in pairs))


def test_no_chart_for_a_single_picture(db, client, sky):
    farm = add_field(db)
    sky.add(3)
    pipeline.newest_result(db, farm)
    assert 'id="trend"' not in client.get(f"/farms/{farm.id}").text
    assert "Not enough pictures yet" in client.get(f"/analysis/{farm.id}/compare").text


def test_compare(db, client, field):
    url = f"/analysis/{field.id}/compare"
    page = client.get(url).text
    assert "became less green" in page and "What changed" in page
    # The order in which the dates are chosen does not matter.
    def body(text):
        return text[text.index("On average"):]
    assert body(client.get(f"{url}?a={day_ago(3)}&b={day_ago(20)}").text) == body(page)
    assert "became drier" in client.get(url + "?show=NDWI").text or "about the same" in client.get(url + "?show=NDWI").text
    assert client.get(url + "?show=XYZ").status_code == 400
    zones = [(z, json.loads(z.geometry_geojson)) for z in db.query(Zone).filter_by(farm_id=field.id)]
    new, old = history.done_images(db, field)
    result = history.compare(db, BOUNDARY, zones, old, new, "NDVI")
    changes = [row["change"] for row in result["rows"]]
    assert changes == sorted(changes) and changes[0] < -0.1
    assert "east" in result["rows"][0]["where"].lower()
    assert result["less"] + result["more"] + result["same"] == len(zones)


def test_colours():
    assert history.change_colour(0) == history.SAME_COLOUR
    assert history.change_colour(-9) == history.LESS and history.change_colour(9) == history.MORE
    assert history.change_colour(None) == history.value_colour(None, "NDVI") == history.NO_DATA
    assert history.ink_on("#000000") == "#FFFFFF" and history.ink_on("#FFFFFF") != "#FFFFFF"


# --- Report ---

def test_report(db, client, field):
    new, old = history.done_images(db, field)
    page = client.get(f"/analysis/{field.id}/report").text
    assert "Where to look" in page and "Greenness over time" in page and "https://wa.me/?text=" in page
    # A report about an older picture must not contain newer readings.
    earlier = client.get(f"/analysis/{field.id}/report?obs_id={old.observation_id}").text
    assert new.image_date.isoformat() not in earlier
    assert client.get(f"/analysis/{field.id}/report?obs_id=999999").status_code == 404


def test_nobody_else_can_look(db, client, field):
    stranger = sign_up("sara")
    obs = history.done_images(db, field)[0].observation_id
    for page in ("compare", "report"):
        assert stranger.get(f"/analysis/{field.id}/{page}").status_code == 404
    assert stranger.post(f"/analysis/{field.id}/visits", data=visit(db, field, obs)).status_code == 404
    client.post(f"/analysis/{field.id}/visits", data=visit(db, field, obs))
    saved = db.query(FieldVisit).one()
    assert stranger.post(f"/visits/{saved.id}/delete").status_code == 404
    assert "North" not in stranger.get("/accuracy").text and "North" not in stranger.get("/accuracy.csv").text


# --- Field visits ---

def visit(db, farm, obs, weak=True, **change):
    levels = history.zone_levels(db, obs)
    zone = next(z for z in db.query(Zone).filter_by(farm_id=farm.id) if (levels[z.id] in history.WEAK) == weak)
    return dict(dict(obs_id=obs, zone_code=zone.code, seen="weak", cause="water", note="", visited_on=str(local_today())), **change)


def test_visits(db, client, field):
    obs = history.done_images(db, field)[0].observation_id
    assert 'id="visit"' in client.get(f"/analysis/{field.id}/results").text
    url = f"/analysis/{field.id}/visits"
    assert "Your visit was saved" in client.post(url, data=visit(db, field, obs)).text
    client.post(url, data=visit(db, field, obs, weak=False, seen="healthy"))
    result = history.accuracy(history.visits_of(db, user(db)))
    assert (result["total"], result["right"]) == (2, 2)
    # Reporting the same spot again replaces the first report; a healthy spot has no cause.
    client.post(url, data=visit(db, field, obs, seen="healthy"))
    result = history.accuracy(history.visits_of(db, user(db)))
    assert (result["total"], result["right"], result["table"][True, False]) == (2, 1, 1)
    assert {v.cause for v in db.query(FieldVisit)} == {""}
    client.post(f"/visits/{db.query(FieldVisit).first().id}/delete")
    assert db.query(FieldVisit).count() == 1


@pytest.mark.parametrize("change", [
    dict(seen="maybe"), dict(cause="magic"), dict(note="x" * 301), dict(visited_on=str(local_today() + timedelta(days=1))),
    dict(visited_on=str(day_ago(4)))])
def test_impossible_visits_are_refused(db, client, field, change):
    obs = history.done_images(db, field)[0].observation_id
    assert client.post(f"/analysis/{field.id}/visits", data=visit(db, field, obs, **change)).status_code == 400
    assert db.query(FieldVisit).count() == 0


def test_a_hidden_spot_cannot_be_judged(db, client, sky):
    farm = add_field(db)
    sky.add(3, cloudy=0.25)
    pipeline.newest_result(db, farm)
    obs = history.done_images(db, farm)[0].observation_id
    levels = history.zone_levels(db, obs)
    hidden = next(z.code for z in db.query(Zone).filter_by(farm_id=farm.id) if levels.get(z.id, "UNDETERMINED") == "UNDETERMINED")
    assert f'<option value="{hidden}">' not in client.get(f"/analysis/{farm.id}/results").text
    data = dict(obs_id=obs, zone_code=hidden, seen="weak", visited_on=str(local_today()))
    assert client.post(f"/analysis/{farm.id}/visits", data=data).status_code == 400


def test_late_visits_do_not_count():
    def seen(days, predicted="HIGH"):
        return SimpleNamespace(image_date=date(2026, 1, 1), visited_on=date(2026, 1, 1) + timedelta(days=days),
                               predicted=predicted, seen="weak")
    result = history.accuracy([seen(0), seen(10), seen(11), seen(2, "LOW")])
    assert (result["total"], result["right"], result["was_weak"], result["said_weak"]) == (3, 2, 3, 2)
    assert history.accuracy([])["range"] is None


def test_likely_range():  # reference values of the Wilson score interval
    assert history.likely_range(8, 10) == pytest.approx((0.490, 0.943), abs=0.001)
    assert history.likely_range(1, 1) == pytest.approx((0.207, 1.0), abs=0.001)


def test_spreadsheet_never_runs_a_note(db, client, field):
    obs = history.done_images(db, field)[0].observation_id
    client.post(f"/analysis/{field.id}/visits", data=visit(db, field, obs, note='=HYPERLINK("x")'))
    text = client.get("/accuracy.csv").text
    assert "'=HYPERLINK" in text and ",=HYPERLINK" not in text and "Too little water" in text


# --- Wrong passwords ---

def try_login(client, password, name="ali", address="1.1.1.1"):
    return client.post("/api/auth/login", data=dict(username=name, password=password),
                       headers={"X-Real-IP": address}, follow_redirects=False).status_code


def test_wrong_passwords_are_limited(client, monkeypatch):
    assert [try_login(client, "bad") for _ in range(6)] == [400] * 5 + [429]
    assert try_login(client, "example123") == 429  # even the right one, or guessing would still work
    assert try_login(client, "example123", address="2.2.2.2") == 302  # the owner elsewhere is not locked out
    now = attempts.time.monotonic()
    for _ in range(5):
        try_login(client, "bad", address="3.3.3.3")
    assert try_login(client, "example123", address="3.3.3.3") == 429
    monkeypatch.setattr(attempts.time, "monotonic", lambda: now + attempts.WINDOW + 60)
    assert try_login(client, "example123", address="3.3.3.3") == 302


def test_guessing_from_many_addresses_is_limited(client):
    for i in range(attempts.PER_ACCOUNT):
        attempts.failed("ali", f"10.0.0.{i}")
    assert try_login(client, "example123", address="9.9.9.9") == 429


def test_unknown_names_answer_the_same(client):
    assert [try_login(client, "bad", name="nobody") for _ in range(6)] == [400] * 5 + [429]


# --- Forgotten password ---

@pytest.fixture
def mail(monkeypatch):
    sent = []
    monkeypatch.setattr(settings, "SMTP_USER", "app@example.org")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "x")
    monkeypatch.setattr(settings, "PUBLIC_URL", "https://crop.example.org/")
    monkeypatch.setattr(alerts, "deliver", sent.append)
    return sent


def reset_link(message):
    return re.search(r"https://crop\.example\.org(/api/auth/reset\?token=\S+)", message.get_content())[1]


def test_reset_password(db, client, mail):
    visitor = TestClient(app)
    known = visitor.post("/api/auth/forgot", data=dict(email="ALI@example.org"), headers={"Host": "evil.example"})
    unknown = visitor.post("/api/auth/forgot", data=dict(email="nobody@example.org"))
    assert known.text == unknown.text and "a link is on its way" in known.text
    assert [m["To"] for m in mail] == ["ali@example.org"] and "evil" not in mail[0].get_content()
    link = reset_link(mail[0])
    token = link.split("token=")[1]
    page = visitor.get(link)
    assert page.status_code == 200 and page.headers["referrer-policy"] == "no-referrer"

    def save(new, again=None):
        return visitor.post("/api/auth/reset", data=dict(token=token, new_password=new, repeat_password=again or new), follow_redirects=False)
    assert save("abc").status_code == 400 and save("newpass1", "newpass2").status_code == 400
    assert save("newpass1").status_code == 303
    assert visitor.get("/settings").status_code == 200  # signed in here
    assert client.get("/settings").status_code == 401   # signed out everywhere else
    assert save("another1").status_code == 400          # the link works once
    assert try_login(visitor, "newpass1") == 302 and try_login(visitor, "example123") == 400


def test_reset_and_session_tokens_are_not_interchangeable(db, client, mail):
    assert auth.user_for_reset(db, auth.session_token(user(db))) is None
    token = auth.reset_token(user(db))
    assert auth.user_for_reset(db, token).username == "ali"
    client.cookies.clear()
    assert client.get("/settings", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    assert auth.user_for_reset(db, "") is None and auth.user_for_reset(db, token[:-3] + "abc") is None


def test_reset_links_expire(db, client, monkeypatch):
    monkeypatch.setattr(auth, "RESET_MINUTES", -1)
    assert auth.user_for_reset(db, auth.reset_token(user(db))) is None


def test_reset_mail_cannot_be_used_to_flood_someone(client, mail):
    for _ in range(9):
        client.post("/api/auth/forgot", data=dict(email="ali@example.org"))
    assert len(mail) == attempts.PER_DEVICE


def test_without_email_the_page_says_so(client):
    assert "cannot send email yet" in client.get("/api/auth/forgot").text
    assert "on its way" not in client.post("/api/auth/forgot", data=dict(email="ali@example.org")).text


# --- Phone app and saved files ---

def test_phone_app(client):
    manifest = client.get("/static/manifest.webmanifest").json()
    for icon in manifest["icons"]:
        data = client.get(icon["src"]).content
        assert data[:8] == b"\x89PNG\r\n\x1a\n"
        assert "{}x{}".format(*(int.from_bytes(data[i:i + 4], "big") for i in (16, 20))) == icon["sizes"]
    worker = client.get("/sw.js")
    assert "javascript" in worker.headers["content-type"] and worker.headers["cache-control"] == "no-cache"
    for path in re.search(r"FILES = \[(.*?)\]", worker.text)[1].replace("'", "").split(", "):
        assert client.get(path).status_code == 200


def test_only_versioned_files_are_kept_by_browsers(client):
    address = re.search(r'/static/style\.css\?v=\d+', client.get("/settings").text)[0]
    assert "immutable" in client.get(address).headers["cache-control"]
    assert "cache-control" not in client.get("/static/style.css").headers
    assert "immutable" not in client.get("/static/missing.css?v=1").headers.get("cache-control", "")
