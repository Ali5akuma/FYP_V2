"""Showing areas in the farmer's own unit. The database always holds hectares.

app/static/units.js does the same in the browser; keep the two in step.
"""
MARLA_M2 = 272.25 * 0.3048 ** 2  # land-revenue marla of 272.25 sq ft: 20 to a kanal, 160 to an acre
AREA_UNITS = {"ha": "Hectares", "acre": "Acres", "kanal": "Kanal and marla"}


def format_area(ha: float, unit: str = "ha", digits: int = 1) -> str:
    if unit == "acre":
        return f"{ha * 10000 / (MARLA_M2 * 160):,.{digits}f} acres"
    if unit == "kanal":
        kanal, marla = divmod(round(ha * 10000 / MARLA_M2), 20)
        parts = [f"{kanal:,} kanal"] if kanal else []
        return " ".join(parts + ([f"{marla} marla"] if marla or not kanal else []))
    return f"{ha:,.{digits}f} ha"
