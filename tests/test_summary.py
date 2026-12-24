from types import SimpleNamespace

import pytest

from app.services.stress import describe_position, generate_farm_summary


def square(x, y):
    return {"type": "Polygon", "coordinates": [[[x, y], [x + 1, y], [x + 1, y + 1], [x, y + 1], [x, y]]]}


def field(*levels):
    """A 3 x 3 field. Each level is the NDVI severity of one zone, from the south-west, row by row."""
    levels = list(levels) + ["NO_STRESS"] * (9 - len(levels))
    zones = []
    for i, level in enumerate(levels):
        reading = SimpleNamespace(mean=None if level == "UNDETERMINED" else 0.5)
        zones.append({"zone": SimpleNamespace(code=f"Z{i + 1:03d}", area_ha=1.0), "geometry": square(i % 3, i // 3),
                      "ndvi": reading, "ndwi": reading,
                      "ndvi_stress": SimpleNamespace(severity=level, is_anomalous=level in ("LOW", "MODERATE", "HIGH")),
                      "ndwi_stress": SimpleNamespace(severity="UNDETERMINED" if level == "UNDETERMINED" else "NO_STRESS",
                                                     is_anomalous=False)})
    return zones


@pytest.mark.parametrize("x,y,expected", [(0, 2, "North-west corner"), (1, 2, "North side"), (2, 0, "South-east corner"),
                                          (0, 1, "West side"), (1, 1, "Middle of the field")])
def test_position(x, y, expected):
    assert describe_position(square(x, y), (0, 0, 3, 3)) == expected


@pytest.mark.parametrize("levels,level,headline", [
    ([], "NO_STRESS", "Your wheat looks healthy across the whole field."),
    (["UNDETERMINED"], "NO_STRESS", "Your wheat looks healthy in the parts we could see."),
    (["LOW"], "LOW", "Your wheat looks mostly healthy, with 1 spot to keep an eye on."),
    (["MODERATE"], "MODERATE", "1 spot in your wheat field looks weaker than expected."),
    (["MODERATE", "HIGH", "HIGH"], "HIGH", "2 spots in your wheat field look much weaker than expected."),
    (["UNDETERMINED"] * 9, "UNDETERMINED", "We could not see your field clearly enough to judge the crop."),
])
def test_headline(levels, level, headline):
    summary = generate_farm_summary("Wheat", field(*levels), 0.95, 5)
    assert (summary["overall_level"], summary["headline"]) == (level, headline)


def test_worst_spots_come_first_and_the_rest_are_counted():
    summary = generate_farm_summary("other", field(*["LOW"] * 6, "HIGH"), 0.95, 5)
    first = summary["priority_zones"][0]
    assert (first["code"], first["where"], first["reason"]) == ("Z007", "North-west corner", "Less green")
    assert len(summary["priority_zones"]) == 5 and summary["flagged_total"] == 7
    assert "your crop field" in summary["headline"]


def test_farmer_text_has_no_jargon():
    for levels in ([], ["LOW"], ["MODERATE"], ["HIGH"], ["UNDETERMINED"] * 9):
        s = generate_farm_summary("wheat", field(*levels), 0.6, 30)
        text = " ".join([s["overall_label"], s["headline"], s["subline"], s["confidence_note"], *s["next_steps"],
                         *(z["reason"] for z in s["priority_zones"])])
        assert not any(word in text for word in ("NDVI", "NDWI", "pixel", "zone", "Z00", "Sentinel"))
