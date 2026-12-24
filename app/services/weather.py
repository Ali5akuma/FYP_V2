"""Field weather from Open-Meteo: current conditions, past 7 days, next 7 days.

Free for non-commercial use, no API key. Data is CC BY 4.0, so any page that
shows it must credit and link Open-Meteo (https://open-meteo.com/en/terms).
"""
import logging
import time
from datetime import date, datetime, timedelta, timezone
from threading import Lock

import requests
from shapely.geometry import shape

from app.config import settings
from app.services.sky import sky

logger = logging.getLogger(__name__)

PAST_DAYS = 7
NEXT_DAYS = 7
MAX_CACHED_FIELDS = 256
MAX_NOTES = 3

CURRENT_FIELDS = [
    "temperature_2m", "relative_humidity_2m", "apparent_temperature",
    "is_day", "precipitation", "weather_code", "wind_speed_10m",
]
DAILY_FIELDS = [
    "weather_code", "temperature_2m_max", "temperature_2m_min", "precipitation_sum",
    "precipitation_probability_max", "relative_humidity_2m_mean", "wind_speed_10m_max",
]
HOURLY_FIELDS = ["relative_humidity_2m", "dew_point_2m", "temperature_2m"]
HOURS_AHEAD = 24

# Simple thresholds behind the farming notes.
RAIN_MM = 5.0            # a day with enough rain to matter for irrigation
HEAVY_RAIN_MM = 25.0
LIKELY_RAIN_CHANCE = 50  # percent
RELIABLE_DAYS = 3        # beyond this, forecasts are worded as "possible"
WET_SPELL_MM = 20.0      # total over the last 3 days
FROST_C = 2.0            # air temperature; the ground can be colder
HEAT_C = 40.0
WINDY_KMH = 25.0
DAMP_PERCENT = 90        # leaves can stay wet at this humidity
DAMP_HOURS = 8
DRY_PERCENT = 25
HUMIDITY_WORDS = [(30, "Dry"), (60, "Comfortable"), (80, "Humid"), (101, "Very humid")]

# WMO weather codes -> (icon, plain-language label)
WEATHER_CODES = {
    0: ("clear", "Clear sky"), 1: ("partly", "Mostly clear"),
    2: ("partly", "Partly cloudy"), 3: ("cloud", "Cloudy"),
    45: ("fog", "Fog"), 48: ("fog", "Freezing fog"),
    51: ("drizzle", "Light drizzle"), 53: ("drizzle", "Drizzle"), 55: ("drizzle", "Heavy drizzle"),
    56: ("drizzle", "Freezing drizzle"), 57: ("drizzle", "Freezing drizzle"),
    61: ("rain", "Light rain"), 63: ("rain", "Rain"), 65: ("rain", "Heavy rain"),
    66: ("rain", "Freezing rain"), 67: ("rain", "Freezing rain"),
    71: ("snow", "Light snow"), 73: ("snow", "Snow"), 75: ("snow", "Heavy snow"), 77: ("snow", "Snow"),
    80: ("rain", "Light showers"), 81: ("rain", "Showers"), 82: ("rain", "Heavy showers"),
    85: ("snow", "Snow showers"), 86: ("snow", "Heavy snow showers"),
    95: ("storm", "Thunderstorm"), 96: ("storm", "Thunderstorm with hail"),
    99: ("storm", "Thunderstorm with hail"),
}

_cache = {}
_cache_lock = Lock()


class WeatherUnavailable(Exception):
    """The weather provider could not be reached or sent an unusable reply."""


def field_point(boundary_geojson: dict) -> tuple:
    """A (lat, lon) inside the field, rounded to about 100 m."""
    point = shape(boundary_geojson).representative_point()
    return round(point.y, 3), round(point.x, 3)


def get_field_weather(boundary_geojson: dict) -> dict:
    key = field_point(boundary_geojson)
    with _cache_lock:
        entry = _cache.get(key)
    if entry and _is_fresh(entry):
        return entry["weather"]

    raw = _fetch(*key)
    try:
        weather = _build(raw)
        offset = int(raw.get("utc_offset_seconds") or 0)
        weather["sky"] = sky(*key, datetime.fromisoformat(weather["today"]), offset, datetime.now(timezone.utc))
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        logger.error("Weather reply unusable: %s", type(exc).__name__)
        raise WeatherUnavailable("unexpected reply") from exc

    with _cache_lock:
        if len(_cache) >= MAX_CACHED_FIELDS:
            _cache.pop(min(_cache, key=lambda k: _cache[k]["at"]), None)
        _cache[key] = {"at": time.monotonic(), "utc_offset": offset, "weather": weather}
    return weather


def _is_fresh(entry: dict) -> bool:
    if time.monotonic() - entry["at"] > settings.WEATHER_CACHE_MINUTES * 60:
        return False
    # "Today" must not survive past midnight at the field.
    field_now = datetime.now(timezone.utc) + timedelta(seconds=entry["utc_offset"])
    return field_now.date().isoformat() == entry["weather"]["today"]


def _fetch(lat: float, lon: float) -> dict:
    params = {
        "latitude": lat,
        "longitude": lon,
        "current": ",".join(CURRENT_FIELDS),
        "daily": ",".join(DAILY_FIELDS),
        "hourly": ",".join(HOURLY_FIELDS),
        "forecast_hours": HOURS_AHEAD + 1,
        "past_days": PAST_DAYS,
        "forecast_days": NEXT_DAYS + 1,  # the count includes today
        "timezone": "auto",
    }
    try:
        resp = requests.get(settings.WEATHER_API_URL, params=params, timeout=settings.WEATHER_TIMEOUT_SECONDS)
        resp.raise_for_status()
        return resp.json()
    except (requests.RequestException, ValueError) as exc:
        # Log the type only: the message contains the field's coordinates.
        logger.error("Weather request failed: %s", type(exc).__name__)
        raise WeatherUnavailable("request failed") from exc


def describe_code(code) -> tuple:
    return WEATHER_CODES.get(code, ("cloud", "Conditions not reported"))


def _build(raw: dict) -> dict:
    now = raw["current"]
    today = date.fromisoformat(now["time"][:10])
    daily = raw["daily"]

    days = []
    for i, day_text in enumerate(daily["time"]):
        day = date.fromisoformat(day_text)
        offset = (day - today).days
        if not -PAST_DAYS <= offset <= NEXT_DAYS:
            continue
        values = {name: daily[name][i] for name in DAILY_FIELDS}
        icon, label = describe_code(values["weather_code"])
        days.append({
            "date": day_text,
            "weekday": day.strftime("%a"),
            "day_label": f"{day.day} {day.strftime('%b')}",
            "offset": offset,
            "period": "past" if offset < 0 else "today" if offset == 0 else "forecast",
            "icon": icon,
            "label": label,
            "temp_max": values["temperature_2m_max"],
            "temp_min": values["temperature_2m_min"],
            "rain_mm": values["precipitation_sum"],
            "rain_chance": values["precipitation_probability_max"] if offset >= 0 else None,
            "humidity": values["relative_humidity_2m_mean"],
            "wind_kmh": values["wind_speed_10m_max"],
        })
    if [d["offset"] for d in days] != list(range(-PAST_DAYS, NEXT_DAYS + 1)):
        raise ValueError("incomplete date range")

    icon, label = describe_code(now["weather_code"])
    if icon in ("clear", "partly") and now.get("is_day") == 0:
        icon += "-night"
    return {
        "today": today.isoformat(),
        "updated": now["time"][11:16],
        "current": {
            "icon": icon,
            "label": label,
            "temp": now["temperature_2m"],
            "feels_like": now["apparent_temperature"],
            "humidity": now["relative_humidity_2m"],
            "wind_kmh": now["wind_speed_10m"],
            "rain_mm": now["precipitation"],
        },
        "humidity": _humidity(now, raw.get("hourly")),
        "days": days,
        "notes": farming_notes(days),
    }


def _humidity(now: dict, hourly) -> dict:
    """Humidity now and for the next 24 hours. The hours are left out if the provider sends none."""
    percent = now["relative_humidity_2m"]
    hours = []
    if hourly:
        rows = zip(hourly["time"], *(hourly[name] for name in HOURLY_FIELDS))
        hours = [{"at": at[11:16], "humidity": humidity, "dew_point": dew, "temp": temp}
                 for at, humidity, dew, temp in rows if at[:13] >= now["time"][:13]][:HOURS_AHEAD + 1]
    word = None if percent is None else next(word for limit, word in HUMIDITY_WORDS if percent < limit)
    return {"now": percent, "word": word, "hours": hours, "note": humidity_note(hours)}


def humidity_note(hours: list) -> dict:
    values = [h["humidity"] for h in hours[:HOURS_AHEAD]]
    if not values or None in values:
        return None
    damp = sum(value >= DAMP_PERCENT for value in values)
    if damp >= DAMP_HOURS:
        return {"level": "warning", "text": f"The air stays very damp for about {damp} of the next 24 hours. Leaves can "
                "stay wet, which helps fungal disease. Look for spots or rust, and avoid watering late in the day."}
    if min(values) <= DRY_PERCENT:
        driest = hours[values.index(min(values))]
        return {"level": "info", "text": f"The air gets dry around {driest['at']} ({driest['humidity']:.0f}%). "
                "Crops lose water faster then, so check the soil moisture."}
    return {"level": "info", "text": "No very damp or very dry spell is expected in the next 24 hours."}


def _when(day: dict) -> str:
    if day["offset"] == 0:
        return "today"
    if day["offset"] == 1:
        return "tomorrow"
    return f"in {day['offset']} days ({day['weekday']})"


def _mm(value: float) -> str:
    return f"{value:.0f} mm" if value >= 10 else f"{value:.1f} mm".replace(".0 mm", " mm")


def _total(days: list):
    """Summed rainfall, or None when any day is missing."""
    values = [d["rain_mm"] for d in days]
    return None if None in values else sum(values)


def _rain_note(days: list):
    rainy = [d for d in days if d["offset"] >= 0 and (d["rain_mm"] or 0) >= RAIN_MM]

    def likely(d):
        chance = d["rain_chance"]
        return d["offset"] <= RELIABLE_DAYS and (chance is None or chance >= LIKELY_RAIN_CHANCE)

    expected = [d for d in rainy if likely(d)]
    heavy = [d for d in expected if d["rain_mm"] >= HEAVY_RAIN_MM]
    if heavy:
        d = heavy[0]
        return ("warning", "rain", f"Heavy rain expected {_when(d)} (about {_mm(d['rain_mm'])}). "
                "Hold off irrigation and fertiliser, and check that drainage is clear.")
    if expected:
        d = expected[0]
        if d["offset"] == 0:
            return ("info", "rain", f"About {_mm(d['rain_mm'])} of rain in today's total. "
                    "Check the soil before irrigating.")
        return ("info", "rain", f"Rain expected {_when(d)} (about {_mm(d['rain_mm'])}), "
                "consider delaying irrigation.")
    if rainy:
        d = rainy[0]
        return ("info", "rain", f"Rain is possible {_when(d)} (about {_mm(d['rain_mm'])}), but not certain. "
                "Check the forecast again before planning irrigation.")
    return None


def farming_notes(days: list) -> list:
    """Short, rule-based notes. Warnings come first; at most MAX_NOTES."""
    past = [d for d in days if d["offset"] < 0]
    ahead = [d for d in days if d["offset"] > 0]
    today_on = [d for d in days if d["offset"] >= 0]
    past_mm, ahead_mm, recent_mm = _total(past), _total(ahead), _total(past[-3:])
    notes = []

    rain = _rain_note(days)
    if rain:
        notes.append(rain)
    elif recent_mm is not None and recent_mm >= WET_SPELL_MM:
        notes.append(("info", "rain", f"About {_mm(recent_mm)} of rain in the last 3 days. "
                      "Check the soil before irrigating, it may still be wet."))
    elif past_mm is not None and ahead_mm is not None and past_mm < RAIN_MM and ahead_mm < RAIN_MM:
        notes.append(("info", "dry", f"Little rain in the past 7 days ({_mm(past_mm)}) and little forecast for the "
                      f"next 7 ({_mm(ahead_mm)}). Check soil moisture and plan irrigation if the crop needs it."))
    elif ahead_mm is not None and ahead_mm >= RAIN_MM:
        notes.append(("info", "rain", f"Light rain forecast over the next 7 days (about {_mm(ahead_mm)} in total). "
                      "Allow for it when planning irrigation."))

    # Today's low has usually passed, so frost looks from tomorrow onwards.
    cold = [d for d in ahead if d["temp_min"] is not None and d["temp_min"] <= FROST_C]
    if cold:
        d = cold[0]
        notes.append(("warning", "frost", f"Frost is possible {_when(d)} (low near {d['temp_min']:.0f}°C). "
                      "Consider protecting young or sensitive crops."))

    hot = [d for d in today_on if d["temp_max"] is not None and d["temp_max"] >= HEAT_C]
    if hot:
        d = hot[0]
        notes.append(("warning", "heat", f"Very hot {_when(d)} (up to {d['temp_max']:.0f}°C). "
                      "If you irrigate, early morning or evening wastes less water."))

    windy = [d for d in today_on if d["offset"] <= 2 and (d["wind_kmh"] or 0) >= WINDY_KMH]
    if windy:
        d = windy[0]
        notes.append(("warning", "wind", f"Strong wind {_when(d)} (up to {d['wind_kmh']:.0f} km/h). "
                      "Avoid spraying in windy hours."))

    if not notes:
        complete = ahead_mm is not None and all(d["temp_min"] is not None and d["temp_max"] is not None for d in ahead)
        notes.append(("info", "ok", "No significant rain, frost, extreme heat or strong wind is forecast. "
                      "Carry on with normal field checks.") if complete else
                     ("info", "ok", "Some weather values are missing, so no farming note is available today."))

    notes.sort(key=lambda n: n[0] != "warning")
    return [{"level": level, "icon": icon, "text": text} for level, icon, text in notes[:MAX_NOTES]]
