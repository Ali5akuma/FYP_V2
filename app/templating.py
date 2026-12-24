from fastapi.templating import Jinja2Templates

from app.units import format_area, format_clock

templates = Jinja2Templates(directory="app/templates")
templates.env.filters["area"] = lambda ha, user, digits=1: format_area(ha, user.prefs.area_unit, digits)
templates.env.filters["clock"] = lambda at, user: format_clock(at, user.prefs.time_format)
