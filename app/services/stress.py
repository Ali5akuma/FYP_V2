import logging
from typing import Optional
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
