import json
import logging
import math
from pathlib import Path

import numpy as np
import rasterio
from pyproj import Transformer
from rasterio.features import geometry_mask
from rasterio.transform import from_origin
from rasterio.warp import Resampling, reproject
from shapely.geometry import box, mapping, shape
from shapely.ops import unary_union

from app.config import settings

logger = logging.getLogger(__name__)

SCL_EXCLUDE = {0, 1, 3, 8, 9, 10, 11}


def _reproject_boundary(boundary_geojson: dict, target_crs: str):
    poly = shape(boundary_geojson)
    transformer = Transformer.from_crs("EPSG:4326", target_crs, always_xy=True)
    from shapely.ops import transform
    return transform(transformer.transform, poly)


def field_grid(boundary_geojson: dict, crs) -> dict:
    """The 10 m pixels that cover the field. Sentinel-2 pixel edges fall on multiples of 10 m."""
    poly = _reproject_boundary(boundary_geojson, str(crs))
    left, bottom, right, top = poly.bounds
    left, top = math.floor(left / 10) * 10, math.ceil(top / 10) * 10
    size = (max(1, math.ceil((top - bottom) / 10)), max(1, math.ceil((right - left) / 10)))
    transform = from_origin(left, top, 10, 10)
    return {"crs": crs, "transform": transform, "shape": size,
            "inside": geometry_mask([mapping(poly)], out_shape=size, transform=transform, invert=True)}


def _onto_grid(band: tuple, grid: dict, resampling) -> np.ndarray:
    """Resample (values, transform, crs) to the field grid. 0 means no data."""
    values, transform, crs = band
    out = np.zeros(grid["shape"], dtype=np.float32)
    if values.size:
        reproject(source=values.astype(np.float32), destination=out, src_transform=transform, src_crs=crs,
                  dst_transform=grid["transform"], dst_crs=grid["crs"], src_nodata=0, dst_nodata=0,
                  resampling=resampling)
    return out


def clear_pixels(scl: tuple, grid: dict) -> tuple:
    """(mask of clear field pixels, clear share of the field, share of the field the picture covers)."""
    classes = _onto_grid(scl, grid, Resampling.nearest)
    inside = grid["inside"]
    total = int(inside.sum())
    clear = inside & ~np.isin(classes, list(SCL_EXCLUDE))
    if not total:
        return clear, 0.0, 0.0
    return clear, float(clear.sum() / total), float((inside & (classes != 0)).sum() / total)


def process_scene(bands: dict, clear: np.ndarray, grid: dict, offset: float) -> dict:
    """NDVI and NDWI for the clear field pixels. `offset` is taken off the raw values first."""
    red = _onto_grid(bands["B04"], grid, Resampling.nearest)
    nir = _onto_grid(bands["B08"], grid, Resampling.nearest)
    swir = _onto_grid(bands["B11"], grid, Resampling.bilinear)
    valid = clear & (red > 0) & (nir > 0) & (swir > 0)
    red, nir, swir = (np.clip(b - offset, 0, None) for b in (red, nir, swir))

    def index(a, b):
        total = a + b
        usable = valid & (total > 0)
        out = np.full(total.shape, np.nan, dtype=np.float32)
        out[usable] = (a[usable] - b[usable]) / total[usable]
        return out

    inside = int(grid["inside"].sum())
    return {
        "ndvi": index(nir, red),
        "ndwi": index(nir, swir),
        "valid_mask": valid,
        "valid_pixel_ratio": float(valid.sum() / inside) if inside else 0.0,
        "crs": str(grid["crs"]),
        "transform": grid["transform"],
    }


def save_index(values: np.ndarray, grid: dict, path) -> str:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".part")  # a crash never leaves a half-written picture behind
    height, width = values.shape
    with rasterio.open(part, "w", driver="GTiff", dtype="float32", width=width, height=height, count=1,
                       crs=grid["crs"], transform=grid["transform"], nodata=np.nan, compress="deflate") as dst:
        dst.write(values, 1)
    part.replace(path)
    return str(path)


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
