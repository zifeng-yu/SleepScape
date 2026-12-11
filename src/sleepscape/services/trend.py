"""Read-only physiological trend projection and explicit derived-segment maintenance.

Native daily metrics are reused from the existing normalized warehouse. The only
new persisted data is the optional ``daily_hr_segments`` derived table; GET never
migrates, collects or calls the network.
"""

import hashlib
import json
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sleepscape.domain.hr_segments import daily_segments
from sleepscape.services.backup import backup_and_check_restore
from sleepscape.storage import trend as trend_storage
from sleepscape.storage.reader import DashboardReader, StorageReadError
from sleepscape.storage.repository import Repository
from sleepscape.storage.usage import require_capacity

MAX_DAYS = 131
RUN_TYPES = {"running", "track_running", "treadmill_running", "trail_running", "indoor_running"}
DISCLAIMER = "观察性时间关联，非因果证明；设备估算用于个人观测，非诊断或治疗建议。"


def prepare_trend(settings) -> dict:
    directory = settings.data_dir
    with DashboardReader(directory) as reader:
        if reader.present and trend_storage.available(reader.connection):
            return {"status": "already_initialized"}
        new_database = not reader.present
    if new_database:
        require_capacity(directory, "write")
        with Repository(directory):
            pass
    backup_and_check_restore(settings)
    trend_storage.migrate(directory)
    return {"status": "initialized", "backup_verified": True}


def _ms(value: str) -> int:
    return int(datetime.fromisoformat(value).timestamp() * 1000)


def _day_inputs(reader: DashboardReader, day: date, timezone: str):
    zone = ZoneInfo(timezone)
    start = datetime.combine(day, time.min, zone).astimezone(UTC)
    end = (datetime.combine(day, time.min, zone) + timedelta(days=1)).astimezone(UTC)
    points = []
    for row in reader.samples(start, end):
        if row["kind"] == "heart_rate_sample" and row["timestamp"]:
            moment = datetime.fromisoformat(row["timestamp"])
            if start <= moment < end:
                points.append((int(moment.timestamp() * 1000), row["data"].get("bpm")))
    sleep_windows = []
    for row in reader.summaries(day, day + timedelta(days=1)):
        if row["kind"] != "sleep" or row["resource"] not in {"sleep", "sleep_summaries"}:
            continue
        begin, finish = row["data"].get("start_at"), row["data"].get("end_at")
        if begin and finish:
            sleep_windows.append((_ms(begin), _ms(finish)))
    activity_windows = []
    for row in reader.events(start, end):
        if row["kind"] != "activity":
            continue
        begin, finish = row["data"].get("start_at"), row["data"].get("end_at")
        if begin and finish:
            activity_windows.append((_ms(begin), _ms(finish)))
    fingerprint = hashlib.sha256(
        json.dumps(
            {
                "samples": points,
                "sleep": sorted(sleep_windows),
                "activity": sorted(activity_windows),
            },
            sort_keys=True,
        ).encode()
    ).hexdigest()
    return points, sleep_windows, activity_windows, fingerprint


def update_trend(settings, days: list[date]) -> dict:
    return _update_segments(settings, days)


def refresh_daily_trend(settings, run_id: str | None, today: date) -> dict:
    return _update_segments(settings, [], run_id=run_id, today=today)


def _update_segments(settings, days, *, run_id=None, today=None) -> dict:
    """Compute derived segments for explicit days from existing warehouse records."""
    if not trend_storage.prepared(settings.data_dir):
        return {"status": "not_initialized", "updated": 0}
    updated, missing = 0, []
    snapshot_at = datetime.now(UTC)
    with DashboardReader(settings.data_dir) as reader:
        if reader.connection is None:
            raise StorageReadError("trend_source_unavailable")
        if today is not None:
            days = trend_storage.daily_refresh_dates(
                reader.connection, run_id, today, ZoneInfo(settings.timezone)
            )
        for day in days:
            points, sleep_windows, activity_windows, fingerprint = _day_inputs(
                reader, day, settings.timezone
            )
            if not points:
                missing.append(day.isoformat())
                if today is None:
                    continue
            segments = daily_segments(points, sleep_windows, activity_windows)
            trend_storage.save(
                settings.data_dir, day, segments, fingerprint, snapshot_at=snapshot_at
            )
            updated += 1
    return {"status": "updated", "updated": updated, "missing_samples": missing}


def backfill_trend(settings, start: date, end: date) -> dict:
    """Explicit bounded backfill from already-collected records; no network access."""
    if start > end or (end - start).days >= MAX_DAYS:
        raise ValueError("invalid_trend_window")
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    result = update_trend(settings, days)
    return {**result, "window": {"start": start.isoformat(), "end": end.isoformat()}}


def _latest(rows: list[dict]) -> dict:
    """Latest record per (date, kind), preferring the detailed sleep resource."""
    chosen: dict[tuple[str, str], dict] = {}
    for row in rows:
        key = (row["date"], row["kind"])
        current = chosen.get(key)
        if current is None:
            chosen[key] = row
            continue
        if row["kind"] == "sleep" and row["resource"] != current["resource"]:
            if row["resource"] == "sleep":
                chosen[key] = row
                continue
            if current["resource"] == "sleep":
                continue
        if (row["fetched_at"], row["key"]) >= (current["fetched_at"], current["key"]):
            chosen[key] = row
    return chosen


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def trend_view(settings, end: date | None = None, days: int = MAX_DAYS) -> dict:
    if not 1 <= days <= MAX_DAYS:
        raise ValueError("invalid_trend_window")
    zone = ZoneInfo(settings.timezone)
    with DashboardReader(settings.data_dir) as reader:
        if reader.connection is None:
            raise StorageReadError("trend_source_unavailable")
        if end is None:
            latest_night = reader.night_bounds()[1]
            end = date.fromisoformat(latest_night) if latest_night else datetime.now(zone).date()
        start = end - timedelta(days=days - 1)
        display_start = settings.dashboard_start_date
        if display_start and start < display_start:
            start = display_start
        rows = (
            reader.summaries(start, end, MAX_DAYS, include_heart_rate=True) if start <= end else []
        )
        segments_state = "available"
        try:
            segments = (
                trend_storage.read_window(reader.connection, start, end) if start <= end else {}
            )
        except trend_storage.TrendStorageError as exc:
            if exc.code != "trend_not_initialized":
                raise
            segments, segments_state = {}, "not_initialized"
        data_as_of = reader.data_as_of()
    latest = _latest(rows)
    loads: dict[str, float] = {}
    runs: dict[str, float] = {}
    run_seconds: dict[str, float] = {}
    run_hr_seconds: dict[str, float] = {}
    for row in rows:
        if row["kind"] != "activity" or not row["date"]:
            continue
        data = row["data"]
        load = _number(data.get("training_load"))
        if load is not None:
            loads[row["date"]] = loads.get(row["date"], 0.0) + load
        if data.get("sport_type") in RUN_TYPES:
            distance = _number(data.get("distance_meters"))
            if distance is not None:
                runs[row["date"]] = runs.get(row["date"], 0.0) + distance / 1000
            seconds = _number(data.get("duration_seconds"))
            hr = _number(data.get("average_heart_rate"))
            if seconds is not None and seconds > 0:
                run_seconds[row["date"]] = run_seconds.get(row["date"], 0.0) + seconds
                if hr is not None:
                    run_hr_seconds[row["date"]] = (
                        run_hr_seconds.get(row["date"], 0.0) + hr * seconds
                    )
    today = datetime.now(zone).date()
    result = []
    day = start
    while day <= end:
        iso = day.isoformat()
        daily = latest.get((iso, "daily_summary"), {}).get("data", {})
        legacy = latest.get((iso, "daily_summary_legacy"), {}).get("data", {})
        sleep = latest.get((iso, "sleep"), {}).get("data", {})
        hrv = latest.get((iso, "hrv_daily"), {}).get("data", {})
        stress = latest.get((iso, "stress_daily"), {}).get("data", {})
        segment = segments.get(iso, {})
        heart = latest.get((iso, "heart_rate_daily"), {})
        resting = next(
            (
                value
                for value in (
                    _number(legacy.get("resting_heart_rate")),
                    _number(heart.get("data", {}).get("resting_bpm")),
                )
                if value is not None and value > 0
            ),
            None,
        )
        if segment and heart and day < today:
            fetched = datetime.fromisoformat(heart["fetched_at"])
            refreshed = fetched.astimezone(zone).date() > day and fetched <= datetime.fromisoformat(
                segment["computed_at"]
            )
            if not refreshed:
                segment = {}
        else:
            segment = {}
        has_daily = (iso, "daily_summary") in latest or "steps" in legacy
        result.append(
            {
                "date": iso,
                "resting_hr": resting,
                "sleep_hr": _number(sleep.get("average_heart_rate")),
                "nonexercise_hr": _number(segment.get("nonexercise_avg")),
                "nonexercise_n": segment.get("nonexercise_n"),
                "hrv_ms": _number(hrv.get("night_average_ms")),
                "stress": _number(daily.get("average_stress"))
                if _number(daily.get("average_stress")) is not None
                else _number(stress.get("average_stress")),
                "sleep_score": _number(sleep.get("sleep_score")),
                "body_battery_charged": _number(daily.get("body_battery_charged")),
                "training_load": round(loads[iso], 1)
                if iso in loads
                else (0.0 if has_daily else None),
                "run_km": round(runs[iso], 1) if iso in runs else (0.0 if has_daily else None),
                "awake_count": _number(sleep.get("awake_count")),
                "run_avg_hr": round(run_hr_seconds[iso] / run_seconds[iso], 1)
                if run_seconds.get(iso, 0) > 0 and run_hr_seconds.get(iso, 0) > 0
                else None,
                "run_pace": round((run_seconds[iso] / 60) / runs[iso], 1)
                if run_seconds.get(iso, 0) > 0 and runs.get(iso)
                else None,
            }
        )
        day += timedelta(days=1)
    return {
        "contract_version": "1",
        "timezone": settings.timezone,
        "generated_at": datetime.now(UTC).isoformat(),
        "data_as_of": data_as_of,
        "quality": [] if segments_state == "available" else ["trend_segments_not_initialized"],
        "window": {"start": start.isoformat(), "end": end.isoformat(), "days": len(result)},
        "segments_state": segments_state,
        "disclaimer": DISCLAIMER,
        "days": result,
    }
