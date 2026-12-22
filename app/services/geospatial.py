import json
import logging
from pathlib import Path
from typing import Optional

import numpy as np
import rasterio
from rasterio.warp import reproject, Resampling, calculate_default_transform
from rasterio.mask import mask as rio_mask
from rasterio.transform import from_bounds
from shapely.geometry import shape, box, mapping
from shapely.ops import unary_union
import geopandas as gpd
from pyproj import Transformer

from app.config import settings

logger = logging.getLogger(__name__)

SCL_EXCLUDE = {0, 1, 3, 8, 9, 10, 11}


def _reproject_boundary(boundary_geojson: dict, target_crs: str):
    poly = shape(boundary_geojson)
    transformer = Transformer.from_crs("EPSG:4326", target_crs, always_xy=True)
    from shapely.ops import transform
    return transform(transformer.transform, poly)


def _read_band(path: str):
    with rasterio.open(path) as src:
        data = src.read(1).astype(np.float32)
        return data, src.profile, src.transform, src.crs, src.bounds


def _resample_to_10m(band_path: str, ref_profile: dict, ref_transform, ref_crs) -> np.ndarray:
    with rasterio.open(band_path) as src:
        dst_data = np.empty((ref_profile["height"], ref_profile["width"]), dtype=np.float32)

        is_scl = "SCL" in str(band_path)
        resampling = Resampling.nearest if is_scl else Resampling.bilinear

        reproject(
            source=rasterio.band(src, 1),
            destination=dst_data,
            src_transform=src.transform,
            src_crs=src.crs,
            dst_transform=ref_transform,
            dst_crs=ref_crs,
            resampling=resampling,
        )
    return dst_data


def _build_cloud_mask(scl: np.ndarray) -> np.ndarray:
    mask = np.zeros(scl.shape, dtype=bool)
    for val in SCL_EXCLUDE:
        mask |= (scl == val)
    return mask


def process_scene(band_paths: dict, boundary_geojson: dict, farm_id: int) -> dict:
    b04_data, b04_profile, b04_transform, scene_crs, b04_bounds = _read_band(band_paths["B04"])
    b08_data, _, _, _, _ = _read_band(band_paths["B08"])

    ref_profile = b04_profile.copy()
    ref_transform = b04_transform

    b11_resampled = _resample_to_10m(band_paths["B11"], ref_profile, ref_transform, scene_crs)
    scl_resampled = _resample_to_10m(band_paths["SCL"], ref_profile, ref_transform, scene_crs)

    boundary_utm = _reproject_boundary(boundary_geojson, str(scene_crs))

    clip_profile = ref_profile.copy()
    clip_transform = ref_transform

    boundary_geom = [mapping(boundary_utm)]

    stacked = np.stack([b04_data, b08_data, b11_resampled, scl_resampled])
    temp_profile = ref_profile.copy()
    temp_profile.update(count=4, dtype="float32")

    import tempfile, os
    temp_path = os.path.join(settings.RASTER_DIR, str(farm_id), "_temp_stack.tif")
    with rasterio.open(temp_path, "w", **temp_profile) as dst:
        dst.write(stacked)

    with rasterio.open(temp_path) as src:
        clipped, clip_transform = rio_mask(src, boundary_geom, crop=True, filled=True, nodata=0)

    os.remove(temp_path)

    b04_clip = clipped[0]
    b08_clip = clipped[1]
    b11_clip = clipped[2]
    scl_clip = clipped[3]

    cloud_mask = _build_cloud_mask(scl_clip)
    valid_mask = ~cloud_mask & (b04_clip != 0) & (b08_clip != 0)

    total_pixels = np.sum(b04_clip != 0)
    valid_pixels = np.sum(valid_mask)
    valid_pixel_ratio = float(valid_pixels / total_pixels) if total_pixels > 0 else 0.0

    denom_ndvi = b08_clip + b04_clip
    ndvi = np.where((valid_mask) & (denom_ndvi != 0), (b08_clip - b04_clip) / denom_ndvi, np.nan)
    ndvi = np.clip(ndvi, -1, 1)

    denom_ndwi = b08_clip + b11_clip
    ndwi = np.where((valid_mask) & (denom_ndwi != 0), (b08_clip - b11_clip) / denom_ndwi, np.nan)
    ndwi = np.clip(ndwi, -1, 1)

    out_dir = settings.RASTER_DIR / str(farm_id)
    clip_h, clip_w = ndvi.shape
    out_profile = {
        "driver": "GTiff",
        "dtype": "float32",
        "width": clip_w,
        "height": clip_h,
        "count": 1,
        "crs": scene_crs,
        "transform": clip_transform,
        "nodata": np.nan,
        "compress": "deflate",
    }

    ndvi_path = str(out_dir / "ndvi_latest.tif")
    with rasterio.open(ndvi_path, "w", **out_profile) as dst:
        dst.write(ndvi[np.newaxis, :, :])

    ndwi_path = str(out_dir / "ndwi_latest.tif")
    with rasterio.open(ndwi_path, "w", **out_profile) as dst:
        dst.write(ndwi[np.newaxis, :, :])

    return {
        "ndvi": ndvi,
        "ndwi": ndwi,
        "valid_mask": valid_mask,
        "valid_pixel_ratio": valid_pixel_ratio,
        "ndvi_path": ndvi_path,
        "ndwi_path": ndwi_path,
        "crs": str(scene_crs),
        "transform": clip_transform,
    }


def generate_zones(boundary_geojson: dict, scene_crs: str, cell_size_m: float = None) -> list:
    cell_size_m = cell_size_m or settings.ZONE_CELL_SIZE_M
    min_area_ha = settings.MIN_ZONE_AREA_HA

    boundary_4326 = shape(boundary_geojson)
    transformer_to_utm = Transformer.from_crs("EPSG:4326", scene_crs, always_xy=True)
    transformer_to_4326 = Transformer.from_crs(scene_crs, "EPSG:4326", always_xy=True)
    from shapely.ops import transform
    boundary_utm = transform(transformer_to_utm.transform, boundary_4326)

    minx, miny, maxx, maxy = boundary_utm.bounds
    grid_cells = []
    x = minx
    while x < maxx:
        y = miny
        while y < maxy:
            cell = box(x, y, x + cell_size_m, y + cell_size_m)
            intersection = boundary_utm.intersection(cell)
            if not intersection.is_empty and intersection.area > 0:
                grid_cells.append(intersection)
            y += cell_size_m
        x += cell_size_m

    if not grid_cells:
        grid_cells = [boundary_utm]

    min_area_m2 = min_area_ha * 10000.0
    merged = []
    slivers = []
    for cell in grid_cells:
        if cell.area < min_area_m2:
            slivers.append(cell)
        else:
            merged.append(cell)

    for sliver in slivers:
        if not merged:
            merged.append(sliver)
            continue
        best_idx = 0
        best_length = 0
        for i, m in enumerate(merged):
            shared = sliver.intersection(m.boundary).length
            if shared > best_length:
                best_length = shared
                best_idx = i
        merged[best_idx] = unary_union([merged[best_idx], sliver])

    zones = []
    for i, geom in enumerate(merged):
        geom_4326 = transform(transformer_to_4326.transform, geom)
        area_ha = geom.area / 10000.0
        zones.append({
            "code": f"Z{i+1:03d}",
            "geometry_geojson": json.dumps(mapping(geom_4326)),
            "area_ha": area_ha,
        })

    return zones


def compute_zone_stats(ndvi: np.ndarray, ndwi: np.ndarray, valid_mask: np.ndarray,
                       zone_geojson: dict, scene_crs: str, transform) -> dict:
    zone_poly_4326 = shape(json.loads(zone_geojson) if isinstance(zone_geojson, str) else zone_geojson)

    transformer = Transformer.from_crs("EPSG:4326", scene_crs, always_xy=True)
    from shapely.ops import transform as stransform
    zone_utm = stransform(transformer.transform, zone_poly_4326)

    from rasterio.features import geometry_mask
    zone_mask = ~geometry_mask([mapping(zone_utm)], out_shape=ndvi.shape, transform=transform)
    combined_mask = zone_mask & valid_mask

    pixel_count = np.sum(zone_mask)
    valid_count = np.sum(combined_mask)
    vpr = float(valid_count / pixel_count) if pixel_count > 0 else 0.0

    stats = {}
    for name, arr in [("NDVI", ndvi), ("NDWI", ndwi)]:
        vals = arr[combined_mask]
        vals = vals[~np.isnan(vals)]
        if len(vals) == 0:
            stats[name] = {"mean": None, "median": None, "std": None, "min": None, "max": None, "valid_pixel_ratio": 0.0}
        else:
            stats[name] = {
                "mean": float(np.mean(vals)),
                "median": float(np.median(vals)),
                "std": float(np.std(vals)),
                "min": float(np.min(vals)),
                "max": float(np.max(vals)),
                "valid_pixel_ratio": vpr,
            }
    return stats
