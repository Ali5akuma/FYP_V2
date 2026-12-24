import json
import logging
from threading import Lock

_analysis_slot = Lock()
from datetime import datetime

import numpy as np
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User, Farm, Zone, Acquisition, Observation, ZoneStat, StressResult
from app.auth import get_current_user
from app.services import satellite, geospatial, stress, land_check

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/analysis", tags=["analysis"])
templates = Jinja2Templates(directory="app/templates")


@router.post("/{farm_id}/run")
def run_analysis(
    farm_id: int, confirm_field: bool = Form(False),
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    if not _analysis_slot.acquire(blocking=False):
        raise HTTPException(429, "An analysis is already running. Please retry shortly.")
    try:
        return _process_farm(farm_id, user, db, confirm_field)
    finally:
        _analysis_slot.release()


def _process_farm(farm_id, user, db, confirm_field=False):
    farm = db.query(Farm).filter(Farm.id == farm_id, Farm.user_id == user.id).first()
    if not farm:
        raise HTTPException(404, "Farm not found")

    # Crop indices mean nothing on a lawn or a rooftop, so stop unless the farmer insists.
    land = land_check.get_check(db, farm)
    if land and land.verdict == "not_farmland" and not land.confirmed:
        if not confirm_field:
            return RedirectResponse(f"/farms/{farm.id}?land=stopped", status_code=303)
        land.confirmed = True
        db.commit()

    boundary = json.loads(farm.boundary_geojson)

    try:
        scenes = satellite.search_scenes(boundary)
    except Exception as e:
        logger.error(f"Scene search failed")
        acq = Acquisition(farm_id=farm.id, scene_id="SEARCH_FAILED", status="FAILED", outcome=type(e).__name__)
        db.add(acq)
        db.commit()
        raise HTTPException(502, f"Satellite scene search failed")

    if not scenes:
        acq = Acquisition(farm_id=farm.id, scene_id="NO_SCENES", status="FAILED", outcome="No suitable scenes found")
        db.add(acq)
        db.commit()
        raise HTTPException(404, "No suitable Sentinel-2 scenes found for this boundary and time window")

    best = scenes[0]
    acq = Acquisition(
        farm_id=farm.id,
        scene_id=best.id,
        acquisition_date=best.datetime,
        cloud_cover=best.properties.get("eo:cloud_cover"),
        status="DOWNLOADING",
    )
    db.add(acq)
    db.commit()
    db.refresh(acq)

    try:
        band_paths = satellite.download_bands(best, farm.id, boundary_geojson=boundary)
    except Exception as e:
        acq.status = "FAILED"
        acq.outcome = f"Download failed"
        db.commit()
        logger.error(f"Download failed: {type(e).__name__}")
        raise HTTPException(502, f"Band download failed")

    acq.status = "PROCESSING"
    db.commit()

    try:
        result = geospatial.process_scene(band_paths, boundary, farm.id)
    except Exception as e:
        acq.status = "FAILED"
        acq.outcome = f"Processing failed"
        db.commit()
        logger.error(f"Processing failed: {type(e).__name__}")
        raise HTTPException(500, f"Geospatial processing failed")

    obs = Observation(
        farm_id=farm.id,
        acquisition_id=acq.id,
        ndvi_raster_path=result["ndvi_path"],
        ndwi_raster_path=result["ndwi_path"],
        valid_pixel_ratio=result["valid_pixel_ratio"],
    )
    db.add(obs)
    db.commit()
    db.refresh(obs)

    zones_data = geospatial.generate_zones(boundary, result["crs"])
    db_zones = db.query(Zone).filter(Zone.farm_id == farm.id).all()

    if not db_zones:
        for zd in zones_data:
            z = Zone(farm_id=farm.id, code=zd["code"], geometry_geojson=zd["geometry_geojson"], area_ha=zd["area_ha"])
            db.add(z)
        db.commit()
        db_zones = db.query(Zone).filter(Zone.farm_id == farm.id).all()

    all_stats = {}
    for zone in db_zones:
        zone_stats = geospatial.compute_zone_stats(
            result["ndvi"], result["ndwi"], result["valid_mask"],
            zone.geometry_geojson, result["crs"], result["transform"],
        )
        all_stats[zone.id] = zone_stats

        for idx_type in ["NDVI", "NDWI"]:
            s = zone_stats[idx_type]
            zs = ZoneStat(
                zone_id=zone.id, observation_id=obs.id, index_type=idx_type,
                mean=s["mean"], median=s["median"], std=s["std"],
                min=s["min"], max=s["max"], valid_pixel_ratio=s["valid_pixel_ratio"],
            )
            db.add(zs)

    db.commit()

    field_medians = {}
    for idx_type in ["NDVI", "NDWI"]:
        means = [all_stats[zid][idx_type]["mean"] for zid in all_stats if all_stats[zid][idx_type]["mean"] is not None]
        field_medians[idx_type] = float(np.median(means)) if means else None

    for zone in db_zones:
        stress_results = stress.evaluate_zone(db, zone.id, obs.id, all_stats[zone.id], field_medians)
        for sr in stress_results:
            db.add(StressResult(
                zone_id=zone.id, observation_id=obs.id,
                index_type=sr["index_type"], z_score=sr["z_score"],
                relative_deviation=sr["relative_deviation"],
                is_anomalous=sr["is_anomalous"], severity=sr["severity"],
                method="RULE_BASED_FALLBACK",
            ))

    acq.status = "COMPLETED"
    acq.outcome = f"Processed {len(db_zones)} zones, valid pixel ratio: {result['valid_pixel_ratio']:.2%}"
    db.commit()

    return RedirectResponse(f"/analysis/{farm_id}/results?obs_id={obs.id}", status_code=302)


@router.get("/{farm_id}/results", response_class=HTMLResponse)
def view_results(
    request: Request, farm_id: int,
    obs_id: int = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    farm = db.query(Farm).filter(Farm.id == farm_id, Farm.user_id == user.id).first()
    if not farm:
        raise HTTPException(404, "Farm not found")

    if obs_id:
        obs = db.query(Observation).filter(Observation.id == obs_id, Observation.farm_id == farm.id).first()
    else:
        obs = db.query(Observation).filter(Observation.farm_id == farm.id).order_by(Observation.created_at.desc()).first()

    if not obs:
        raise HTTPException(404, "No analysis results found. Run an analysis first.")

    acq = db.query(Acquisition).filter(Acquisition.id == obs.acquisition_id).first()
    zones = db.query(Zone).filter(Zone.farm_id == farm.id).all()

    zone_data = []
    zone_data_js = []
    for zone in zones:
        ndvi_stat = db.query(ZoneStat).filter(
            ZoneStat.zone_id == zone.id, ZoneStat.observation_id == obs.id, ZoneStat.index_type == "NDVI"
        ).first()
        ndwi_stat = db.query(ZoneStat).filter(
            ZoneStat.zone_id == zone.id, ZoneStat.observation_id == obs.id, ZoneStat.index_type == "NDWI"
        ).first()
        ndvi_stress = db.query(StressResult).filter(
            StressResult.zone_id == zone.id, StressResult.observation_id == obs.id, StressResult.index_type == "NDVI"
        ).first()
        ndwi_stress = db.query(StressResult).filter(
            StressResult.zone_id == zone.id, StressResult.observation_id == obs.id, StressResult.index_type == "NDWI"
        ).first()

        zone_data.append({
            "zone": zone,
            "geometry": json.loads(zone.geometry_geojson),
            "ndvi": ndvi_stat,
            "ndwi": ndwi_stat,
            "ndvi_stress": ndvi_stress,
            "ndwi_stress": ndwi_stress,
        })

        def _stat_dict(s):
            if not s:
                return None
            return {"mean": s.mean, "median": s.median, "std": s.std, "min": s.min, "max": s.max, "valid_pixel_ratio": s.valid_pixel_ratio}

        def _stress_dict(s):
            if not s:
                return None
            return {"z_score": s.z_score, "relative_deviation": s.relative_deviation, "is_anomalous": s.is_anomalous, "severity": s.severity}

        zone_data_js.append({
            "zone": {"code": zone.code, "area_ha": zone.area_ha},
            "geometry": json.loads(zone.geometry_geojson),
            "ndvi": _stat_dict(ndvi_stat),
            "ndwi": _stat_dict(ndwi_stat),
            "ndvi_stress": _stress_dict(ndvi_stress),
            "ndwi_stress": _stress_dict(ndwi_stress),
            "ndvi_plain": stress.describe_ndvi_value(ndvi_stat.mean if ndvi_stat else None),
            "ndwi_plain": stress.describe_ndwi_value(ndwi_stat.mean if ndwi_stat else None),
        })

    land = land_check.saved_check(db, farm)
    farm_summary = stress.generate_farm_summary(
        crop_type=farm.crop_type,
        zone_data=zone_data,
        valid_pixel_ratio=obs.valid_pixel_ratio,
        cloud_cover=acq.cloud_cover if acq else None,
    )

    return templates.TemplateResponse("analysis_results.html", {
        "request": request,
        "user": user,
        "farm": farm,
        "observation": obs,
        "acquisition": acq,
        "zone_data": zone_data,
        "zone_data_js": json.dumps(zone_data_js),
        "boundary": json.loads(farm.boundary_geojson),
        "farm_summary": farm_summary,
        "land": land_check.describe(land) if land else None,
    })
