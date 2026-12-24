"""Where the sun and the moon are in the sky above a field. Worked out here, without any outside service.

Uses the short series of Montenbruck & Pfleger, "Astronomy on the Personal Computer": good to about
0.02 degrees for the sun and 0.1 for the moon, so rise and set times are right to a minute or two on flat land.
"""
from datetime import datetime, timedelta, timezone
from math import asin, atan2, cos, degrees, pi, radians, sin

STEP_MINUTES = 15
HORIZON = -0.833        # centre of the disc when its upper edge touches the horizon
MOON_PARALLAX = 0.9507  # we see the moon from the ground, not from the centre of the Earth
ARCSEC = pi / 648000
PHASES = ["New moon", "Waxing crescent", "First quarter", "Waxing gibbous",
          "Full moon", "Waning gibbous", "Last quarter", "Waning crescent"]


def _turn(x: float) -> float:
    """The fraction of a full turn, in radians."""
    return 2 * pi * (x % 1)


def _centuries(when: datetime) -> float:
    return (when - datetime(2000, 1, 1, 12, tzinfo=timezone.utc)).total_seconds() / 86400 / 36525


def sun_ecliptic(t: float) -> tuple:
    m = _turn(0.993133 + 99.997361 * t)
    return _turn(0.7859453 + m / (2 * pi) + (6893 * sin(m) + 72 * sin(2 * m) + 6191.2 * t) / 1296000), 0.0


def moon_ecliptic(t: float) -> tuple:
    mean = 0.606433 + 1336.855225 * t
    a = _turn(0.374897 + 1325.552410 * t)  # moon's anomaly
    s = _turn(0.993133 + 99.997361 * t)    # sun's anomaly
    d = _turn(0.827361 + 1236.853086 * t)  # distance from the sun
    f = _turn(0.259086 + 1342.227825 * t)  # distance from the node
    lon = (22640 * sin(a) - 4586 * sin(a - 2 * d) + 2370 * sin(2 * d) + 769 * sin(2 * a) - 668 * sin(s)
           - 412 * sin(2 * f) - 212 * sin(2 * a - 2 * d) - 206 * sin(a + s - 2 * d) + 192 * sin(a + 2 * d)
           - 165 * sin(s - 2 * d) - 125 * sin(d) - 110 * sin(a + s) + 148 * sin(a - s) - 55 * sin(2 * f - 2 * d))
    arg = f + (lon + 412 * sin(2 * f) + 541 * sin(s)) * ARCSEC
    h = f - 2 * d
    n = (-526 * sin(h) + 44 * sin(a + h) - 31 * sin(h - a) - 23 * sin(s + h) + 11 * sin(h - s)
         - 25 * sin(f - 2 * a) + 21 * sin(f - a))
    return _turn(mean + lon / 1296000), (18520 * sin(arg) + n) * ARCSEC


def position(body, when: datetime, lat: float, lon: float) -> tuple:
    """(height above the horizon, compass direction from north), in degrees."""
    t = _centuries(when)
    along, across = body(t)
    tilt = radians(23.43929 - 0.0130042 * t)
    x, y, z = cos(across) * cos(along), cos(across) * sin(along), sin(across)
    y, z = cos(tilt) * y - sin(tilt) * z, sin(tilt) * y + cos(tilt) * z
    sidereal = radians((280.46061837 + 360.98564736629 * t * 36525 + lon) % 360)
    hour, dec, lat = sidereal - atan2(y, x), asin(z), radians(lat)
    height = degrees(asin(sin(lat) * sin(dec) + cos(lat) * cos(dec) * cos(hour)))
    direction = degrees(atan2(-cos(dec) * sin(hour), sin(dec) * cos(lat) - cos(dec) * cos(hour) * sin(lat))) % 360
    if body is moon_ecliptic:
        height -= MOON_PARALLAX * cos(radians(height))
    return height, direction


def _crossing(body, low: datetime, high: datetime, lat: float, lon: float) -> datetime:
    rising = position(body, high, lat, lon)[0] > HORIZON
    while high - low > timedelta(seconds=10):
        middle = low + (high - low) / 2
        if (position(body, middle, lat, lon)[0] > HORIZON) == rising:
            high = middle
        else:
            low = middle
    return high


def moon_phase(when: datetime) -> dict:
    t = _centuries(when)
    along, across = moon_ecliptic(t)
    ahead = (along - sun_ecliptic(t)[0]) % (2 * pi)  # 0 is new, pi is full
    return {"name": PHASES[round(ahead / (2 * pi) * 8) % 8], "lit": round((1 - cos(ahead) * cos(across)) / 2, 3),
            "waxing": ahead < pi}


def sky(lat: float, lon: float, local_day: datetime, utc_offset: int, now: datetime) -> dict:
    """Heights and directions every 15 minutes, from noon yesterday to noon the day after tomorrow.

    Yesterday is there because the night just after midnight began then. Times are seconds since 1970, UTC.
    """
    begin = local_day.replace(tzinfo=timezone.utc) - timedelta(seconds=utc_offset, hours=12)
    times = [begin + timedelta(minutes=STEP_MINUTES * i) for i in range(72 * 60 // STEP_MINUTES + 1)]
    result = {"utc_offset": utc_offset, "start": int(begin.timestamp()), "step": STEP_MINUTES * 60, "events": [],
              "moon_phase": moon_phase(now)}
    for name, body in (("sun", sun_ecliptic), ("moon", moon_ecliptic)):
        track = [position(body, when, lat, lon) for when in times]
        result[name] = [[round(height, 1), round(direction)] for height, direction in track]
        for i in range(1, len(times)):
            up = track[i][0] > HORIZON
            if up != (track[i - 1][0] > HORIZON):
                at = _crossing(body, times[i - 1], times[i], lat, lon)
                result["events"].append({"kind": name + ("rise" if up else "set"), "at": int(at.timestamp())})
    result["events"].sort(key=lambda event: event["at"])
    return result
