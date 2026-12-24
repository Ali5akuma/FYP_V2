import json

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User, Farm, Zone, Acquisition, FieldImage, Observation, ZoneStat, StressResult
from app.auth import get_current_user
from app.routers.insights import CAUSES, can_visit, local_today
from app.services import alerts, history, land_check, pipeline, scheduler, stress
from app.templating import templates

router = APIRouter(prefix="/analysis", tags=["analysis"])


@router.post("/{farm_id}/run")
def run_analysis(
    farm_id: int, confirm_field: bool = Form(False),
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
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

    try:
        image, ran = pipeline.newest_result(db, farm)
    except pipeline.FieldGone:
        raise HTTPException(404, "Farm not found") from None
    except pipeline.Busy:
        raise HTTPException(429, "Another field is being checked. Please try again in a minute.") from None
    except pipeline.SearchFailed:
        raise HTTPException(502, "Satellite scene search failed. Please try again later.") from None
    if image is None:
        raise HTTPException(404, "No suitable Sentinel-2 scenes found for this boundary and time window")
    if image.status != "DONE":
        raise HTTPException(502, "The newest satellite picture could not be read. "
                                 "It will be tried again automatically.")
    if ran:
        alerts.record(db, farm)
    scheduler.wake()
    seen = "" if ran else "&seen=1"
    return RedirectResponse(f"/analysis/{farm.id}/results?obs_id={image.observation_id}{seen}", status_code=302)


@router.get("/{farm_id}/results", response_class=HTMLResponse)
def view_results(
    request: Request, farm_id: int,
    obs_id: int = None,
    seen: bool = False,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    farm = db.query(Farm).filter(Farm.id == farm_id, Farm.user_id == user.id).first()
    if not farm:
        raise HTTPException(404, "Farm not found")

    newest = db.query(FieldImage).filter_by(farm_id=farm.id, status="DONE").order_by(
        FieldImage.image_date.desc()).first()
    if not obs_id and newest:
        obs_id = newest.observation_id
    if obs_id:
        obs = db.query(Observation).filter(Observation.id == obs_id, Observation.farm_id == farm.id).first()
    else:
        obs = db.query(Observation).filter(Observation.farm_id == farm.id).order_by(Observation.created_at.desc()).first()

    if not obs:
        raise HTTPException(404, "No analysis results found. Run an analysis first.")

    acq = db.query(Acquisition).filter(Acquisition.id == obs.acquisition_id).first()
    if acq and acq.acquisition_date:
        # Links to a result that was analysed again open the current one for that picture.
        image = db.query(FieldImage).filter_by(farm_id=farm.id, status="DONE",
                                               image_date=acq.acquisition_date.date()).first()
        if image and image.observation_id != obs.id:
            obs = image.observation
            acq = obs.acquisition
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

    # Results from before automatic checks have no dated entry until they are analysed again.
    stored = db.query(FieldImage).filter_by(farm_id=farm.id, status="DONE", observation_id=obs.id).first()
    levels = history.zone_levels(db, obs.id)
    visible = [zone.code for zone in zones if levels.get(zone.id, "UNDETERMINED") != "UNDETERMINED"]
    land = land_check.saved_check(db, farm)
    farm_summary = stress.generate_farm_summary(
        crop_type=farm.crop_type,
        zone_data=zone_data,
        valid_pixel_ratio=obs.valid_pixel_ratio,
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
        "already_seen": seen,
        "previous_crop": bool(acq and acq.acquisition_date
                              and pipeline.before_planting(farm, acq.acquisition_date.date())),
        "land": land_check.describe(land) if land else None,
        "has_report": bool(stored),
        "can_visit": bool(stored and visible and can_visit(farm, stored.image_date)), "visible": visible,
        "causes": CAUSES, "today": local_today(),
    })
