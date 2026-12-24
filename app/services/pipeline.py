"""Analyses satellite pictures of a field. Shared by the button, the backfill and the daily check.

Each field and picture date has one FieldImage row, so a date is never analysed twice.
"""
import json
import logging
import re
import shutil
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from threading import Lock

import numpy as np
from sqlalchemy import false, literal, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from app.config import settings
from app.models import (Acquisition, Alert, Farm, FieldImage, FieldSchedule, FieldVisit, LandCheck, Observation,
                        StressResult, Zone, ZoneStat)
from app.services import geospatial, satellite, stress

logger = logging.getLogger(__name__)
INDICES = ["NDVI", "NDWI"]

_slot = Lock()  # one picture at a time: the server is small and SQLite allows one writer


class Busy(Exception):
    """Another picture is still being analysed."""


class FieldGone(Exception):
    """The field was deleted while it was being checked."""


class SearchFailed(Exception):
    """The satellite catalogue could not be searched."""


class _Skip(Exception):
    def __init__(self, reason, clear_ratio):
        super().__init__(reason)
        self.reason, self.clear_ratio = reason, clear_ratio


@contextmanager
def _one_at_a_time(timeout: float):
    if not _slot.acquire(timeout=timeout):
        raise Busy
    try:
        yield
    finally:
        _slot.release()


def explain(exc: Exception) -> str:
    """Short error text for the log, without the access signature in satellite links."""
    text = re.sub(r"\?\S+", "?...", str(exc))
    return f"{type(exc).__name__}: {text[:300]}"


def get_schedule(db: Session, farm: Farm) -> FieldSchedule:
    if not farm.schedule:
        # Taken from the farms table, so a field deleted at this moment leaves nothing behind.
        found = select(Farm.id, false(), literal(0)).where(Farm.id == farm.id)
        db.execute(insert(FieldSchedule).from_select(["farm_id", "on_hold", "attempts"], found).on_conflict_do_nothing())
        db.commit()
        db.refresh(farm)
    return farm.schedule


def planted_on(farm: Farm):
    try:
        return date.fromisoformat(farm.planting_date.strip()[:10])
    except ValueError:
        return None


def before_planting(farm: Farm, day: date) -> bool:
    planted = planted_on(farm)
    return bool(planted and day < planted)


def search(farm: Farm, start: date) -> dict:
    try:
        return satellite.search_images(json.loads(farm.boundary_geojson), start)
    except Exception as exc:  # network and STAC errors share no base class
        logger.error("Picture search failed for field %s: %s", farm.id, explain(exc))
        raise SearchFailed from exc


def newest_result(db: Session, farm: Farm, wait: float = 90):
    """For the button: (newest usable picture or None, whether it was analysed just now)."""
    now = datetime.utcnow()
    by_date = search(farm, (now - timedelta(days=settings.DEFAULT_SEARCH_DAYS)).date())
    source = "manual" if get_schedule(db, farm).backfilled_at else "backfill"  # a backfill never sends alerts
    for day in sorted(by_date, reverse=True):
        row, ran = analyse_date(db, farm, day, by_date[day], source, force=True, wait=wait)
        if row.status == "DONE" or ran and row.status in ("FAILED", "GAVE_UP"):
            return row, ran
    return None, False


def _is_due(row: FieldImage, ids: list, now: datetime, force: bool) -> bool:
    if row.status == "DONE":
        return False
    if set(ids) - set(row.scene_ids.split()):  # another picture of the same day was published later
        return True
    if row.status == "SKIPPED":
        return False
    if row.status == "GAVE_UP":
        return force
    return force or row.next_try_at is None or row.next_try_at <= now


def analyse_date(db: Session, farm: Farm, day: date, items: list, source: str, force: bool = False,
                 wait: float = -1) -> tuple:
    """Analyse one picture date if it still needs it. Returns (its row, whether it ran now).

    Problems with the picture are recorded on the row and never raised.
    """
    farm_id, ids = farm.id, sorted(item.id for item in items)
    with _one_at_a_time(wait):
        if not db.query(Farm.id).filter_by(id=farm_id).first():
            raise FieldGone
        row = db.query(FieldImage).filter_by(farm_id=farm_id, image_date=day).populate_existing().first()
        if row is None:
            row = FieldImage(farm_id=farm_id, image_date=day, source=source, scene_ids="", attempts=0)
            db.add(row)
        elif not _is_due(row, ids, datetime.utcnow(), force):
            return row, False
        if set(ids) - set(row.scene_ids.split()):
            row.attempts = 0
        # Counted before the work starts, so a picture that crashes the server is not tried forever.
        row.status, row.reason, row.next_try_at = "RUNNING", None, None
        row.attempts += 1
        row.scene_ids = " ".join(ids)
        db.commit()
        try:
            _store(db, farm, row, _measure(farm, day, items))
        except _Skip as skip:
            db.rollback()
            row.status, row.reason, row.clear_ratio = "SKIPPED", skip.reason, skip.clear_ratio
            logger.info("Field %s, %s skipped: %s", farm_id, day, skip.reason)
        except Exception as exc:  # network, raster and database errors share no base class
            db.rollback()
            logger.error("Field %s, %s failed (attempt %s): %s", farm_id, day, row.attempts, explain(exc))
            mark_failed(row, "The picture could not be downloaded or read.")
        else:
            logger.info("Field %s, %s analysed", farm_id, day)
        db.commit()
        return row, True


def delete_field(db: Session, farm: Farm, wait: float = 90) -> None:
    """Remove a field and everything stored about it. There is no way back.

    SQLite gives the number of a deleted field to a new one, so nothing may be left behind.
    """
    with _one_at_a_time(wait):  # not while one of its pictures is being analysed
        farm_id = farm.id
        observations = select(Observation.id).where(Observation.farm_id == farm_id)
        for table in (StressResult, ZoneStat):
            db.query(table).filter(table.observation_id.in_(observations)).delete(synchronize_session=False)
        for table in (Alert, FieldVisit, FieldImage, FieldSchedule, LandCheck, Observation, Acquisition, Zone):
            db.query(table).filter(table.farm_id == farm_id).delete(synchronize_session=False)
        db.query(Farm).filter(Farm.id == farm_id).delete(synchronize_session=False)
        db.commit()
        shutil.rmtree(settings.RASTER_DIR / str(farm_id), ignore_errors=True)
    logger.info("Field %s deleted", farm_id)


def mark_failed(row, reason: str) -> None:
    """Plan the next try of a picture or an alert, or give up after the last one."""
    row.reason = reason
    if row.attempts > len(settings.RETRY_HOURS):
        row.status, row.next_try_at = "GAVE_UP", None
    else:
        row.status = "FAILED"
        row.next_try_at = datetime.utcnow() + timedelta(hours=settings.RETRY_HOURS[row.attempts - 1])


def _only(share: float) -> str:
    return f"only {int(share * 100)}%" if share >= 0.01 else "none"


def _measure(farm: Farm, day: date, items: list) -> dict:
    boundary = json.loads(farm.boundary_geojson)
    views, error = [], None
    for item in sorted(items, key=lambda i: i.id):  # neighbouring tiles can show the same field
        try:
            scl = satellite.read_band(item, "SCL", boundary)
            grid = geospatial.field_grid(boundary, scl[2])
            clear, ratio, covered = geospatial.clear_pixels(scl, grid)
        except satellite.NotCovered:
            continue
        except Exception as exc:
            logger.warning("Scene %s could not be read: %s", item.id, explain(exc))
            error = exc
            continue
        views.append((ratio, covered, item, grid, clear))

    best = max(views, key=lambda view: view[0], default=None)
    if best is None or best[0] < settings.MIN_CLEAR_RATIO:
        if error:
            raise error  # the scene we could not read may be the clear one
        ratio, covered = best[:2] if best else (0.0, 0.0)
        if covered < settings.MIN_CLEAR_RATIO:
            raise _Skip(f"The picture covers {_only(covered)} of the field.", ratio)
        raise _Skip(f"Clouds, shadow or snow: {_only(ratio)} of the field was clear.", ratio)

    ratio, _, item, grid, clear = best
    # Tiles from one pass show the same sky. If one of them reports cloud, it is usually haze.
    for other_ratio, covered, other, *_ in views:
        same_pass = abs((other.datetime - item.datetime).total_seconds()) < 600
        if same_pass and covered >= 0.5 and other_ratio / covered < settings.MIN_CLEAR_RATIO:
            raise _Skip("Haze or thin cloud: two maps of this picture disagree on how clear the field was.", other_ratio)

    bands = {band: satellite.read_band(item, band, boundary) for band in satellite.REFLECTANCE_BANDS}
    result = geospatial.process_scene(bands, clear, grid, satellite.reflectance_offset(item))
    folder = settings.RASTER_DIR / str(farm.id)
    for name in ("ndvi", "ndwi"):
        result[name + "_path"] = geospatial.save_index(result[name], grid, folder / f"{name}_{day}.tif")
    return dict(result, item=item, clear_ratio=ratio)


def _store(db: Session, farm: Farm, row: FieldImage, result: dict) -> None:
    """Save one analysed picture. The caller commits, so it is stored completely or not at all."""
    item = result["item"]
    zones = db.query(Zone).filter(Zone.farm_id == farm.id).all()
    if not zones:
        zones = [Zone(farm_id=farm.id, **zone)
                 for zone in geospatial.generate_zones(json.loads(farm.boundary_geojson), result["crs"])]
        db.add_all(zones)

    acq = Acquisition(
        farm_id=farm.id, scene_id=item.id, acquisition_date=item.datetime.replace(tzinfo=None),
        cloud_cover=item.properties.get("eo:cloud_cover"), status="COMPLETED",
        outcome=f"Processed {len(zones)} zones, valid pixel ratio: {result['valid_pixel_ratio']:.2%}",
    )
    db.add(acq)
    db.flush()
    obs = Observation(farm_id=farm.id, acquisition_id=acq.id, ndvi_raster_path=result["ndvi_path"],
                      ndwi_raster_path=result["ndwi_path"], valid_pixel_ratio=result["valid_pixel_ratio"])
    db.add(obs)
    db.flush()
    for zone in zones:
        stats = geospatial.compute_zone_stats(result["ndvi"], result["ndwi"], result["valid_mask"],
                                              zone.geometry_geojson, result["crs"], result["transform"])
        db.add_all(ZoneStat(zone_id=zone.id, observation_id=obs.id, index_type=index, **stats[index])
                   for index in INDICES)
    row.status, row.reason, row.clear_ratio, row.observation_id = "DONE", None, result["clear_ratio"], obs.id
    db.flush()
    _score_from(db, farm, row.image_date)


def _score_from(db: Session, farm: Farm, start: date) -> None:
    """Judge stress on every stored picture from `start` on, each against earlier pictures only.

    Usually that is just the new picture. A late one also changes the history of those after it.
    Pictures from before planting show the previous crop: they are compared within the field
    only, and stay out of the history.
    """
    images = (db.query(FieldImage).filter_by(farm_id=farm.id, status="DONE").order_by(FieldImage.image_date).all())
    means = {image.observation_id: {} for image in images}
    rows = (db.query(ZoneStat.observation_id, ZoneStat.zone_id, ZoneStat.index_type, ZoneStat.mean)
            .join(FieldImage, FieldImage.observation_id == ZoneStat.observation_id)
            .filter(FieldImage.farm_id == farm.id, FieldImage.status == "DONE"))
    for obs_id, zone_id, index, mean in rows:
        means[obs_id].setdefault(zone_id, {})[index] = mean
    areas = dict(db.query(Zone.id, Zone.area_ha).filter(Zone.farm_id == farm.id))

    history = {zone_id: {index: [] for index in INDICES} for zone_id in areas}
    for image in images:
        current, previous_crop = means[image.observation_id], before_planting(farm, image.image_date)
        if image.image_date >= start:
            _score(db, image, current, {} if previous_crop else history, areas)
        if not previous_crop:
            for zone_id, values in current.items():
                for index, mean in values.items():
                    if mean is not None:
                        history[zone_id][index].append(mean)


def _score(db: Session, image: FieldImage, current: dict, history: dict, areas: dict) -> None:
    medians = {}
    for index in INDICES:
        values = [zone[index] for zone in current.values() if zone.get(index) is not None]
        medians[index] = float(np.median(values)) if values else None
    db.query(StressResult).filter(StressResult.observation_id == image.observation_id).delete(
        synchronize_session=False)
    seen = stressed = 0.0
    for zone_id, values in current.items():
        results = stress.evaluate_zone(values, medians, history.get(zone_id, {}))
        db.add_all(StressResult(zone_id=zone_id, observation_id=image.observation_id,
                                method="RULE_BASED_FALLBACK", **result) for result in results)
        levels = {result["severity"] for result in results}
        if levels != {"UNDETERMINED"}:
            seen += areas[zone_id]
            if levels & {"MODERATE", "HIGH"}:
                stressed += areas[zone_id]
    image.stressed_share = stressed / seen if seen else None
