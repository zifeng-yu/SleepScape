"""Explicit workstation-only collection of historical baseline inputs.

Only daily whitelisted values leave the adapter in persisted files. Each successful
week is a checkpoint. Neither the daily scheduler nor dashboard calls this use case.
"""

import csv
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from sleepscape.adapters.catalog import daily_request, range_request
from sleepscape.adapters.garmin import GarminError, GarminGateway
from sleepscape.domain.calendar import dates
from sleepscape.domain.normalize import normalize
from sleepscape.domain.personal_exercise import exercise_day, valid_daily_summary
from sleepscape.domain.personal_trend import METRICS
from sleepscape.services.collection import collection_lock, fetch_activity_pages
from sleepscape.services.personal_trend import select_health_metrics
from sleepscape.storage.daily_runtime import cooldown, defer_until
from sleepscape.storage.ledger import private_directory
from sleepscape.storage.reports import private_text_output, read_private_json, write_private_json
from sleepscape.storage.usage import require_capacity

DAY = timedelta(days=1)
HEALTH_FIELDS = ["date", *METRICS]
EXERCISE_FIELDS = ["date", "complete", "run_count", "run_km", "other_minutes", "steps"]


def _week(settings, gateway, start, end):
    days = dates(start, end)
    summaries = {d.isoformat(): {} for d in days}
    activities = defaultdict(list)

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

    requests = [
        range_request(resource, start, end)
        for resource in ("sleep_summaries", "hrv_summaries", "stress", "daily_summaries")
    ]
    requests.extend(daily_request("daily", d) for d in days)
    for request in requests:
        for row in records(request):
            iso = row["date"]
            if iso in summaries and request.start_date <= iso <= request.end_date:
                summaries[iso][request.resource, row["kind"]] = row
    for row in records(range_request("activities", start, end)):
        if row["kind"] == "activity":
            if row["date"] not in summaries:
                raise ValueError("personal_activity_date_invalid")
            activities[row["date"]].append(row["data"])

    health, exercise = [], []
    for iso, rows in summaries.items():
        selected = select_health_metrics(rows, {}, day_finished=True)
        health.append({"date": iso, **{metric: selected.get(metric) for metric in METRICS}})
        summary = rows.get(("daily_summaries", "daily_summary"), {}).get("data", {})
        legacy = rows.get(("daily", "daily_summary_legacy"), {}).get("data", {})
        day = exercise_day(
            activities[iso],
            complete=valid_daily_summary(summary) or valid_daily_summary(legacy),
            steps=summary.get("steps"),
            fallback_steps=legacy.get("steps"),
        )
        exercise.append({"date": iso, **day, "complete": int(day["complete"])})
    return {"health": health, "exercise": exercise}


def _export_csv(path, fields, rows):
    with private_text_output(path) as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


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
