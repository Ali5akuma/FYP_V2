"""Showing areas and times the way the farmer chose. The database always holds hectares.

app/static/units.js does the same in the browser; keep the two in step.
"""
MARLA_M2 = 272.25 * 0.3048 ** 2  # land-revenue marla of 272.25 sq ft: 20 to a kanal, 160 to an acre
AREA_UNITS = {"ha": "Hectares", "acre": "Acres", "kanal": "Kanal and marla"}


def format_clock(at, clock: str = "24") -> str:
    """A time as 17:05, or as 5:05 PM."""
    return f"{at.hour % 12 or 12}:{at:%M} {'AM' if at.hour < 12 else 'PM'}" if clock == "12" else f"{at:%H:%M}"


def format_area(ha: float, unit: str = "ha", digits: int = 1) -> str:
    if unit == "acre":
        return f"{ha * 10000 / (MARLA_M2 * 160):,.{digits}f} acres"
    if unit == "kanal":
        kanal, marla = divmod(round(ha * 10000 / MARLA_M2), 20)
        parts = [f"{kanal:,} kanal"] if kanal else []
        return " ".join(parts + ([f"{marla} marla"] if marla or not kanal else []))
    return f"{ha:,.{digits}f} ha"
