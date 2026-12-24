"""The Urdu version: every text has a translation, sentences are recognised, and the choice is remembered."""
import json
import re
from collections import Counter
from datetime import datetime, timedelta
from html.parser import HTMLParser
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import i18n
from app.main import app
from app.models import Alert
from app.routers.settings import SAVED
from app.services import alerts, history, land_check, pipeline, sky as sky_maths, stress, weather
from fakes import day_ago
from test_settings import add_field, client, db, sign_up, user  # noqa: F401  (fixtures)
from texts import used_texts

LATIN = re.compile(r"[A-Za-z]{3,}")
# Names, units and technical words that stay as they are.
KEEP = re.compile(r"Crop Pulse|North|South|ali@example\.org|you@example\.com|\bali\b|https?://\S+|Open-Meteo\.com|OpenStreetMap contributors|ESA WorldCover project|"
                  r"Copernicus|Sentinel(-2)?|Impact Observatory, Esri, Microsoft|NDVI|NDWI|RULE_BASED_FALLBACK|z-score|Z-score|GeoJSON|"
                  r"\.geojson|\.json|JavaScript|S2_\w+|L2A|\bstd\b|\bCSV\b|\bPDF\b|Ctrl|Enter|precision|recall|English|JSON|Polygon", re.I)


def ur(text, **values):
    return i18n.translate(text, "ur", **values)


def english_left(text):
    return LATIN.findall(KEEP.sub("", text))


def test_every_text_of_the_pages_is_translated():
    texts = i18n._texts("ur")
    missing = [text for text in used_texts() if text not in texts and ur(text) == text and english_left(text)
               and not text.endswith(" ")]  # the start of a sentence that is put together in the browser
    assert missing == []


def test_places_to_fill_are_the_same_in_both_languages():
    for key, value in i18n._texts("ur").items():
        assert Counter(i18n.PLACE.findall(key)) == Counter(i18n.PLACE.findall(value)), key
        assert re.findall(r"</?\w+>", key) == re.findall(r"</?\w+>", value), key
        assert not english_left(i18n.PLACE.sub("", re.sub(r"</?\w+>", "", value))), key


def test_no_text_is_listed_twice():
    source = open("app/static/lang-ur.js", encoding="utf-8").read()
    pairs = json.loads(source[source.index("{"):source.rindex("}") + 1], object_pairs_hook=lambda pairs: pairs)
    assert [key for key, n in Counter(key for key, _ in pairs).items() if n > 1] == []


@pytest.mark.parametrize("text,expected", [
    ("15 Dec 2026", "15 دسمبر 2026"), ("Sat 26 Sept", "ہفتہ، 26 ستمبر"), ("Dec 2026", "دسمبر 2026"),
    ("12 kanal 5 marla", "12 کنال 5 مرلہ"), ("5 h 20 min", "5 گھنٹے 20 منٹ"), ("My own field", "My own field"), ("", ""),
])
def test_generated_texts(text, expected):
    assert ur(text) == expected
    assert i18n.translate(text, "en") == text


def test_numbers_are_kept_in_one_piece():
    """Right-to-left text would show 9°C as C°9."""
    assert ur("Feels like {temp}", temp="9°C") == "محسوس: \u20669°C\u2069"
    assert ur("e.g. 5:17 PM") == "مثلاً \u20665:17 PM\u2069"
    assert ur("{n} to {n2}", n="-0.12", n2="0.40") == "\u2066-0.12\u2069 سے 0.40"
    assert ur("2026-12-15") == "2026-12-15" and ur("Z011") == "Z011"
    assert i18n.translate("Feels like {temp}", "en", temp="9°C") == "Feels like 9°C"


def test_values_are_filled_in_as_they_are():
    assert "{n} Sat" in ur("Delete “{field}”?", field="{n} Sat")
    assert i18n.translate("Delete “{field}”?", "en", field="Map") == "Delete “Map”?"


def day(offset, **change):
    at = datetime(2026, 12, 24) + timedelta(days=offset)
    return dict(dict(offset=offset, weekday=at.strftime("%a"), rain_mm=0.0, rain_chance=0, temp_min=12, temp_max=25, wind_kmh=8), **change)


def test_weather_sentences():
    week = lambda **change: [day(i, **(change if i == change.get("on", 2) else {})) for i in range(-7, 8)]
    cases = [week(), week(rain_mm=30, rain_chance=90), week(rain_mm=6.4, rain_chance=90), week(rain_mm=6, rain_chance=20), week(on=0, rain_mm=8),
             week(on=-2, rain_mm=30), week(temp_min=1), week(on=1, temp_max=46), week(wind_kmh=60), week(rain_mm=None), week(on=7, temp_min=None, rain_mm=None)]
    cases.append([day(i, rain_mm=1.5 if i > 0 else 0) for i in range(-7, 8)])
    cases.append([day(i, rain_mm=2) for i in range(-7, 8)])
    notes = {note["text"] for case in cases for note in weather.farming_notes(case)}
    hours = lambda *values: [{"at": f"{i:02}:00", "humidity": v} for i, v in enumerate(values)]
    notes |= {weather.humidity_note(hours(*values))["text"] for values in ([95] * 24, [60] * 23 + [15], [60] * 24)}
    notes |= {label for _, label in weather.WEATHER_CODES.values()} | {word for _, word in weather.HUMIDITY_WORDS} | set(sky_maths.PHASES)
    assert len(notes) > 40
    assert [n for n in notes if english_left(ur(n))] == []


def test_result_sentences():
    def zones(*levels):
        square = {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]]}
        return [{"zone": SimpleNamespace(code=f"Z{i}", area_ha=1), "geometry": square, "ndvi": SimpleNamespace(mean=0.5), "ndwi": SimpleNamespace(mean=0.1),
                 "ndvi_stress": SimpleNamespace(severity=level, is_anomalous=level not in ("NO_STRESS", "UNDETERMINED")),
                 "ndwi_stress": SimpleNamespace(severity=level, is_anomalous=level not in ("NO_STRESS", "UNDETERMINED"))} for i, level in enumerate(levels)]
    texts = set()
    for crop in ("wheat", "other"):
        for levels in (["NO_STRESS"], ["LOW"], ["LOW"] * 2, ["MODERATE"], ["MODERATE"] * 2, ["HIGH"], ["HIGH"] * 3, ["UNDETERMINED"], ["NO_STRESS", "UNDETERMINED"]):
            for ratio in (0.3, 0.6, 1.0):
                s = stress.generate_farm_summary(crop, zones(*levels), ratio)
                texts |= {s[k] for k in ("overall_label", "headline", "subline", "confidence_label", "confidence_note", "ndvi_plain", "ndwi_plain")}
                texts |= {*s["possible_causes"], *s["next_steps"], *(z[k] for z in s["priority_zones"] for k in ("reason", "where"))}
    texts |= {describe(v) for describe in (stress.describe_ndvi_value, stress.describe_ndwi_value) for v in (None, -0.5, 0, 0.12, 0.3, 0.5, 0.9)}
    for verdict, confirmed in (("farmland", False), ("mixed", False), ("not_farmland", False), ("not_farmland", True)):
        check = SimpleNamespace(verdict=verdict, confirmed=confirmed, crop_share=0.1,
                                detail_json=json.dumps({"cover": [{"name": land_check.BUILT, "percent": 90}], "years": [2023]}))
        texts |= {land_check.describe(check)[k] for k in ("title", "text")}
    texts |= {name for source in land_check.MAPS.values() for name in source["classes"].values()} | {message for _, message in SAVED.values()}
    texts |= {f"Clouds, shadow or snow: {pipeline._only(v)} of the field was clear." for v in (0, 0.4)}
    texts |= {f"The picture covers {pipeline._only(v)} of the field." for v in (0, 0.4)}
    assert [text for text in texts if english_left(ur(text))] == []


class Words(HTMLParser):
    """The text a visitor sees or hears."""
    def __init__(self, page):
        super().__init__()
        self.found, self.hidden = [], 0
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        self.hidden += tag in ("script", "style")
        self.found += [value for name, value in attrs if name in ("placeholder", "title", "aria-label", "alt", "label") and value]

    def handle_endtag(self, tag):
        self.hidden -= tag in ("script", "style")

    def handle_data(self, data):
        if not self.hidden:
            self.found.append(data)


def test_whole_pages_in_urdu(db, client, sky):  # noqa: F811
    farm = add_field(db)
    sky.add(20)
    pipeline.newest_result(db, farm)
    sky.add(8, cloudy=0.6)
    pipeline.newest_result(db, farm)
    sky.add(3, weak=0.3)
    pipeline.newest_result(db, farm)
    client.post("/language", data=dict(language="ur", back="/"))
    image = history.done_images(db, farm)[0]
    zone = next(z for z in farm.zones if history.zone_levels(db, image.observation_id)[z.id] in history.WEAK)
    client.post(f"/analysis/{farm.id}/visits", data=dict(obs_id=image.observation_id, zone_code=zone.code, seen="weak", cause="pest", visited_on=str(day_ago(1))))
    pages = ["/", "/farms/add", f"/farms/{farm.id}", f"/analysis/{farm.id}/results?seen=1", f"/analysis/{farm.id}/compare", f"/analysis/{farm.id}/compare?show=NDWI",
             f"/analysis/{farm.id}/report", "/accuracy", "/settings"]
    signed_out = TestClient(app, cookies={"lang": "ur"})
    for visitor, address in [(client, page) for page in pages] + [(signed_out, "/api/auth/" + page) for page in ("login", "register", "forgot", "reset")]:
        page = visitor.get(address).text
        assert '<html lang="ur" dir="rtl">' in page, address
        left = {word.strip() for word in Words(page).found if english_left(word)}
        assert left == set(), address


# --- Choosing the language ---

def test_english_is_the_default(client):  # noqa: F811
    page = client.get("/").text
    assert '<html lang="en" dir="ltr">' in page and "My Fields" in page and "lang-ur.js" not in page


def test_the_account_remembers_the_language(db, client):  # noqa: F811
    assert client.post("/language", data=dict(language="ur", back="/settings")).url.path == "/settings"
    assert user(db).settings.language == "ur"
    elsewhere = TestClient(app)
    elsewhere.post("/api/auth/login", data=dict(username="ali", password="example123"))
    assert 'lang="ur"' in elsewhere.get("/").text
    elsewhere.get("/api/auth/logout")
    assert 'dir="rtl"' in elsewhere.get("/api/auth/login").text  # the sign-in page keeps it too


def test_a_choice_on_the_sign_in_page_is_kept_for_a_new_account(db):  # noqa: F811
    visitor = TestClient(app)
    visitor.post("/language", data=dict(language="ur", back="/api/auth/register"))
    visitor.post("/api/auth/register", data=dict(username="sara", email="sara@example.org", password="example123"))
    assert user(db, "sara").settings.language == "ur"


@pytest.mark.parametrize("back", ["https://evil.example", "//evil.example", "/\\evil.example", "evil"])
def test_the_switch_never_leads_to_another_site(client, back):  # noqa: F811
    assert client.post("/language", data=dict(language="ur", back=back), follow_redirects=False).headers["location"] == "/"


def test_unknown_language(client):  # noqa: F811
    assert client.post("/language", data=dict(language="xx")).status_code == 400
    client.cookies.set("lang", "../../x")
    assert '<html lang="en"' in client.get("/api/auth/forgot").text


def test_names_stay_as_typed_and_safe(db, client):  # noqa: F811
    add_field(db, name="Map")
    add_field(db, name="<b>x</b>")
    client.post("/language", data=dict(language="ur"))
    page = client.get("/settings").text
    assert "«Map»" in page and "<b>x</b>" not in page and "&lt;b&gt;x&lt;/b&gt;" in page


def test_emails_follow_the_language(db, client):  # noqa: F811
    farm = add_field(db)
    client.post("/language", data=dict(language="ur"))
    db.expire_all()
    for kind in ("NEW", "WORSE"):
        message = alerts.compose(Alert(farm=farm, image_date=day_ago(1), kind=kind, stressed_share=0.4))
        assert english_left(message["Subject"] + message.get_content()) == []
        db.expunge_all()
        farm = db.merge(farm)
    reset = alerts.compose_reset(user(db), "https://example.org/x", 30)
    assert "السلام علیکم" in reset.get_content() and "https://example.org/x" in reset.get_content()


# --- Error pages ---

def test_errors_are_readable_pages_for_people(client):  # noqa: F811
    html = {"Accept": "text/html"}
    client.post("/language", data=dict(language="ur"))
    missing = client.get("/farms/999", headers=html)
    assert missing.status_code == 404 and "کھیت نہیں ملا" in missing.text
    assert client.get("/farms/999").json() == {"detail": "Farm not found"}
    client.get("/api/auth/logout")
    signed_out = client.get("/settings", headers=html)
    assert signed_out.status_code == 401 and "/api/auth/login" in signed_out.text
