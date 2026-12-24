"""Settings page: overview, account, units, alerts, defaults and the list of fields."""
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import get_current_user, hash_password, verify_password
from app.config import settings
from app.database import get_db
from app.models import Farm, User, UserSettings
from app.routers.auth import set_session_cookie
from app.services import alerts, pipeline, scheduler
from app.templating import templates
from app.units import AREA_UNITS

router = APIRouter(prefix="/settings", tags=["settings"])

CROPS = ["wheat", "rice", "cotton", "sugarcane", "maize", "other"]
PROVINCES = ["Punjab", "Sindh", "Khyber Pakhtunkhwa", "Balochistan", "Islamabad Capital Territory",
             "Azad Jammu & Kashmir", "Gilgit-Baltistan"]  # same names as in add_farm.html
MIN_PASSWORD = 6
SAVED = {
    "name": ("account", "Your name was saved."),
    "email": ("account", "Your email was changed. Alerts now go to the new address."),
    "password": ("account", "Your password was changed. Other devices have been signed out."),
    "preferences": ("preferences", "Your preferences were saved."),
    "renamed": ("fields", "The field was renamed."),
    "deleted": ("fields", "The field and its results were deleted."),
}


def own_settings(db: Session, user: User) -> UserSettings:
    if not user.settings:
        user.settings = UserSettings(**UserSettings.DEFAULTS)
    return user.settings


def done(what: str) -> RedirectResponse:
    return RedirectResponse(f"/settings?saved={what}#{SAVED[what][0]}", status_code=303)


def page(request: Request, user: User, section: str = "", error: str = "", saved: str = "", status_code: int = 200):
    now = datetime.utcnow()
    farms = sorted(user.farms, key=lambda farm: farm.name.lower())
    newest = [next((i for i in farm.images if i.status == "DONE"), None) for farm in farms]
    checks = [farm.schedule.last_checked_at for farm in farms if farm.schedule and farm.schedule.last_checked_at]
    pakistan = timedelta(hours=5)
    return templates.TemplateResponse("settings.html", {
        "request": request, "user": user, "prefs": user.prefs, "farms": farms,
        "section": section or SAVED.get(saved, ("",))[0], "error": error,
        "message": SAVED[saved][1] if saved in SAVED else "",
        "total_area": sum(farm.area_ha for farm in farms),
        "stressed": sum(1 for farm, image in zip(farms, newest)
                        if image and (image.stressed_share or 0) >= settings.ALERT_START_SHARE
                        and not pipeline.before_planting(farm, image.image_date)),
        "judged": sum(1 for farm, image in zip(farms, newest)
                      if image and not pipeline.before_planting(farm, image.image_date)),
        "last_check": max(checks) + pakistan if checks else None,
        "next_check": scheduler.last_daily_slot(now) + timedelta(days=1) + pakistan,
        "auto_on": settings.AUTO_ANALYSIS_ENABLED, "mail_ready": alerts.configured(),
        "crops": CROPS, "provinces": PROVINCES, "area_units": AREA_UNITS, "min_password": MIN_PASSWORD,
        "levels": {level: round(factor * settings.ALERT_START_SHARE * 100) for level, factor in alerts.LEVELS.items()},
    }, status_code=status_code)


@router.get("", response_class=HTMLResponse)
def view(request: Request, saved: str = "", user: User = Depends(get_current_user)):
    return page(request, user, saved=saved)


@router.post("/name")
def change_name(request: Request, full_name: str = Form(""), user: User = Depends(get_current_user),
                db: Session = Depends(get_db)):
    full_name = " ".join(full_name.split())
    if len(full_name) > 80:
        return page(request, user, "account", "Please use a name of up to 80 letters.", status_code=400)
    own_settings(db, user).full_name = full_name
    db.commit()
    return done("name")


@router.post("/email")
def change_email(request: Request, email: str = Form(""), password: str = Form(""),
                 user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    email = email.strip()

    def problem(text):
        return page(request, user, "account", text, status_code=400)
    if not verify_password(password, user.hashed_password):
        return problem("The email was not changed: the current password is not correct.")
    if len(email) > 120 or not alerts.ADDRESS.fullmatch(email):
        return problem("The email was not changed: that does not look like an email address.")
    taken = "The email was not changed: another account already uses that address."
    if db.query(User).filter(func.lower(User.email) == email.lower(), User.id != user.id).first():
        return problem(taken)
    user.email = email
    try:
        db.commit()
    except IntegrityError:  # taken at this very moment
        db.rollback()
        return problem(taken)
    return done("email")


@router.post("/password")
def change_password(request: Request, password: str = Form(""), new_password: str = Form(""),
                    repeat_password: str = Form(""), user: User = Depends(get_current_user),
                    db: Session = Depends(get_db)):
    error = None
    if not verify_password(password, user.hashed_password):
        error = "The password was not changed: the current password is not correct."
    elif len(new_password) < MIN_PASSWORD:
        error = f"The password was not changed: use at least {MIN_PASSWORD} characters."
    elif new_password != repeat_password:
        error = "The password was not changed: the two new passwords are different."
    if error:
        return page(request, user, "account", error, status_code=400)
    user.hashed_password = hash_password(new_password)
    own_settings(db, user).session_version += 1
    db.commit()
    response = done("password")
    set_session_cookie(response, user)  # this device stays signed in
    return response


@router.post("/preferences")
def change_preferences(
    area_unit: str = Form(...), temp_unit: str = Form(...), time_format: str = Form(...), alerts_on: bool = Form(False), alert_level: str = Form(...),
    map_base: str = Form(...), home_province: str = Form(""), usual_crop: str = Form(""),
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    allowed = [(area_unit, AREA_UNITS), (temp_unit, ("C", "F")), (time_format, ("24", "12")), (alert_level, alerts.LEVELS), (map_base, ("sat", "osm")),
               (home_province, ["", *PROVINCES]), (usual_crop, ["", *CROPS])]
    if not all(value in options for value, options in allowed):
        raise HTTPException(400, "Unknown option")
    prefs = own_settings(db, user)
    if (prefs.alerts_on, prefs.alert_level) != (alerts_on, alert_level):
        prefs.alerts_from = datetime.utcnow()
    prefs.area_unit, prefs.temp_unit, prefs.map_base = area_unit, temp_unit, map_base
    prefs.time_format = time_format
    prefs.alerts_on, prefs.alert_level = alerts_on, alert_level
    prefs.home_province, prefs.usual_crop = home_province, usual_crop
    db.commit()
    return done("preferences")


def own_field(db: Session, user: User, farm_id: int) -> Farm:
    farm = db.query(Farm).filter(Farm.id == farm_id, Farm.user_id == user.id).first()
    if not farm:
        raise HTTPException(404, "Farm not found")
    return farm


@router.post("/fields/{farm_id}/rename")
def rename_field(request: Request, farm_id: int, name: str = Form(""), user: User = Depends(get_current_user),
                 db: Session = Depends(get_db)):
    farm, name = own_field(db, user, farm_id), " ".join(name.split())
    if not 1 <= len(name) <= 100:
        return page(request, user, "fields", "Please give the field a name of 1 to 100 letters.", status_code=400)
    farm.name = name
    db.commit()
    return done("renamed")


@router.post("/fields/{farm_id}/delete")
def delete_field(request: Request, farm_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    farm = own_field(db, user, farm_id)
    try:
        pipeline.delete_field(db, farm)
    except pipeline.Busy:
        return page(request, user, "fields", "A field is being checked right now. Please try again in a minute.",
                    status_code=429)
    return done("deleted")
