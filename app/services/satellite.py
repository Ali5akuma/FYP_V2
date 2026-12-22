import logging
from datetime import datetime, timedelta
from typing import Optional
from pathlib import Path

import numpy as np
import rasterio
from rasterio.windows import from_bounds
from rasterio.session import AWSSession
import planetary_computer
from pystac_client import Client
from shapely.geometry import shape, mapping
from pyproj import Transformer

from app.config import settings

logger = logging.getLogger(__name__)

REQUIRED_BANDS = ["B04", "B08", "B11", "SCL"]


def search_scenes(boundary_geojson: dict, days_back: int = None, max_cloud: int = None) -> list:
    days_back = days_back or settings.DEFAULT_SEARCH_DAYS
    max_cloud = max_cloud or settings.MAX_CLOUD_COVER

    end_date = datetime.utcnow()
    start_date = end_date - timedelta(days=min(days_back, settings.MAX_SEARCH_DAYS))

    catalog = Client.open(settings.STAC_API_URL)

    poly = shape(boundary_geojson)

    search = catalog.search(
        collections=[settings.SENTINEL_COLLECTION],
        intersects=mapping(poly),
        datetime=f"{start_date.strftime('%Y-%m-%d')}/{end_date.strftime('%Y-%m-%d')}",
        query={"eo:cloud_cover": {"lt": max_cloud}},
        sortby=[{"field": "datetime", "direction": "desc"}],
        max_items=10,
    )

    items = list(search.items())
    items.sort(key=lambda x: x.datetime, reverse=True)
    logger.info(f"Found {len(items)} scenes for boundary within {days_back} days, cloud < {max_cloud}%")
    return items


def download_bands(item, farm_id: int, boundary_geojson: dict = None) -> dict:
    signed_item = planetary_computer.sign(item)

    farm_dir = settings.RASTER_DIR / str(farm_id)
    farm_dir.mkdir(parents=True, exist_ok=True)

    scene_id = item.id
    band_paths = {}

    for band_name in REQUIRED_BANDS:
        asset_key = band_name
        if asset_key not in signed_item.assets:
            alt_keys = {
                "B04": "red", "B08": "nir", "B11": "swir16", "SCL": "SCL",
            }
            asset_key = alt_keys.get(band_name, band_name)

        if asset_key not in signed_item.assets:
            for k in signed_item.assets:
                if band_name.lower() in k.lower():
                    asset_key = k
                    break

        if asset_key not in signed_item.assets:
            raise ValueError(f"Band {band_name} not found in scene assets. Available: {list(signed_item.assets.keys())}")

        href = signed_item.assets[asset_key].href
        out_path = farm_dir / f"{scene_id}_{band_name}.tif"

        if out_path.exists():
            logger.info(f"Band {band_name} already downloaded: {out_path}")
            band_paths[band_name] = str(out_path)
            continue

        logger.info(f"Downloading {band_name}...")

        with rasterio.open(href) as src:
            if boundary_geojson:
                poly = shape(boundary_geojson)
                transformer = Transformer.from_crs("EPSG:4326", src.crs, always_xy=True)
                minx, miny, maxx, maxy = poly.bounds
                minx_t, miny_t = transformer.transform(minx, miny)
                maxx_t, maxy_t = transformer.transform(maxx, maxy)
                pad = 500
                window = from_bounds(
                    minx_t - pad, miny_t - pad, maxx_t + pad, maxy_t + pad,
                    src.transform,
                )
                data = src.read(window=window)
                transform = src.window_transform(window)
                profile = src.profile.copy()
                profile.update(
                    height=data.shape[1], width=data.shape[2],
                    transform=transform, driver="GTiff", compress="deflate",
                )
            else:
                data = src.read()
                profile = src.profile.copy()
                profile.update(driver="GTiff", compress="deflate")

        with rasterio.open(str(out_path), "w", **profile) as dst:
            dst.write(data)

        band_paths[band_name] = str(out_path)
        logger.info(f"Saved {band_name} to {out_path}")

    return band_paths
