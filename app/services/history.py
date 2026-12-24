"""A field over time: the health chart, two dates side by side, and how often the app was right."""
from math import cos, radians, sqrt

from shapely.geometry import LineString, shape
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import Farm, FieldImage, FieldVisit, StressResult, Zone, ZoneStat
from app.services.pipeline import before_planting
from app.services.stress import describe_position

RANK = {"NO_STRESS": 0, "UNDETERMINED": 1, "LOW": 2, "MODERATE": 3, "HIGH": 4}
WEAK = ("MODERATE", "HIGH")  # the same limit as for the alert e-mails
VISIT_DAYS = 10              # a later visit says little about the picture
SAME = 0.05                  # smaller changes are not worth mentioning

# index -> (name, lowest and highest value of the colour scale, light and dark end)
MEASURES = {"NDVI": ("Greenness", 0.0, 0.9, "#EDF6E5", "#0F5A2E"), "NDWI": ("Leaf moisture", -0.2, 0.5, "#EAF3F8", "#124E78")}
LESS, SAME_COLOUR, MORE = "#A5481F", "#E8E8E3", "#12728C"
CHANGE_LIMIT = 0.3
NO_DATA = "#C9CEC9"


def done_images(db: Session, farm: Farm) -> list:
    """Analysed pictures, newest first."""
    return db.query(FieldImage).filter_by(farm_id=farm.id, status="DONE").order_by(FieldImage.image_date.desc()).all()


def trend(db: Session, farm: Farm) -> list:
    """One point for each analysed picture, oldest first. Averages are weighted by the size of each zone."""
    images = done_images(db, farm)[::-1]
    rows = db.query(ZoneStat.observation_id, ZoneStat.index_type, func.sum(ZoneStat.mean * Zone.area_ha) / func.sum(Zone.area_ha)
                    ).join(Zone, Zone.id == ZoneStat.zone_id).filter(Zone.farm_id == farm.id, ZoneStat.mean.isnot(None)
                    ).group_by(ZoneStat.observation_id, ZoneStat.index_type).all()
    means = {(observation, index): value for observation, index, value in rows}
    return [{"date": image.image_date.isoformat(), "obs": image.observation_id,
             "greenness": means.get((image.observation_id, "NDVI")), "moisture": means.get((image.observation_id, "NDWI")),
             "weak": image.stressed_share, "before_planting": before_planting(farm, image.image_date)} for image in images]


def _mix(low: str, high: str, share: float) -> str:
    share = min(1.0, max(0.0, share))
    pairs = zip((int(low[i:i + 2], 16) for i in (1, 3, 5)), (int(high[i:i + 2], 16) for i in (1, 3, 5)))
    return "#" + "".join(f"{round(a + (b - a) * share):02X}" for a, b in pairs)


def value_colour(value, index: str) -> str:
    _, low, high, light, dark = MEASURES[index]
    return NO_DATA if value is None else _mix(light, dark, (value - low) / (high - low))


def change_colour(change) -> str:
    if change is None:
        return NO_DATA
    return _mix(SAME_COLOUR, MORE if change > 0 else LESS, abs(change) / CHANGE_LIMIT)


def ink_on(colour: str) -> str:
    red, green, blue = (int(colour[i:i + 2], 16) for i in (1, 3, 5))
    return "#17211B" if 0.299 * red + 0.587 * green + 0.114 * blue > 140 else "#FFFFFF"


def drawing(farm_boundary: dict, zones: list, width: int = 420, tallest: int = 340) -> dict:
    """The field as SVG paths, so that it can be shown several times on a page and printed."""
    left, bottom, right, top = shape(farm_boundary).bounds
    shrink = cos(radians((top + bottom) / 2))  # a degree of longitude is shorter than one of latitude
    scale = min(width / ((right - left) * shrink), tallest / (top - bottom))

    def path(geometry):
        polygons = [geometry["coordinates"]] if geometry["type"] == "Polygon" else geometry["coordinates"]
        return "".join("M" + "L".join(f"{(x - left) * shrink * scale:.1f} {(top - y) * scale:.1f}" for x, y, *_ in ring) + "Z"
                       for polygon in polygons for ring in polygon)

    shapes = {}
    for zone, geometry in zones:
        polygon = shape(geometry)
        centre = polygon.representative_point()
        across = polygon.intersection(LineString([(left, centre.y), (right, centre.y)])).length * shrink * scale
        shapes[zone.id] = {"path": path(geometry), "x": round((centre.x - left) * shrink * scale, 1),
                           "y": round((top - centre.y) * scale, 1),
                           "room": across >= 40}  # wide enough for a number
    return {"width": round((right - left) * shrink * scale, 1), "height": round((top - bottom) * scale, 1),
            "outline": path(farm_boundary), "zones": shapes}


def zone_levels(db: Session, observation_id: int) -> dict:
    """zone id -> its worse level of the two measures, and None for a zone hidden by cloud."""
    levels = {}
    for zone_id, severity in db.query(StressResult.zone_id, StressResult.severity).filter_by(observation_id=observation_id):
        if RANK[severity] >= RANK.get(levels.get(zone_id), -1):
            levels[zone_id] = severity
    return levels


def compare(db: Session, boundary: dict, zones: list, first: FieldImage, second: FieldImage, index: str) -> dict:
    def values(image):
        return dict(db.query(ZoneStat.zone_id, ZoneStat.mean).filter_by(observation_id=image.observation_id, index_type=index))

    def average(found):
        known = [(found[z.id], z.area_ha) for z, _ in zones if found.get(z.id) is not None]
        return sum(v * area for v, area in known) / sum(area for _, area in known) if known else None

    old, new = values(first), values(second)
    bounds = shape(boundary).bounds
    rows = []
    for zone, geometry in zones:
        a, b = old.get(zone.id), new.get(zone.id)
        rows.append({"id": zone.id, "code": zone.code, "where": describe_position(geometry, bounds), "old": a, "new": b,
                     "change": None if a is None or b is None else b - a})
    known = [row for row in rows if row["change"] is not None]
    return {"rows": sorted(rows, key=lambda row: (row["change"] is None, row["change"] or 0)),
            "old": average(old), "new": average(new),
            "less": sum(row["change"] < -SAME for row in known), "more": sum(row["change"] > SAME for row in known),
            "same": sum(abs(row["change"]) <= SAME for row in known)}


def likely_range(right: int, total: int) -> tuple:
    """Wilson's 95% interval: where the true share probably lies, given so few visits."""
    z = 1.96
    share, spread = right / total, z * z / total
    middle = (share + spread / 2) / (1 + spread)
    half = z / (1 + spread) * sqrt(share * (1 - share) / total + spread / (4 * total))
    return max(0.0, middle - half), min(1.0, middle + half)


def accuracy(visits: list) -> dict:
    """Compares what the app said about a spot with what the farmer found there."""
    used = [v for v in visits if (v.visited_on - v.image_date).days <= VISIT_DAYS]
    table = {(said, found): sum((v.predicted in WEAK) == said and (v.seen == "weak") == found for v in used)
             for said in (True, False) for found in (True, False)}
    right, said_weak, was_weak = (table[True, True] + table[False, False], table[True, True] + table[True, False],
                                  table[True, True] + table[False, True])
    return {"total": len(used), "right": right, "table": table, "said_weak": said_weak, "was_weak": was_weak,
            "range": likely_range(right, len(used)) if used else None}


def visits_of(db: Session, user) -> list:
    return db.query(FieldVisit).join(Farm).filter(Farm.user_id == user.id).order_by(
        FieldVisit.visited_on.desc(), FieldVisit.id.desc()).all()
