import logging

from fastapi import APIRouter, BackgroundTasks, Depends, Request, Form
from fastapi.responses import RedirectResponse, HTMLResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import User
from app.services import alerts, attempts
from app.i18n import LANGUAGES
from app.templating import remember_language, templates
from app.auth import (MIN_PASSWORD, RESET_MINUTES, hash_password, verify_password, session_token,
                      get_current_user_optional, own_settings, replace_password, reset_token, user_for_reset)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/auth", tags=["auth"])


def address_of(request: Request) -> str:
    # Nginx overwrites this header with the real address; without Nginx the connection's own address is used.
    return request.headers.get("x-real-ip") or (request.client.host if request.client else "")


def set_session_cookie(response, user: User) -> None:
    response.set_cookie("access_token", session_token(user), httponly=True, secure=settings.COOKIE_SECURE,
                        samesite="lax", max_age=86400, path="/")


def keep_language(request: Request, response, user: User, db: Session) -> None:
    """The account's language wins. An account without one takes the choice made on the sign-in page."""
    chosen = request.cookies.get("lang")
    if user.prefs.language:
        remember_language(response, user.prefs.language)
    elif chosen in LANGUAGES:
        own_settings(user).language = chosen
        db.commit()


@router.get("/register", response_class=HTMLResponse)
def register_page(request: Request, user: User = Depends(get_current_user_optional)):
    if user:
        return RedirectResponse("/", status_code=302)
    return templates.TemplateResponse("register.html", {"request": request})


@router.post("/register")
def register(
    request: Request,
    username: str = Form(...),
    email: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db),
):
    if len(password) < MIN_PASSWORD:
        return templates.TemplateResponse(
            "register.html", {"request": request, "error": f"Please use a password of at least {MIN_PASSWORD} characters"},
            status_code=400)
    if db.query(User).filter((User.username == username) | (User.email == email)).first():
        return templates.TemplateResponse(
            "register.html",
            {"request": request, "error": "Username or email already exists"},
            status_code=400,
        )
    user = User(username=username, email=email, hashed_password=hash_password(password))
    db.add(user)
    db.commit()
    db.refresh(user)
    response = RedirectResponse("/", status_code=302)
    set_session_cookie(response, user)
    keep_language(request, response, user, db)
    return response


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, user: User = Depends(get_current_user_optional)):
    if user:
        return RedirectResponse("/", status_code=302)
    return templates.TemplateResponse("login.html", {"request": request})


@router.post("/login")
def login(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db),
):
    address = address_of(request)
    wait = attempts.minutes_to_wait(username, address)
    if wait:
        return templates.TemplateResponse("login.html", {
            "request": request, "error": f"Too many wrong passwords. Please try again in {wait} minute{'s' if wait > 1 else ''}."},
            status_code=429)
    user = db.query(User).filter(User.username == username).first()
    if not user or not verify_password(password, user.hashed_password):
        attempts.failed(username, address)
        return templates.TemplateResponse(
            "login.html",
            {"request": request, "error": "The username or password is not correct."},
            status_code=400,
        )
    attempts.clear(username)
    response = RedirectResponse("/", status_code=302)
    set_session_cookie(response, user)
    keep_language(request, response, user, db)
    return response


def can_reset() -> bool:
    """The link uses PUBLIC_URL only: the address in the request could be faked."""
    return alerts.configured() and bool(settings.PUBLIC_URL)


def send_reset(message) -> None:
    try:
        alerts.deliver(message)
    except Exception as exc:  # socket, TLS and SMTP errors share no base class
        logger.error("Password reset e-mail not sent: %s", type(exc).__name__)


@router.get("/forgot", response_class=HTMLResponse)
def forgot_page(request: Request):
    return templates.TemplateResponse("forgot.html", {"request": request, "ready": can_reset()})


@router.post("/forgot", response_class=HTMLResponse)
def forgot(request: Request, tasks: BackgroundTasks, email: str = Form(""), db: Session = Depends(get_db)):
    """Always gives the same answer, so nobody can find out who has an account."""
    email, address = email.strip().lower(), address_of(request)
    if can_reset() and email and not attempts.minutes_to_wait("reset " + email, address):
        attempts.failed("reset " + email, address)
        user = db.query(User).filter(func.lower(User.email) == email).first()
        if user and alerts.ADDRESS.fullmatch(user.email.strip()):
            link = f"{settings.PUBLIC_URL.rstrip('/')}/api/auth/reset?token={reset_token(user)}"
            tasks.add_task(send_reset, alerts.compose_reset(user, link, RESET_MINUTES))
    return templates.TemplateResponse("forgot.html", {"request": request, "ready": can_reset(), "sent": can_reset()})


def reset_form(request: Request, token: str, db: Session, error: str = "", status_code: int = 200):
    valid = user_for_reset(db, token) is not None
    return templates.TemplateResponse("reset.html", {
        "request": request, "token": token, "valid": valid, "error": error, "min_password": MIN_PASSWORD},
        status_code=status_code if valid else 400, headers={"Referrer-Policy": "no-referrer", "Cache-Control": "no-store"})


@router.get("/reset", response_class=HTMLResponse)
def reset_page(request: Request, token: str = "", db: Session = Depends(get_db)):
    return reset_form(request, token, db)


@router.post("/reset")
def reset(request: Request, token: str = Form(""), new_password: str = Form(""), repeat_password: str = Form(""),
          db: Session = Depends(get_db)):
    user = user_for_reset(db, token)
    if not user:
        return reset_form(request, token, db)
    if len(new_password) < MIN_PASSWORD:
        return reset_form(request, token, db, f"Please use at least {MIN_PASSWORD} characters.", 400)
    if new_password != repeat_password:
        return reset_form(request, token, db, "The two passwords are different.", 400)
    replace_password(user, new_password)
    db.commit()
    attempts.clear(user.username)
    response = RedirectResponse("/", status_code=303)
    set_session_cookie(response, user)
    keep_language(request, response, user, db)
    return response


@router.get("/logout")
def logout():
    response = RedirectResponse("/api/auth/login", status_code=302)
    response.delete_cookie("access_token", path="/")
    return response
