"""A pretend satellite: small tiles on disk, read by the real download and processing code."""
from datetime import datetime, timedelta
from types import SimpleNamespace

import numpy as np
import rasterio
from rasterio.transform import from_origin

from app.services import geospatial, satellite

BOUNDARY = {"type": "Polygon", "coordinates": [[[72.050, 30.400], [72.056, 30.400], [72.056, 30.405],
                                                [72.050, 30.405], [72.050, 30.400]]]}  # about 32 ha
CRS = "EPSG:32643"


def day_ago(days):
    return (datetime.utcnow() - timedelta(days=days)).date()


class Sky:
    def __init__(self, monkeypatch, folder):
        self.folder, self.items, self.error, self.reads, self.broken = folder, [], None, 0, set()
        poly = geospatial._reproject_boundary(BOUNDARY, CRS)
        self.left, self.bottom, self.right, self.top = (round(v / 20) * 20 for v in poly.bounds)
        monkeypatch.setattr(satellite.planetary_computer, "sign", self._sign)
        monkeypatch.setattr(satellite, "search_images", self._search)

    def _sign(self, item):
        self.reads += 1
        if item.id in self.broken:
            raise ConnectionError("no answer from https://example.org/x.tif?sig=SECRET")
        return item

    def _search(self, boundary, start):
        if self.error:
            raise self.error
        found = {}
        for item in self.items:
            if item.datetime.date() >= start:
                found.setdefault(item.datetime.date(), []).append(item)
        return found

    def add(self, days_ago, cloudy=0.0, weak=0.0, tile="A", start_at=0.0, green=5000, baseline="05.11"):
        """A picture. `cloudy` and `weak` are shares of the field, from the west and from the east.

        `start_at` moves the tile's west edge into the field, as a share of its width.
        """
        when = datetime.combine(day_ago(days_ago), datetime.min.time()).replace(hour=5)
        name = f"S2_{when:%Y%m%d}_{tile}"
        width, margin = self.right - self.left, 600
        west = self.left + round(start_at * width / 20) * 20 if start_at else self.left - margin
        rows, cols = (self.top - self.bottom + 2 * margin) // 10, (self.right + margin - west) // 10
        x = west + 10 * np.arange(cols) + 5
        nir = np.where(x > self.right - weak * width, green * 0.45, green)
        offset = 1000 if float(baseline) >= 4 else 0
        values = {"B04": np.full(cols, green / 3), "B08": nir, "B11": np.full(cols, green / 1.5),
                  "SCL": np.where(x < self.left + cloudy * width, 9, 4)}
        assets = {}
        for band, line in values.items():
            size = 20 if band in ("B11", "SCL") else 10
            data = np.tile(line + (0 if band == "SCL" else offset), (rows, 1))[::size // 10, ::size // 10]
            path = self.folder / f"{name}_{band}.tif"
            with rasterio.open(path, "w", driver="GTiff", width=data.shape[1], height=data.shape[0], count=1,
                               dtype="uint16", crs=CRS, transform=from_origin(west, self.top + margin, size, size)) as f:
                f.write(data.round().astype("uint16"), 1)
            assets[band] = SimpleNamespace(href=str(path))
        item = SimpleNamespace(id=name, datetime=when, assets=assets,
                               properties={"s2:processing_baseline": baseline, "eo:cloud_cover": 50.0})
        self.items.append(item)
        return item
