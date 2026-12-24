from datetime import date
from pathlib import Path

from fastapi.templating import Jinja2Templates

from app.units import format_area, format_clock

templates = Jinja2Templates(directory="app/templates")
templates.env.filters["area"] = lambda ha, user, digits=1: format_area(ha, user.prefs.area_unit, digits)
templates.env.filters["clock"] = lambda at, user: format_clock(at, user.prefs.time_format)


def asset(name: str) -> str:
    """A static file's address with its age in it, so browsers fetch it again only after it changes."""
    return f"/static/{name}?v={int((Path('app/static') / name).stat().st_mtime)}"


templates.env.globals["asset"] = asset
templates.env.filters["day_number"] = lambda text: date.fromisoformat(text).toordinal()
