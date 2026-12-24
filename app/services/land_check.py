"""Checks whether a drawn boundary is farmland, before crop results are shown for it.

Two independent 10 m land-cover maps are read for the boundary: ESA WorldCover
and Impact Observatory / Esri annual land cover. Both are CC BY 4.0, so pages
that show the result must credit them.

This says whether land is used for crops. It cannot say which crop is growing.
"""
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from threading import Lock

import planetary_computer
import rasterio
from pystac_client import Client
from rasterio.mask import mask as rio_mask
from rasterio.warp import transform_geom
from sqlalchemy.orm import Session

from app.config import settings
from app.models import Farm, LandCheck

logger = logging.getLogger(__name__)

CROP, GRASS, TREES, BUILT, BARE = "cropland", "grass or scrub", "trees", "buildings or roads", "bare ground"
WATER, SNOW, FLOODED = "water or wetland", "snow or ice", "flooded plants"

MAPS = {
    "esa-worldcover": {
        "asset": "map",
        "classes": {10: TREES, 20: GRASS, 30: GRASS, 40: CROP, 50: BUILT, 60: BARE, 70: SNOW,
                    80: WATER, 90: WATER, 95: TREES, 100: GRASS},
    },
    "io-lulc-annual-v02": {
        "asset": "data",
        "classes": {1: WATER, 2: TREES, 4: FLOODED, 5: CROP, 7: BUILT, 8: BARE, 9: SNOW, 11: GRASS},
    },
}

# Shares of the boundary mapped as cropland.
FARMLAND_SHARE = 0.60    # at least one map must reach this...
FARMLAND_MIN_SHARE = 0.30  # ...and no map may fall below this
NOT_FARMLAND_SHARE = 0.25  # every map is below this

_lock = Lock()


class LandCheckUnavailable(Exception):
    """Neither land-cover map could be read."""


def saved_check(db: Session, farm: Farm):
    return db.get(LandCheck, farm.id)


def get_check(db: Session, farm: Farm):
    """The farm's stored check, made on first use. None when maps are unavailable."""
    saved = saved_check(db, farm)
    if saved or not settings.LAND_CHECK_ENABLED:
        return saved
    farm_id, boundary, crop_type = farm.id, farm.boundary_geojson, farm.crop_type
    with _lock:
        db.expire_all()
        saved = db.get(LandCheck, farm_id)
        if saved:
            return saved
        try:
            result = assess(json.loads(boundary), crop_type)
        except LandCheckUnavailable:
            return None
        if not db.query(Farm.id).filter_by(id=farm_id, boundary_geojson=boundary).first():
            return None  # the field was deleted meanwhile
        saved = LandCheck(farm_id=farm_id, verdict=result["verdict"], crop_share=result["crop_share"],
                          detail_json=json.dumps(result), confirmed=False)
        db.add(saved)
        db.commit()
        return saved


def assess(boundary: dict, crop_type: str = "") -> dict:
    per_map = {}
    with ThreadPoolExecutor(max_workers=len(MAPS)) as pool:  # read the maps side by side
        jobs = {collection: pool.submit(_read_shares, collection, boundary) for collection in MAPS}
    for collection, job in jobs.items():
        try:
            year, shares = job.result()
        except Exception as exc:  # network, STAC and raster errors share no base class
            logger.error("Land map %s failed: %s", collection, type(exc).__name__)
            continue
        if shares:
            per_map[collection] = (year, shares)
    if not per_map:
        raise LandCheckUnavailable("no land map could be read")

    # Rice paddies are often mapped as flooded plants.
    crop_classes = {CROP, FLOODED} if crop_type.lower() == "rice" else {CROP}
    crop_shares = [sum(shares.get(c, 0) for c in crop_classes) for _, shares in per_map.values()]
    if max(crop_shares) >= FARMLAND_SHARE and min(crop_shares) >= FARMLAND_MIN_SHARE:
        verdict = "farmland"
    elif max(crop_shares) < NOT_FARMLAND_SHARE:
        verdict = "not_farmland"
    else:
        verdict = "mixed"

    average = {}
    for _, shares in per_map.values():
        for name, share in shares.items():
            average[name] = average.get(name, 0) + share / len(per_map)
    cover = [{"name": name, "percent": round(share * 100)}
             for name, share in sorted(average.items(), key=lambda item: -item[1]) if share >= 0.05]
    return {
        "verdict": verdict,
        "crop_share": sum(crop_shares) / len(crop_shares),
        "cover": cover[:4],
        "years": sorted({year for year, _ in per_map.values()}),
    }


def _read_shares(collection: str, boundary: dict) -> tuple:
    """(year, {plain land type: share of the boundary}) from the newest map."""
    spec = MAPS[collection]
    catalog = Client.open(settings.STAC_API_URL, timeout=settings.LAND_CHECK_TIMEOUT_SECONDS)
    items = list(catalog.search(collections=[collection], intersects=boundary).items())
    if not items:
        return None, {}

    def year_of(item):
        return int((item.properties.get("start_datetime") or item.datetime.isoformat())[:4])

    newest = max(year_of(i) for i in items)
    counts = {}
    with rasterio.Env(GDAL_HTTP_TIMEOUT=int(settings.LAND_CHECK_TIMEOUT_SECONDS), GDAL_HTTP_CONNECTTIMEOUT=5,
                      GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"):
        for item in (i for i in items if year_of(i) == newest):  # a field can cross map tiles
            href = planetary_computer.sign(item).assets[spec["asset"]].href
            with rasterio.open(href) as src:
                shape_in_map = transform_geom("EPSG:4326", src.crs, boundary)
                try:
                    data, _ = rio_mask(src, [shape_in_map], crop=True, filled=True, nodata=0, indexes=[1])
                except ValueError:  # the tile only touches the field's edge
                    continue
            for code, name in spec["classes"].items():
                pixels = int((data == code).sum())
                if pixels:
                    counts[name] = counts.get(name, 0) + pixels
    total = sum(counts.values())
    return newest, {name: n / total for name, n in counts.items()} if total else {}


def describe(check) -> dict:
    """Plain-language wording for the land check notice."""
    if check is None:
        return {"level": "unknown", "title": "We could not check the land type right now",
                "text": "You can still run the analysis, but make sure the boundary covers a crop field. "
                        "Reload this page later to check again.", "cover": [], "years": [], "blocked": False}
    detail = json.loads(check.detail_json)
    percent = round(check.crop_share * 100)
    main = detail["cover"][0]["name"] if detail["cover"] else "other land"
    if check.verdict == "farmland":
        title = "This looks like farmland"
        text = f"About {percent}% of this area is mapped as cropland."
    elif check.verdict == "mixed":
        title = "Only part of this area looks like farmland"
        text = (f"About {percent}% is mapped as cropland. Trees, buildings or grass inside the boundary can "
                "make crop results misleading. For better results, draw the boundary around the crop only.")
    elif check.confirmed:
        title = "You confirmed this is a field, but maps show other land"
        text = (f"Maps show mostly {main} here, with about {percent}% cropland. "
                "If there is no crop, the health results below do not mean anything.")
    else:
        title = "This does not look like a crop field"
        text = (f"Maps show mostly {main} here, with about {percent}% cropland. Crop health results would not "
                "mean much here. The maps can miss new fields and orchards.")
    return {"level": check.verdict, "title": title, "text": text, "cover": detail["cover"], "years": detail["years"],
            "blocked": check.verdict == "not_farmland" and not check.confirmed}
