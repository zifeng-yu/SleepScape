"""Summarize a local activity day for personal comparisons."""

from math import isfinite

from sleepscape.domain.personal_trend import valid_metric_value

RUN_TYPES = {"running", "track_running", "treadmill_running", "trail_running", "indoor_running"}


def _nonnegative(value):
    return type(value) in (int, float) and isfinite(value) and value >= 0


def _valid_steps(value):
    return _nonnegative(value) and int(value) == value


def valid_daily_summary(data):
    return data.get("includes_wellness_data") is not False and (
        _valid_steps(data.get("steps"))
        or valid_metric_value("stress", data.get("average_stress"))
        or _nonnegative(data.get("wellness_duration_seconds"))
    )


def exercise_day(activities, *, complete: bool, steps, fallback_steps=None):
    result = {
        "complete": False,
        "steps": next((int(v) for v in (steps, fallback_steps) if _valid_steps(v)), None),
        "run_km": None,
        "run_count": None,
        "other_minutes": None,
    }
    if not complete or any(not activity.get("sport_type") for activity in activities):
        return result
    distances = [a.get("distance_meters") for a in activities if a["sport_type"] in RUN_TYPES]
    durations = [a.get("duration_seconds") for a in activities if a["sport_type"] not in RUN_TYPES]
    result["run_count"] = len(distances)
    if all(_nonnegative(v) and v > 0 for v in distances):
        result["run_km"] = sum(distances) / 1000
    if all(_nonnegative(v) for v in durations):
        result["other_minutes"] = sum(durations) / 60
    result["complete"] = True
    return result
