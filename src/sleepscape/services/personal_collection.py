"""Explicit workstation-only collection of historical baseline inputs.

Only daily whitelisted values leave the adapter in persisted files. Each successful
week is a checkpoint. Neither the daily scheduler nor dashboard calls this use case.
"""

import csv
import os
import tempfile
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from sleepscape.adapters.catalog import daily_request, range_request
from sleepscape.adapters.garmin import GarminError, GarminGateway
from sleepscape.domain.normalize import normalize
from sleepscape.domain.personal_exercise import exercise_day, valid_daily_summary
from sleepscape.services.collection import collection_lock, fetch_activity_pages
from sleepscape.storage.daily_runtime import cooldown, defer_until
from sleepscape.storage.ledger import private_directory
from sleepscape.storage.reports import read_private_json, write_private_json
from sleepscape.storage.usage import require_capacity

DAY = timedelta(days=1)
HEALTH_FIELDS = ["date", "sleep_avg_hr", "resting_hr", "hrv_ms", "stress"]
EXERCISE_FIELDS = ["date", "complete", "run_count", "run_km", "other_minutes", "steps"]


def _week(settings, gateway, start, end):
    days = [start + i * DAY for i in range((end - start).days + 1)]
    health = {d.isoformat(): {"date": d.isoformat()} for d in days}
    summaries, activities = {}, defaultdict(list)

    def records(q):
        require_capacity(settings.data_dir, "write")
        result = (
            fetch_activity_pages(gateway, q, settings.data_dir)
            if q.resource == "activities"
            else gateway.fetch(q)
        )
        batch = normalize(q, result.payload, settings.timezone)
        if batch.metrics.get("payload_shape_valid") is False or any(
            issue["severity"] == "error" for issue in batch.issues
        ):
            raise ValueError("personal_source_invalid")
        return batch.records

    for resource, kind, source, dest in (
        ("sleep_summaries", "sleep", "average_heart_rate", "sleep_avg_hr"),
        ("hrv_summaries", "hrv_daily", "night_average_ms", "hrv_ms"),
        ("stress", "stress_daily", "average_stress", "stress"),
    ):
        for r in records(range_request(resource, start, end)):
            if r["kind"] == kind and r["date"] in health:
                health[r["date"]][dest] = r["data"].get(source)

    for r in records(range_request("daily_summaries", start, end)):
        if r["kind"] == "daily_summary" and r["date"] in health:
            summaries[r["date"]] = r["data"]
            if r["data"].get("average_stress") is not None:
                health[r["date"]]["stress"] = r["data"]["average_stress"]
    legacy = {}
    for d in days:
        for r in records(daily_request("daily", d)):
            if r["kind"] == "daily_summary_legacy" and r["date"] == d.isoformat():
                legacy[r["date"]] = r["data"]
                health[r["date"]]["resting_hr"] = r["data"].get("resting_heart_rate")
    for r in records(range_request("activities", start, end)):
        if r["kind"] == "activity":
            if r["date"] not in health:
                raise ValueError("personal_activity_date_invalid")
            activities[r["date"]].append(r["data"])

    exercise = []
    for iso in health:
        summary = summaries.get(iso, {})
        steps = summary.get("steps")
        alternate = legacy.get(iso, {})
        day = exercise_day(
            activities[iso],
            complete=valid_daily_summary(summary) or valid_daily_summary(alternate),
            steps=steps if steps is not None else alternate.get("steps"),
        )
        exercise.append({"date": iso, **day, "complete": int(day["complete"])})
    return {"health": list(health.values()), "exercise": exercise}


def _export_csv(path, fields, rows):
    with tempfile.NamedTemporaryFile(
        mode="w", dir=path.parent, encoding="utf-8", newline="", delete=False
    ) as f:
        temporary = Path(f.name)
        try:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
            f.flush()
            os.fsync(f.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def collect_baseline_inputs(settings, start: date, end: date, *, refresh=False):
    today = datetime.now(ZoneInfo(settings.timezone)).date()
    if end >= today or start > end or (end - start).days >= 730:
        raise ValueError("personal_collection_window_invalid")
    root = settings.data_dir / "reports" / "personal-trend"
    target = root / f"{start}_{end}"
    with collection_lock(settings.data_dir):
        require_capacity(settings.data_dir, "write")
        for directory in (root.parent, root, target, root / "weeks"):
            private_directory(directory, create=True)
        weeks = []
        first = start
        with GarminGateway(settings) as gateway:
            while first <= end:
                last = min(first + 6 * DAY, end)
                cache = root / "weeks" / f"{first}_{last}.json"
                if cache.is_file() and not refresh:
                    week = read_private_json(cache, max_bytes=32000)
                else:
                    until = cooldown(settings.data_dir)
                    if until and until > datetime.now(UTC):
                        raise ValueError("retry_after_wait_still_active")
                    try:
                        week = _week(settings, gateway, first, last)
                    except GarminError as exc:
                        if exc.retry_after_seconds is not None:
                            defer_until(
                                settings.data_dir,
                                (
                                    datetime.now(UTC) + timedelta(seconds=exc.retry_after_seconds)
                                ).isoformat(),
                            )
                        raise
                    require_capacity(settings.data_dir, "write")
                    write_private_json(cache, week)
                weeks.append(week)
                first = last + DAY
        for key, name, fields in (
            ("health", "daily.csv", HEALTH_FIELDS),
            ("exercise", "exercise-days.csv", EXERCISE_FIELDS),
        ):
            _export_csv(target / name, fields, (r for w in weeks for r in w[key]))
    return {
        "status": "collected",
        "start": start.isoformat(),
        "end": end.isoformat(),
        "days": (end - start).days + 1,
    }
