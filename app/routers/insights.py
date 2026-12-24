"""Comparing two dates, the printable report, and field visits that check the app's results."""
import csv
import io
import json
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.database import get_db
from app.models import Farm, FieldVisit, User, Zone, ZoneStat
from app.services import history, stress
from app.services.pipeline import before_planting, planted_on
from app.templating import templates

router = APIRouter(tags=["insights"])

CAUSES = {"water": "Too little water", "wet": "Too much water", "pest": "Insects", "disease": "Disease or spots",
          "weeds": "Weeds", "food": "Needs fertiliser", "ripe": "Ripe or harvested", "other": "Something else"}


def local_today() -> date:
    return (datetime.utcnow() + timedelta(hours=5)).date()  # Pakistan


def own_field(db: Session, user: User, farm_id: int) -> Farm:
    farm = db.query(Farm).filter(Farm.id == farm_id, Farm.user_id == user.id).first()
    if not farm:
        raise HTTPException(404, "Farm not found")
    return farm


def zones_of(db: Session, farm: Farm) -> list:
    return [(zone, json.loads(zone.geometry_geojson)) for zone in db.query(Zone).filter_by(farm_id=farm.id).order_by(Zone.id)]


def can_visit(farm: Farm, image_date: date) -> bool:
    return not before_planting(farm, image_date) and (local_today() - image_date).days <= history.VISIT_DAYS


@router.get("/analysis/{farm_id}/compare", response_class=HTMLResponse)
def compare_dates(request: Request, farm_id: int, a: date = None, b: date = None, show: str = "NDVI",
                  user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    farm = own_field(db, user, farm_id)
    if show not in history.MEASURES:
        raise HTTPException(400, "Unknown measure")
    images = history.done_images(db, farm)
    context = {"request": request, "user": user, "farm": farm, "images": images, "show": show}
    if len(images) > 1:
        by_date = {image.image_date: image for image in images}
        second = by_date.get(b, images[0])
        first = by_date.get(a) or next((i for i in images if i.image_date < second.image_date), images[1])
        if first.image_date > second.image_date:
            first, second = second, first
        boundary, zones = json.loads(farm.boundary_geojson), zones_of(db, farm)
        name, low, high, light, dark = history.MEASURES[show]
        context.update(
            first=first, second=second, name=name, scale=(low, high, light, dark), change_limit=history.CHANGE_LIMIT,
            ends=(history.LESS, history.SAME_COLOUR, history.MORE), result=history.compare(db, boundary, zones, first, second, show),
            drawing=history.drawing(boundary, zones, 360, 300), value_colour=history.value_colour,
            change_colour=history.change_colour, ink_on=history.ink_on, same_limit=history.SAME,
            before=[i for i in (first, second) if before_planting(farm, i.image_date)])
    return templates.TemplateResponse("compare.html", context)


@router.get("/analysis/{farm_id}/report", response_class=HTMLResponse)
def report(request: Request, farm_id: int, obs_id: int = None, user: User = Depends(get_current_user),
           db: Session = Depends(get_db)):
    farm = own_field(db, user, farm_id)
    images = history.done_images(db, farm)
    image = next((i for i in images if i.observation_id == obs_id), images[0] if images and not obs_id else None)
    if not image:
        raise HTTPException(404, "No health result for this report. Run an analysis first.")
    boundary, zones = json.loads(farm.boundary_geojson), zones_of(db, farm)
    stats = {(s.zone_id, s.index_type): s for s in db.query(ZoneStat).filter_by(observation_id=image.observation_id)}
    results = {(s.zone_id, s.index_type): s for s in image.observation.stress_results}
    summary = stress.generate_farm_summary(farm.crop_type, [
        {"zone": zone, "geometry": geometry, "ndvi": stats.get((zone.id, "NDVI")), "ndwi": stats.get((zone.id, "NDWI")),
         "ndvi_stress": results.get((zone.id, "NDVI")), "ndwi_stress": results.get((zone.id, "NDWI"))}
        for zone, geometry in zones], image.observation.valid_pixel_ratio)
    points = [p for p in history.trend(db, farm) if p["greenness"] is not None and p["date"] <= image.image_date.isoformat()]
    return templates.TemplateResponse("report.html", {
        "request": request, "user": user, "farm": farm, "image": image, "s": summary, "zones": [z for z, _ in zones],
        "drawing": history.drawing(boundary, zones, 460, 380), "levels": history.zone_levels(db, image.observation_id),
        "points": points, "previous_crop": before_planting(farm, image.image_date), "planted": planted_on(farm),
        "made_on": local_today()})


@router.post("/analysis/{farm_id}/visits")
def save_visit(farm_id: int, obs_id: int = Form(...), zone_code: str = Form(...), seen: str = Form(...), cause: str = Form(""),
               note: str = Form(""), visited_on: date = Form(...), user: User = Depends(get_current_user),
               db: Session = Depends(get_db)):
    farm = own_field(db, user, farm_id)
    image = next((i for i in history.done_images(db, farm) if i.observation_id == obs_id), None)
    zone = db.query(Zone).filter_by(farm_id=farm.id, code=zone_code).first()
    if not image or not zone:
        raise HTTPException(404, "Result not found")
    if seen not in ("healthy", "weak") or cause not in ("", *CAUSES) or len(note) > 300:
        raise HTTPException(400, "Unknown option")
    if not image.image_date <= visited_on <= local_today() or before_planting(farm, image.image_date):
        raise HTTPException(400, "The visit must be between the picture's date and today, for a crop that was already planted.")
    level = history.zone_levels(db, obs_id).get(zone.id, "UNDETERMINED")
    if level == "UNDETERMINED":
        raise HTTPException(400, "This spot was hidden in the picture, so there is nothing to compare.")
    # A second report about the same spot and picture replaces the first.
    visit = db.query(FieldVisit).filter_by(farm_id=farm.id, image_date=image.image_date, zone_code=zone.code).first()
    if not visit:
        visit = FieldVisit(farm_id=farm.id, image_date=image.image_date, zone_code=zone.code)
        db.add(visit)
    visit.predicted, visit.seen, visit.visited_on = level, seen, visited_on
    visit.cause, visit.note = cause if seen == "weak" else "", note.strip()
    db.commit()
    return RedirectResponse("/accuracy?saved=1", status_code=303)


@router.post("/visits/{visit_id}/delete")
def delete_visit(visit_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    visit = db.query(FieldVisit).join(Farm).filter(FieldVisit.id == visit_id, Farm.user_id == user.id).first()
    if not visit:
        raise HTTPException(404, "Visit not found")
    db.delete(visit)
    db.commit()
    return RedirectResponse("/accuracy", status_code=303)


@router.get("/accuracy", response_class=HTMLResponse)
def accuracy(request: Request, saved: bool = False, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    visits = history.visits_of(db, user)
    ready = [(farm, image) for farm in user.farms for image in history.done_images(db, farm)[:1] if can_visit(farm, image.image_date)]
    return templates.TemplateResponse("accuracy.html", {
        "request": request, "user": user, "visits": visits, "result": history.accuracy(visits), "causes": CAUSES,
        "weak": history.WEAK, "saved": saved, "ready": ready, "visit_days": history.VISIT_DAYS})


@router.get("/accuracy.csv")
def accuracy_csv(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    def safe(text):  # a spreadsheet must not run a typed note as a formula
        return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["field", "crop", "zone", "picture_date", "visit_date", "days_between", "app_level", "app_says_weak",
                     "farmer_found", "reason", "note"])
    for v in history.visits_of(db, user):
        writer.writerow([safe(v.farm.name), v.farm.crop_type, v.zone_code, v.image_date, v.visited_on,
                         (v.visited_on - v.image_date).days, v.predicted, v.predicted in history.WEAK, v.seen,
                         CAUSES.get(v.cause, ""), safe(v.note)])
    return Response("\ufeff" + out.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="field_visits.csv"'})
