from datetime import date
from pathlib import Path

from fastapi.templating import Jinja2Templates
from jinja2 import pass_context
from markupsafe import Markup, escape

from app import i18n
from app.config import settings
from app.units import format_area, format_clock

templates = Jinja2Templates(directory="app/templates")


@pass_context
def language(context) -> str:
    """The signed-in farmer's choice, else the last choice made in this browser, else English."""
    user, request = context.get("user"), context.get("request")
    chosen = user and user.prefs.language or request and request.cookies.get("lang")
    return chosen if chosen in i18n.LANGUAGES else "en"


@pass_context
def translate(context, text, **values):
    return i18n.translate(text, language(context), **values)


@pass_context
def translate_html(context, text, **values):
    """For texts of our own that hold HTML tags. The values are made safe."""
    return Markup(i18n.translate(text, language(context), **{name: escape(value) for name, value in values.items()}))


@pass_context
def area(context, ha, user, digits=1):
    return i18n.translate(format_area(ha, user.prefs.area_unit, digits), language(context))


@pass_context
def day(context, at):
    return i18n.translate(f"{at.day} {at:%b %Y}", language(context))


@pass_context
def clock(context, at, user):
    return i18n.keep_numbers(format_clock(at, user.prefs.time_format), language(context))


def asset(name: str) -> str:
    """A static file's address with its age in it, so browsers fetch it again only after it changes."""
    return f"/static/{name}?v={int((Path('app/static') / name).stat().st_mtime)}"


templates.env.filters.update(area=area, day=day, clock=clock,
                             day_number=lambda text: date.fromisoformat(text).toordinal())
templates.env.globals.update(_=translate, _html=translate_html, language=language, languages=i18n.LANGUAGES, asset=asset)


def remember_language(response, code: str) -> None:
    """For the pages shown before signing in."""
    response.set_cookie("lang", code, max_age=365 * 86400, samesite="lax", secure=settings.COOKIE_SECURE, path="/")
