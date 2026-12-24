import logging
import math
from datetime import date, datetime, timezone

import planetary_computer
import rasterio
from pystac_client import Client
from rasterio.warp import transform_bounds
from rasterio.windows import Window, from_bounds
from shapely.geometry import shape

from app.config import settings

logger = logging.getLogger(__name__)

REFLECTANCE_BANDS = ["B04", "B08", "B11"]
ALT_KEYS = {"B04": "red", "B08": "nir", "B11": "swir16", "SCL": "scl"}
GDAL_OPTIONS = dict(GDAL_HTTP_TIMEOUT=60, GDAL_HTTP_CONNECTTIMEOUT=10, GDAL_HTTP_MAX_RETRY=3,
                    GDAL_HTTP_RETRY_DELAY=2, GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR")


class NotCovered(Exception):
    """The scene has no pixels over the field."""


def search_images(boundary_geojson: dict, start: date) -> dict:
    """{picture date: [scenes]} from `start` until today.

    Cloudy scenes are included. Their cloud figure is for a 110 km tile and says little about
    one field, so the caller looks at the field itself.
    """
    catalog = Client.open(settings.STAC_API_URL, timeout=60)
    search = catalog.search(
        collections=[settings.SENTINEL_COLLECTION],
        intersects=boundary_geojson,
        datetime=f"{start:%Y-%m-%d}/{datetime.now(timezone.utc):%Y-%m-%d}",
    )
    by_date = {}
    for item in search.items():
        by_date.setdefault(item.datetime.date(), []).append(item)
    logger.info("Found %d picture dates since %s", len(by_date), start)
    return by_date


def reflectance_offset(item) -> float:
    """ESA adds 1000 to every reflectance value since processing baseline 04.00 (25 January 2022)."""
    baseline = item.properties.get("s2:processing_baseline")
    try:
        return 1000.0 if float(baseline) >= 4 else 0.0
    except (TypeError, ValueError):
        return 1000.0 if item.datetime.date() >= date(2022, 1, 25) else 0.0


def read_band(item, band: str, boundary_geojson: dict) -> tuple:
    """(values, transform, crs) for the pixels around the field only, not the whole tile."""
    with rasterio.Env(**GDAL_OPTIONS), rasterio.open(_href(item, band)) as src:
        left, bottom, right, top = transform_bounds("EPSG:4326", src.crs, *shape(boundary_geojson).bounds)
        pad = 100
        window = from_bounds(left - pad, bottom - pad, right + pad, top + pad, src.transform)
        # Keep to whole pixels inside the tile; otherwise the position of the values is wrong at its edge.
        col, row = max(0, math.floor(window.col_off)), max(0, math.floor(window.row_off))
        col_end = min(src.width, math.ceil(window.col_off + window.width))
        row_end = min(src.height, math.ceil(window.row_off + window.height))
        window = Window(col, row, max(0, col_end - col), max(0, row_end - row))
        if not window.width or not window.height:
            raise NotCovered(item.id)
        return src.read(1, window=window), src.window_transform(window), src.crs


def _href(item, band: str) -> str:
    assets = planetary_computer.sign(item).assets  # signed links expire, so sign just before reading
    for key in (band, ALT_KEYS[band]):
        if key in assets:
            return assets[key].href
    raise ValueError(f"Band {band} not found in scene")
