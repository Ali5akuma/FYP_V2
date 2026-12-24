"""Turns a field's position into province, city/district and nearest known place.

Uses OpenStreetMap's public Nominatim service, whose policy allows at most one
request per second for the whole app, requires results to be cached and requires
a visible credit (https://operations.osmfoundation.org/policies/nominatim/).
Boundaries do not change, so each position is looked up once and then stored.
"""
import json
import logging
import re
import time
from functools import lru_cache
from threading import Lock

import requests
from pyproj import Geod
from sqlalchemy.orm import Session

from app.config import settings
from app.models import PlaceLookup
from app.services.weather import field_point

logger = logging.getLogger(__name__)

# Most specific first.
SETTLEMENT_KEYS = ["residential", "neighbourhood", "hamlet", "village", "quarter", "suburb", "town"]
TEHSIL = re.compile(r"\b(tehsil|taluka|tahsil|subdivision)$", re.IGNORECASE)
MIN_INTERVAL_SECONDS = 1.1
MAX_WAIT_SECONDS = 15

_request_lock = Lock()
_last_request = 0.0


class PlaceUnavailable(Exception):
    """The place service could not be reached or sent an unusable reply."""


def get_field_place(db: Session, boundary_geojson: dict) -> dict:
    lat, lon = field_point(boundary_geojson)
    key = f"{lat:.3f},{lon:.3f}"
    saved = db.get(PlaceLookup, key)
    if saved:
        return json.loads(saved.place_json)
    if not settings.GEOCODER_URL:
        raise PlaceUnavailable("switched off")

    if not _request_lock.acquire(timeout=MAX_WAIT_SECONDS):
        raise PlaceUnavailable("busy")
    try:
        # Another request may have stored this position while we waited.
        db.expire_all()
        saved = db.get(PlaceLookup, key)
        if saved:
            return json.loads(saved.place_json)
        place = _look_up(lat, lon)
        db.add(PlaceLookup(position=key, place_json=json.dumps(place)))
        db.commit()
        return place
    finally:
        _request_lock.release()


def _look_up(lat: float, lon: float) -> dict:
    try:
        address = _reverse(lat, lon, zoom=18).get("address", {})
        names = _settlements(address)
        distance_km = None
        if address and not names:
            # Nothing at street level: ask for the nearest mapped settlement instead.
            nearby = _reverse(lat, lon, zoom=14)
            names = _settlements(nearby.get("address", {}))
            if names:
                metres = Geod(ellps="WGS84").inv(lon, lat, float(nearby["lon"]), float(nearby["lat"]))[2]
                distance_km = round(metres / 1000, 1)
        return _describe(address, names, distance_km)
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        logger.error("Place reply unusable: %s", type(exc).__name__)
        raise PlaceUnavailable("unexpected reply") from exc


def _reverse(lat: float, lon: float, zoom: int) -> dict:
    """One rate-limited request. Call only while holding _request_lock."""
    global _last_request
    time.sleep(max(0.0, _last_request + MIN_INTERVAL_SECONDS - time.monotonic()))
    params = {"format": "jsonv2", "lat": lat, "lon": lon, "zoom": zoom, "accept-language": "en"}
    try:
        resp = requests.get(settings.GEOCODER_URL, params=params, timeout=settings.GEOCODER_TIMEOUT_SECONDS,
                            headers={"User-Agent": settings.GEOCODER_USER_AGENT})
        resp.raise_for_status()
        reply = resp.json()
    except (requests.RequestException, ValueError) as exc:
        # Log the type only: the message contains the field's coordinates.
        logger.error("Place request failed: %s", type(exc).__name__)
        raise PlaceUnavailable("request failed") from exc
    finally:
        _last_request = time.monotonic()
    if "address" not in reply and reply.get("error") != "Unable to geocode":
        raise ValueError("no address")
    return reply


def _settlements(address: dict) -> list:
    """Up to two place names, most specific first."""
    return list(dict.fromkeys(address[k] for k in SETTLEMENT_KEYS if address.get(k)))[:2]


def _describe(address: dict, names: list, distance_km) -> dict:
    district = address.get("district") or address.get("county")
    subdistricts = [address.get(k) for k in ("city", "municipality", "subdistrict")]
    tehsil = next((v for v in subdistricts if v and TEHSIL.search(v)), None)
    # OpenStreetMap often files a tehsil under "city"; only a real city counts here.
    city = address.get("city")
    if city and TEHSIL.search(city):
        city = None

    if city and district and not district.lower().startswith(city.lower()):
        city_label = f"{city}, {district}"
    else:
        city_label = city or district
    return {
        "province": address.get("state") or address.get("region") or address.get("province"),
        "country": address.get("country"),
        "city": city_label,
        "nearest": names,
        "nearest_km": distance_km,
        "tehsil": tehsil,
    }


# --- Search by name -----------------------------------------------------------
# Photon allows search-as-you-type, which Nominatim's policy forbids.
PAKISTAN_BOX = "60.8,23.6,77.9,37.1"
SEARCH_RESULTS = 8
PLACE_KINDS = {"city": ("City", 12), "town": ("Town", 14), "village": ("Village", 15), "hamlet": ("Village", 15),
               "suburb": ("Area", 15), "neighbourhood": ("Area", 15), "quarter": ("Area", 15), "locality": ("Area", 15),
               "district": ("District", 10), "county": ("District", 10), "subdistrict": ("Tehsil", 11)}


def search_places(text: str, lat: float = None, lon: float = None) -> list:
    """Places in Pakistan matching a name, best first. A position makes nearby places rank higher."""
    if not settings.PLACE_SEARCH_URL:
        raise PlaceUnavailable("switched off")
    near = (round(lat, 1), round(lon, 1)) if lat is not None and lon is not None else None
    return list(_search(" ".join(text.lower().split()), near))


@lru_cache(maxsize=1000)  # failures raise, so only good replies are kept
def _search(text: str, near) -> tuple:
    # The box also covers parts of the neighbouring countries, so ask for more and keep Pakistan.
    params = {"q": text, "lang": "en", "limit": 30, "bbox": PAKISTAN_BOX, "osm_tag": "place"}
    if near:
        params.update(lat=near[0], lon=near[1], zoom=9, location_bias_scale=0.2)
    try:
        resp = requests.get(settings.PLACE_SEARCH_URL, params=params, timeout=settings.GEOCODER_TIMEOUT_SECONDS,
                            headers={"User-Agent": settings.GEOCODER_USER_AGENT})
        resp.raise_for_status()
        found = {}
        for feature in resp.json()["features"]:
            info = feature["properties"]
            if info.get("countrycode") != "PK" or not info.get("name") or info.get("osm_value") not in PLACE_KINDS:
                continue
            kind, zoom = PLACE_KINDS[info["osm_value"]]
            where = [v for v in (info.get("county"), info.get("state")) if v and v != info["name"]]
            place_lon, place_lat = feature["geometry"]["coordinates"]
            detail = " · ".join([kind, ", ".join(where)] if where else [kind])
            found.setdefault((info["name"], detail), {"name": info["name"], "detail": detail, "zoom": zoom,
                                                      "lat": float(place_lat), "lon": float(place_lon)})
        return tuple(found.values())[:SEARCH_RESULTS]
    except (requests.RequestException, KeyError, TypeError, ValueError, AttributeError) as exc:
        logger.error("Place search failed: %s", type(exc).__name__)
        raise PlaceUnavailable("search failed") from exc
