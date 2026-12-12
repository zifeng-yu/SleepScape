"""Explicit baseline administration and read-only personal trend projection."""

import hashlib
import os
import stat
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from sleepscape.domain.calendar import dates
from sleepscape.domain.dashboard_dates import require_visible_night, visible_start
from sleepscape.domain.personal_exercise import exercise_day, valid_daily_summary
from sleepscape.domain.personal_trend import calculate_trend, valid_metric_value, validate_baseline
from sleepscape.domain.thyroid import ThyroidHistory
from sleepscape.json_codec import load_unique_json
from sleepscape.services.backup import prepare_optional_schema
from sleepscape.services.trend import RESTING_HR_SOURCES
from sleepscape.storage import personal_trend as store
from sleepscape.storage.ledger import private_directory, read_ledger
from sleepscape.storage.personal_trend import PersonalTrendError
from sleepscape.storage.reader import SUCCESS, DashboardReader

FIELDS = {
    "sleep_avg_hr": (
        ("sleep", "sleep", "average_heart_rate"),
        ("sleep_summaries", "sleep", "average_heart_rate"),
    ),
    "resting_hr": RESTING_HR_SOURCES,
    "hrv_ms": (
        ("hrv", "hrv_daily", "night_average_ms"),
        ("hrv_summaries", "hrv_daily", "night_average_ms"),
    ),
    "stress": (
        ("daily_summaries", "daily_summary", "average_stress"),
        ("stress", "stress_daily", "average_stress"),
    ),
}
TREND_RESOURCES = {"activities"} | {
    resource for fields in FIELDS.values() for resource, _, _ in fields
}


def prepare_personal_trend(settings):
    return prepare_optional_schema(settings, store.available, store.migrate)


def import_baseline(settings, path: Path, expected_sha256: str, *, preview=False):
    """Check the independent file digest before decoding any aggregate data."""
    if not isinstance(expected_sha256, str) or len(expected_sha256) != 64:
        raise PersonalTrendError("personal_trend_checksum_required")
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as stream:
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode) or info.st_size > store.MAX_BYTES:
                raise PersonalTrendError("personal_trend_package_invalid")
            raw = stream.read(store.MAX_BYTES + 1)
    except OSError:
        raise PersonalTrendError("personal_trend_package_unreadable") from None
    if len(raw) > store.MAX_BYTES or hashlib.sha256(raw).hexdigest() != expected_sha256.lower():
        raise PersonalTrendError("personal_trend_checksum_mismatch")
    try:
        package = load_unique_json(raw)
        validate_baseline(package)
    except (ValueError, TypeError, KeyError, RecursionError, OverflowError):
        raise PersonalTrendError("personal_trend_package_invalid") from None
    if package["timezone"] != settings.timezone:
        raise PersonalTrendError("personal_trend_timezone_mismatch")
    return {
        "status": "validated" if preview else store.install(settings.data_dir, package),
        "version": package["version"],
        "digest": package["digest"],
        "file_sha256": expected_sha256.lower(),
        "algorithm": package["algorithm"],
        "references": {
            name: {
                "start": ref["start"],
                "end": ref["end"],
                "valid_days": {k: m["n"] for k, m in ref["metrics"].items()},
            }
            for name in ("non_running", "summer", "extended")
            if (ref := package.get(name)) is not None
        },
    }


def activate_baseline(settings, version: int):
    return store.activate(settings.data_dir, version)


def baseline_status(settings):
    with DashboardReader(settings.data_dir) as reader:
        state, active = store.read_active(reader.connection)
        versions = (
            [
                row[0]
                for row in reader.connection.execute(
                    "SELECT version FROM personal_trend_packages ORDER BY version DESC"
                )
            ]
            if state != "not_initialized"
            else []
        )
    return {
        "status": state,
        "active_version": active["version"] if active else None,
        "versions": versions,
    }


def select_health_metrics(records, attempts, *, day_finished):
    """Apply the same usable-field priority to local baseline inputs and live observations."""
    values = {"sources": {}, "stale": {}}
    for metric, candidates in FIELDS.items():
        if metric == "stress" and not day_finished:
            continue
        for resource, kind, field in candidates:
            row = records.get((resource, kind))
            if row is None:
                continue
            value = row["data"].get(field)
            if not valid_metric_value(metric, value):
                continue
            values[metric] = value
            values["sources"][metric] = f"{resource}.{field}"
            attempt = attempts.get(resource)
            values["stale"][metric] = bool(attempt and attempt["status"] not in SUCCESS)
            break
    return values


def _ended_fetch(row, day, zone):
    return bool(row and datetime.fromisoformat(row["fetched_at"]).astimezone(zone).date() > day)


def _exercise_day(records, activities, attempts, day, today, zone):
    activity_attempt = attempts.get("activities")
    pages = (
        activity_attempt
        and activity_attempt["status"] in SUCCESS
        and activity_attempt["metrics"].get("pagination_complete") is True
        and not any(issue.get("severity") == "error" for issue in activity_attempt["issues"])
        and _ended_fetch(activity_attempt, day, zone)
    )
    summary = records.get(("daily_summaries", "daily_summary"))
    legacy = records.get(("daily", "daily_summary_legacy"))
    full_daily = any(
        row
        and valid_daily_summary(row["data"])
        and _ended_fetch(row, day, zone)
        and attempts.get(resource, {}).get("status") in SUCCESS
        for resource, row in (("daily_summaries", summary), ("daily", legacy))
    )
    return exercise_day(
        activities,
        complete=bool(day < today and pages and full_daily),
        steps=summary["data"].get("steps") if summary else None,
        fallback_steps=legacy["data"].get("steps") if legacy else None,
    )


def _span(reader, first, last, today, zone):
    """One bounded slice from the caller's SQLite snapshot."""
    rows = reader.summaries(first, last, include_heart_rate=True)
    records, activities = defaultdict(dict), defaultdict(list)
    for row in rows:
        if row["resource"] == "activities" and row["kind"] == "activity":
            activities[row["date"]].append(row["data"])
        else:
            records[row["date"]][row["resource"], row["kind"]] = row
    latest = defaultdict(dict)
    for attempt in reader.attempts(first, last):
        resource = attempt["resource"]
        if resource not in TREND_RESOURCES:
            continue
        day = max(first, date.fromisoformat(attempt["start_date"]))
        final = min(last, date.fromisoformat(attempt["end_date"]))
        while day <= final:
            latest[day][resource] = attempt
            day += timedelta(days=1)
    health, exercise = {}, {}
    for day in dates(first, last):
        iso = day.isoformat()
        health[iso] = select_health_metrics(records[iso], latest[day], day_finished=day < today)
        exercise[iso] = _exercise_day(records[iso], activities[iso], latest[day], day, today, zone)
    return health, exercise


def _thyroid_view(data_dir: Path, days: list[dict]) -> dict:
    """A separate private file is optional. Reject it as a whole on any schema error."""
    folder = data_dir / "medical"
    missing = {"state": "not_configured", "samples": []}
    try:
        if not private_directory(folder):
            return missing
        absent = object()
        payload = read_ledger(folder / "thyroid.json", 128 * 1024, missing=absent)
        if payload is absent:
            return missing
        history = ThyroidHistory.model_validate(payload)
    except (OSError, ValueError, RecursionError, OverflowError):
        return {"state": "invalid", "samples": []}
    return {"state": "available", "samples": history.project(days)}


def personal_trend_view(settings, end=None, days=30):
    zone = ZoneInfo(settings.timezone)
    today = datetime.now(zone).date()
    end = end or today
    if end > today or days not in (30, 90):
        raise PersonalTrendError("invalid_personal_trend_window")
    cutoff = settings.dashboard_start_date
    require_visible_night(end, cutoff)
    start = visible_start(end - timedelta(days=days - 1), cutoff)
    event_date = settings.personal_trend_event_date
    if event_date and (event_date > end or (cutoff and event_date < cutoff)):
        event_date = None
    # Six warm-up days for the first rolling median plus 28 exercise background days.
    spans = [(visible_start(start - timedelta(days=34), cutoff), end)]
    if event_date:
        left = visible_start(event_date - timedelta(days=35), cutoff)
        right = min(event_date + timedelta(days=4), end)
        if right < spans[0][0]:
            spans.append((left, right))
        else:
            spans[0] = (min(left, spans[0][0]), end)
    health, exercise = {}, {}
    with DashboardReader(settings.data_dir) as reader:
        try:
            state, package = store.read_active(reader.connection)
            if package and "non_running" not in package:
                state = "missing_non_running"
            if package and package["timezone"] != settings.timezone:
                state, package = "incompatible", None
        except PersonalTrendError:
            state, package = "incompatible", None
        for left, right in spans:
            while left <= right and reader.present:
                through = min(right, left + timedelta(days=122))
                h, e = _span(reader, left, through, today, zone)
                health.update(h)
                exercise.update(e)
                left = through + timedelta(days=1)
        data_as_of = reader.data_as_of()
    result = calculate_trend(
        health,
        exercise,
        package,
        start=start,
        end=end,
        today=today,
        event_date=event_date,
        display_start=cutoff,
    )
    return {
        **result,
        "thyroid": _thyroid_view(settings.data_dir, result["days"] + result["event_days"]),
        "timezone": settings.timezone,
        "generated_at": datetime.now(UTC).isoformat(),
        "data_as_of": data_as_of,
        "window": {
            "start": start.isoformat(),
            "end": end.isoformat(),
            "days": (end - start).days + 1,
            "requested_days": days,
        },
        "today": today.isoformat(),
        "display_start": cutoff.isoformat() if cutoff else None,
        "baseline_state": state,
        "baseline_version": package["version"] if package else None,
        "event": {
            "date": event_date.isoformat(),
            "label": settings.personal_trend_event_label or "时间标记",
        }
        if event_date
        else None,
    }
