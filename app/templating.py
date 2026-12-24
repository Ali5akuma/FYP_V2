from fastapi.templating import Jinja2Templates

from app.units import format_area

templates = Jinja2Templates(directory="app/templates")
templates.env.filters["area"] = lambda ha, user, digits=1: format_area(ha, user.prefs.area_unit, digits)
