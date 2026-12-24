import json
import math
from shapely.errors import GEOSException
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Form, UploadFile, File
from fastapi.responses import RedirectResponse, HTMLResponse
from sqlalchemy.orm import Session
from shapely.geometry import shape, mapping
from shapely.validation import make_valid

from app.database import get_db
from app.models import User, Farm
from app.auth import get_current_user
from app.config import settings
from app.services import history, land_check, pipeline, place, scheduler, weather
from app.templating import templates
from app.units import format_area

router = APIRouter(prefix="/farms", tags=["farms"])


def validate_boundary(geojson_str: str, unit: str = "ha") -> tuple:
    try:
        geojson = json.loads(geojson_str)
    except json.JSONDecodeError:
        raise ValueError("Invalid JSON")

    if not isinstance(geojson, dict):
        raise ValueError("Expected a GeoJSON object")
    if geojson.get("type") == "FeatureCollection":
        features = geojson.get("features", [])
        if not isinstance(features, list) or not features or not isinstance(features[0], dict):
            raise ValueError("Empty FeatureCollection")
        geom_data = features[0].get("geometry", {})
    elif geojson.get("type") == "Feature":
        geom_data = geojson.get("geometry", {})
    else:
        geom_data = geojson

    if not isinstance(geom_data, dict) or geom_data.get("type") != "Polygon":
        raise ValueError("Boundary must be a Polygon")

    try:
        poly = shape(geom_data)
    except (GEOSException, KeyError, IndexError, TypeError, ValueError) as exc:
        raise ValueError("Invalid polygon coordinates") from exc
    if poly.is_empty:
        raise ValueError("Empty polygon")
    left, bottom, right, top = poly.bounds
    if not (-180 <= left <= right <= 180 and -90 <= bottom <= top <= 90):
        raise ValueError("Invalid longitude or latitude")
    if not poly.is_valid:
        poly = make_valid(poly)
        if poly.geom_type != "Polygon":
            raise ValueError("Polygon is self-intersecting and cannot be fixed")

    coords = list(poly.exterior.coords)
    unique = set(coords[:-1])
    if len(unique) < 3:
        raise ValueError("Polygon must have at least 3 distinct vertices")

    from pyproj import Geod
    geod = Geod(ellps="WGS84")
    area_m2 = abs(geod.geometry_area_perimeter(poly)[0])
    area_ha = area_m2 / 10000.0

    if not math.isfinite(area_ha) or area_ha < settings.MIN_FARM_AREA_HA:
        raise ValueError(f"This field is too small ({format_area(area_ha, unit, 2)}). "
                         f"The smallest is {format_area(settings.MIN_FARM_AREA_HA, unit)}.")
    if area_ha > settings.MAX_FARM_AREA_HA:
        raise ValueError(f"This field is too large ({format_area(area_ha, unit)}). "
                         f"The largest is {format_area(settings.MAX_FARM_AREA_HA, unit)}.")

    return json.dumps(mapping(poly)), area_ha


@router.get("/add", response_class=HTMLResponse)
def add_farm_page(request: Request, user: User = Depends(get_current_user)):
    return templates.TemplateResponse("add_farm.html", {"request": request, "user": user})


@router.post("/add")
async def add_farm(
    request: Request,
    name: str = Form(...),
    crop_type: str = Form(...),
    planting_date: str = Form(...),
    boundary_geojson: str = Form(None),
    boundary_file: UploadFile = File(None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    geojson_str = boundary_geojson
    if boundary_file and boundary_file.filename:
        content = await boundary_file.read()
        geojson_str = content.decode("utf-8-sig", errors="replace")

    if not geojson_str or not geojson_str.strip():
        return templates.TemplateResponse(
            "add_farm.html",
            {"request": request, "user": user, "error": "Please draw a boundary or upload a GeoJSON file"},
            status_code=400,
        )

    try:
        validated_geojson, area_ha = validate_boundary(geojson_str, user.prefs.area_unit)
    except ValueError as e:
        return templates.TemplateResponse(
            "add_farm.html",
            {"request": request, "user": user, "error": str(e)},
            status_code=400,
        )

    farm = Farm(
        user_id=user.id,
        name=name,
        crop_type=crop_type,
        planting_date=planting_date,
        boundary_geojson=validated_geojson,
        area_ha=area_ha,
    )
    db.add(farm)
    db.commit()
    db.refresh(farm)
    scheduler.wake()  # starts the backfill of past pictures in the background
    return RedirectResponse(f"/farms/{farm.id}", status_code=302)


@router.get("/places")
def find_places(q: str = Query(min_length=2, max_length=80), lat: float = Query(None, ge=-90, le=90),
                lon: float = Query(None, ge=-180, le=180), user: User = Depends(get_current_user)):
    try:
        return place.search_places(q, lat, lon)
    except place.PlaceUnavailable:
        raise HTTPException(502, "Place search is unavailable right now.") from None


@router.get("/{farm_id}", response_class=HTMLResponse)
def farm_detail(request: Request, farm_id: int, land: str = "", user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    farm = db.query(Farm).filter(Farm.id == farm_id, Farm.user_id == user.id).first()
    if not farm:
        raise HTTPException(status_code=404, detail="Farm not found")
    checked = land_check.saved_check(db, farm)
    centre = shape(json.loads(farm.boundary_geojson)).representative_point()
    return templates.TemplateResponse(
        "farm_detail.html",
        {"request": request, "user": user, "farm": farm, "field_lat": centre.y, "field_lon": centre.x,
         "land": land_check.describe(checked) if checked else None, "stopped": land == "stopped",
         "land_check_on": settings.LAND_CHECK_ENABLED, "auto_on": settings.AUTO_ANALYSIS_ENABLED,
         "backfill_days": settings.BACKFILL_DAYS, "planted": pipeline.planted_on(farm),
         "trend": history.trend(db, farm)},
    )


@router.get("/{farm_id}/weather")
def farm_weather(farm_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    farm = db.query(Farm).filter(Farm.id == farm_id, Farm.user_id == user.id).first()
    if not farm:
        raise HTTPException(status_code=404, detail="Farm not found")
    try:
        return weather.get_field_weather(json.loads(farm.boundary_geojson))
    except weather.WeatherUnavailable:
        raise HTTPException(502, "Weather is unavailable right now. Please try again in a few minutes.") from None


@router.get("/{farm_id}/land-check", response_class=HTMLResponse)
def farm_land_check(request: Request, farm_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    farm = db.query(Farm).filter(Farm.id == farm_id, Farm.user_id == user.id).first()
    if not farm:
        raise HTTPException(status_code=404, detail="Farm not found")
    land = land_check.describe(land_check.get_check(db, farm))
    return templates.TemplateResponse("_land_check.html", {"request": request, "user": user, "farm": farm, "land": land})


@router.get("/{farm_id}/place")
def farm_place(farm_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    farm = db.query(Farm).filter(Farm.id == farm_id, Farm.user_id == user.id).first()
    if not farm:
        raise HTTPException(status_code=404, detail="Farm not found")
    try:
        return place.get_field_place(db, json.loads(farm.boundary_geojson))
    except place.PlaceUnavailable:
        raise HTTPException(502, "Place names are unavailable right now.") from None
