import logging
from typing import Optional
from shapely.geometry import shape
from sqlalchemy.orm import Session

from app.models import ZoneStat, StressResult, Zone
from app.config import settings

logger = logging.getLogger(__name__)

SEVERITY_TABLE = {
    "NO_STRESS": "z > threshold (no anomaly)",
    "LOW": "threshold >= z > threshold - 0.5",
    "MODERATE": "threshold - 0.5 >= z > threshold - 1.5",
    "HIGH": "z <= threshold - 1.5",
    "UNDETERMINED": "insufficient data or no valid pixels",
}


def classify_severity(z_score: Optional[float], relative_deviation: Optional[float],
                      baseline_sufficient: bool) -> tuple:
    if z_score is None and relative_deviation is None:
        return False, "UNDETERMINED"

    threshold = settings.Z_SCORE_THRESHOLD
    rel_threshold = settings.RELATIVE_DEVIATION_THRESHOLD

    is_anomalous = False
    if z_score is not None and z_score <= threshold:
        is_anomalous = True
    if relative_deviation is not None and relative_deviation <= rel_threshold:
        is_anomalous = True

    if not is_anomalous:
        return False, "NO_STRESS"

    if z_score is not None and baseline_sufficient:
        if z_score > threshold:
            severity = "NO_STRESS"
        elif z_score > threshold - 0.5:
            severity = "LOW"
        elif z_score > threshold - 1.5:
            severity = "MODERATE"
        else:
            severity = "HIGH"
    elif relative_deviation is not None:
        if relative_deviation > rel_threshold:
            severity = "NO_STRESS"
        elif relative_deviation > rel_threshold - 0.05:
            severity = "LOW"
        elif relative_deviation > rel_threshold - 0.15:
            severity = "MODERATE"
        else:
            severity = "HIGH"
    else:
        severity = "UNDETERMINED"

    return is_anomalous, severity


def compute_baselines(db: Session, zone_id: int, index_type: str, exclude_obs_id: int = None) -> dict:
    query = db.query(ZoneStat).filter(
        ZoneStat.zone_id == zone_id,
        ZoneStat.index_type == index_type,
        ZoneStat.mean.isnot(None),
    )
    if exclude_obs_id:
        query = query.filter(ZoneStat.observation_id != exclude_obs_id)

    stats = query.all()

    if len(stats) < settings.MIN_BASELINE_SAMPLES:
        return {"status": "INSUFFICIENT", "mean": None, "std": None, "count": len(stats)}

    means = [s.mean for s in stats]
    import numpy as np
    return {
        "status": "SUFFICIENT",
        "mean": float(np.mean(means)),
        "std": float(np.std(means)),
        "count": len(stats),
    }


def evaluate_zone(db: Session, zone_id: int, observation_id: int,
                   current_stats: dict, field_medians: dict) -> list:
    results = []
    for index_type in ["NDVI", "NDWI"]:
        stat = current_stats.get(index_type)
        if not stat or stat["mean"] is None:
            results.append({
                "index_type": index_type,
                "z_score": None,
                "relative_deviation": None,
                "is_anomalous": False,
                "severity": "UNDETERMINED",
            })
            continue

        baseline = compute_baselines(db, zone_id, index_type, exclude_obs_id=observation_id)
        baseline_sufficient = baseline["status"] == "SUFFICIENT"

        z_score = None
        if baseline_sufficient:
            std = max(baseline["std"], settings.BASELINE_STD_FLOOR)
            z_score = (stat["mean"] - baseline["mean"]) / std

        field_median = field_medians.get(index_type)
        relative_deviation = None
        if field_median is not None and field_median != 0:
            relative_deviation = (stat["mean"] - field_median) / abs(field_median)

        is_anomalous, severity = classify_severity(z_score, relative_deviation, baseline_sufficient)

        results.append({
            "index_type": index_type,
            "z_score": z_score,
            "relative_deviation": relative_deviation,
            "is_anomalous": is_anomalous,
            "severity": severity,
        })

    return results


def describe_ndvi_value(val: Optional[float]) -> str:
    """Return a plain-language explanation of an NDVI reading for farmers."""
    if val is None:
        return "No clear reading available (possible clouds or shadow)."
    if val >= 0.65:
        return "Dense, healthy green crop canopy."
    if val >= 0.45:
        return "Moderate greenness — crop is growing steadily."
    if val >= 0.25:
        return "Light vegetation — young crop, sparse cover, or mild stress."
    if val >= 0.10:
        return "Very sparse greenness — bare soil, early stage, or possible stress."
    return "Mostly bare soil, harvested land, or water/non-crop surface."


def describe_ndwi_value(val: Optional[float]) -> str:
    """Return a plain-language explanation of a Gao NDWI canopy moisture reading."""
    if val is None:
        return "No clear moisture reading available."
    if val >= 0.25:
        return "Good moisture level inside the plant leaves."
    if val >= 0.05:
        return "Normal to moderate leaf moisture."
    if val >= -0.10:
        return "Slightly dry leaves — worth checking soil moisture soon."
    return "Low leaf moisture signal — possible heat or water deficit."


def describe_position(geometry: Optional[dict], bounds: Optional[tuple]) -> str:
    """Say where a zone sits in the field, e.g. "North-west corner"."""
    if not geometry or not bounds:
        return ""
    left, bottom, right, top = bounds
    centre = shape(geometry).centroid
    across = (centre.x - left) / (right - left) if right > left else 0.5
    up = (centre.y - bottom) / (top - bottom) if top > bottom else 0.5
    north_south = "north" if up > 2 / 3 else "south" if up < 1 / 3 else ""
    east_west = "east" if across > 2 / 3 else "west" if across < 1 / 3 else ""
    if north_south and east_west:
        return f"{north_south}-{east_west} corner".capitalize()
    if north_south or east_west:
        return f"{north_south or east_west} side".capitalize()
    return "Middle of the field"


def generate_farm_summary(
    crop_type: str,
    zone_data: list,
    valid_pixel_ratio: Optional[float] = None,
    cloud_cover: Optional[float] = None,
) -> dict:
    """Build a farmer-friendly, SRDS-compliant plain-language summary alongside technical metrics.

    Follows SRDS Table 3.8 (provenance) and SF-02/SF-03 (hypotheses only, no confirmed diagnoses
    or chemical dosage recommendations).
    """
    crop_type = "crop" if crop_type.lower() == "other" else crop_type.lower()
    counts = {"NO_STRESS": 0, "LOW": 0, "MODERATE": 0, "HIGH": 0, "UNDETERMINED": 0}
    ndvi_means = []
    ndwi_means = []
    flagged_zones = []

    boxes = [shape(zd["geometry"]).bounds for zd in zone_data if zd.get("geometry")]
    field_bounds = (min(b[0] for b in boxes), min(b[1] for b in boxes),
                    max(b[2] for b in boxes), max(b[3] for b in boxes)) if boxes else None

    sev_rank = {"HIGH": 4, "MODERATE": 3, "LOW": 2, "UNDETERMINED": 1, "NO_STRESS": 0}

    for zd in zone_data:
        ns = zd.get("ndvi_stress")
        ws = zd.get("ndwi_stress")
        ndvi_stat = zd.get("ndvi")
        ndwi_stat = zd.get("ndwi")

        n_sev = ns.severity if ns else "UNDETERMINED"
        w_sev = ws.severity if ws else "UNDETERMINED"
        worst_sev = n_sev if sev_rank.get(n_sev, 0) >= sev_rank.get(w_sev, 0) else w_sev
        counts[worst_sev] = counts.get(worst_sev, 0) + 1

        if ndvi_stat and ndvi_stat.mean is not None:
            ndvi_means.append(ndvi_stat.mean)
        if ndwi_stat and ndwi_stat.mean is not None:
            ndwi_means.append(ndwi_stat.mean)

        if worst_sev in ("HIGH", "MODERATE", "LOW"):
            reasons = []
            if n_sev in ("HIGH", "MODERATE", "LOW"):
                reasons.append("less green")
            if w_sev in ("HIGH", "MODERATE", "LOW"):
                reasons.append("drier leaves")
            flagged_zones.append({
                "code": zd["zone"].code,
                "area_ha": round(zd["zone"].area_ha, 2),
                "severity": worst_sev,
                "reason": " and ".join(reasons).capitalize(),
                "where": describe_position(zd.get("geometry"), field_bounds),
            })

    flagged_zones.sort(key=lambda z: (-sev_rank.get(z["severity"], 0), -z["area_ha"]))
    total = len(zone_data)
    avg_ndvi = float(sum(ndvi_means) / len(ndvi_means)) if ndvi_means else None
    avg_ndwi = float(sum(ndwi_means) / len(ndwi_means)) if ndwi_means else None

    def spots(n):
        return f"{n} spot{'s' if n != 1 else ''}"

    if total == 0 or counts["UNDETERMINED"] == total:
        overall_level = "UNDETERMINED"
        overall_label = "No clear view"
        headline = "We could not see your field clearly enough to judge the crop."
        subline = "Clouds or shadows likely covered it. Please check again in about 5 days."
    elif counts["HIGH"] > 0:
        overall_level = "HIGH"
        overall_label = "Needs checking now"
        headline = f"{spots(counts['HIGH'])} in your {crop_type} field look{'s' if counts['HIGH'] == 1 else ''} much weaker than expected."
        subline = "Walk there first. The numbers on the map show where to go."
    elif counts["MODERATE"] > 0:
        overall_level = "MODERATE"
        overall_label = "Some areas need attention"
        headline = f"{spots(counts['MODERATE'])} in your {crop_type} field look{'s' if counts['MODERATE'] == 1 else ''} weaker than expected."
        subline = "Checking early can stop a small problem from growing."
    elif counts["LOW"] > 0:
        overall_level = "LOW"
        overall_label = "Mostly healthy"
        headline = f"Your {crop_type} looks mostly healthy, with {spots(counts['LOW'])} to keep an eye on."
        subline = "Take a quick look there on your next field walk."
    elif counts["UNDETERMINED"] > 0:
        overall_level = "NO_STRESS"
        overall_label = "Looking healthy"
        headline = f"Your {crop_type} looks healthy in the parts we could see."
        subline = "Some of the field was hidden by clouds or shadows."
    else:
        overall_level = "NO_STRESS"
        overall_label = "Looking healthy"
        headline = f"Your {crop_type} looks healthy across the whole field."
        subline = "We found no weak or dry spots in this satellite picture."

    has_ndvi_alert = any(zd.get("ndvi_stress") and zd["ndvi_stress"].is_anomalous for zd in zone_data)
    has_ndwi_alert = any(zd.get("ndwi_stress") and zd["ndwi_stress"].is_anomalous for zd in zone_data)

    possible_causes = []
    if has_ndwi_alert:
        possible_causes.append("Possible uneven irrigation, blocked water channel, or dry soil patch.")
        possible_causes.append("Possible heat stress affecting canopy moisture.")
    if has_ndvi_alert:
        possible_causes.append("Possible localized nutrient gap, early pest/disease pressure, or weed patch.")
        possible_causes.append("Possible waterlogging or root stress if low-lying spots are wet.")
    if not possible_causes and overall_level == "UNDETERMINED":
        possible_causes.append("Cloud cover, haze, or shadow reduced usable satellite measurements.")
    elif not possible_causes:
        possible_causes.append("No major stress pattern detected; minor differences can be natural crop growth stages.")

    next_steps = []
    if flagged_zones:
        where = "the numbered spots, starting with number 1" if len(flagged_zones) > 1 else "spot 1 on the map"
        next_steps.append(f"Walk to {where}. Compare the plants with a healthy part of the field.")
        if has_ndwi_alert:
            next_steps.append("Feel the soil and check that water is reaching the dry spots before you change your watering.")
        if has_ndvi_alert:
            next_steps.append("Look under the leaves and around the stems for insects, disease or gaps in the crop.")
        next_steps.append("If a spot is still weak at the next check, ask a local agriculture officer.")
    elif overall_level == "UNDETERMINED":
        next_steps.append("Run the check again in about 5 days, when the satellite passes over again.")
        next_steps.append("Until then, take a quick walk through the field yourself.")
    else:
        next_steps.append("Carry on with your normal watering and field walks.")
        next_steps.append("Run the check again in about 5 days to see any changes.")

    vpr = valid_pixel_ratio if valid_pixel_ratio is not None else 0.0
    if vpr >= 0.85 and (cloud_cover is None or cloud_cover <= 20):
        confidence_level = "high"
        confidence_label = "Clear picture"
        confidence_note = f"{vpr * 100:.0f}% of your field could be seen clearly."
    elif vpr >= 0.50:
        confidence_level = "medium"
        confidence_label = "Partly clear picture"
        confidence_note = f"{vpr * 100:.0f}% of your field could be seen clearly, so check on foot before you act."
    else:
        confidence_level = "low"
        confidence_label = "Unclear picture"
        confidence_note = f"Only {vpr * 100:.0f}% of your field could be seen clearly, so do not rely on this result alone."

    healthy_pct = round((counts["NO_STRESS"] / total) * 100) if total else 0
    watch_pct = round((counts["LOW"] / total) * 100) if total else 0
    alert_pct = round(((counts["MODERATE"] + counts["HIGH"]) / total) * 100) if total else 0
    undet_pct = max(0, 100 - healthy_pct - watch_pct - alert_pct) if total else 0

    return {
        "overall_level": overall_level,
        "overall_label": overall_label,
        "headline": headline,
        "subline": subline,
        "total_zones": total,
        "counts": counts,
        "bars": {
            "healthy_pct": healthy_pct,
            "watch_pct": watch_pct,
            "alert_pct": alert_pct,
            "undet_pct": undet_pct,
        },
        "avg_ndvi": avg_ndvi,
        "avg_ndwi": avg_ndwi,
        "ndvi_plain": describe_ndvi_value(avg_ndvi),
        "ndwi_plain": describe_ndwi_value(avg_ndwi),
        "priority_zones": flagged_zones[:5],
        "flagged_total": len(flagged_zones),
        "possible_causes": possible_causes,
        "next_steps": next_steps,
        "confidence_level": confidence_level,
        "confidence_label": confidence_label,
        "confidence_note": confidence_note,
    }
