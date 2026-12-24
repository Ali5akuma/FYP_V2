"""Sun and moon positions, checked against published values."""
from datetime import datetime, timedelta, timezone
from math import degrees

import pytest

from app.services import sky

LAHORE = (31.55, 74.34)
PAKISTAN = 5 * 3600


def day(year, month, date):
    midnight = datetime(year, month, date)
    now = midnight.replace(tzinfo=timezone.utc)
    return sky.sky(*LAHORE, midnight, PAKISTAN, now)


def local(event):
    return datetime.fromtimestamp(event["at"], timezone.utc) + timedelta(seconds=PAKISTAN)


def test_moon_against_a_worked_example():
    # Meeus, Astronomical Algorithms, example 47.a: 12 April 1992, 0h
    along, across = sky.moon_ecliptic(-0.077221081451)
    assert degrees(along) == pytest.approx(133.1627, abs=0.1)
    assert degrees(across) == pytest.approx(-3.2291, abs=0.1)


@pytest.mark.parametrize("date,sunrise,sunset", [((2026, 12, 24), "06:59", "17:04"), ((2026, 12, 31), "07:01", "17:09")])
def test_sunrise_and_sunset(date, sunrise, sunset):  # expected times from Open-Meteo
    found = {e["kind"]: local(e) for e in day(*date)["events"] if local(e).date() == datetime(*date).date()}
    for kind, expected in (("sunrise", sunrise), ("sunset", sunset)):
        want = datetime.combine(found[kind].date(), datetime.strptime(expected, "%H:%M").time(), timezone.utc)
        assert abs((found[kind] - want).total_seconds()) <= 150, (kind, found[kind])


def test_sun_is_highest_in_the_south_at_midday():
    data = day(2026, 6, 21)
    height, direction = max(data["sun"])
    assert height == pytest.approx(90 - 31.55 + 23.44, abs=0.3)
    assert 150 < direction < 210
    noon = datetime.fromtimestamp(data["start"] + data["step"] * data["sun"].index([height, direction]), timezone.utc)
    assert (noon + timedelta(seconds=PAKISTAN)).hour in (11, 12)


def test_window_covers_every_moment_of_the_day():
    data = day(2026, 12, 24)
    end = data["start"] + data["step"] * (len(data["sun"]) - 1)
    midnight = int(datetime(2026, 12, 24, tzinfo=timezone.utc).timestamp()) - PAKISTAN
    assert data["start"] == midnight - 12 * 3600 and end == midnight + 60 * 3600
    assert len(data["moon"]) == len(data["sun"])
    assert [e["at"] for e in data["events"]] == sorted(e["at"] for e in data["events"])


@pytest.mark.parametrize("when,name,lit,waxing", [
    (datetime(2026, 8, 12, 17, 37), "New moon", 0, None),       # total solar eclipse
    (datetime(2026, 3, 3, 11, 38), "Full moon", 1, None),       # total lunar eclipse
    (datetime(2026, 8, 20), "First quarter", 0.5, True),
    (datetime(2026, 3, 11), "Last quarter", 0.5, False),
])
def test_moon_phase(when, name, lit, waxing):
    phase = sky.moon_phase(when.replace(tzinfo=timezone.utc))
    assert phase["name"] == name and phase["lit"] == pytest.approx(lit, abs=0.08)
    assert waxing is None or phase["waxing"] == waxing


def test_full_moon_rises_near_sunset():
    events = [e for e in day(2026, 3, 3)["events"] if local(e).date() == datetime(2026, 3, 3).date()]
    at = {e["kind"]: e["at"] for e in events}
    assert abs(at["moonrise"] - at["sunset"]) < 40 * 60
