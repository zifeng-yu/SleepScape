"""Read-only subset of Garmin's current official Personal API contract."""

import re
from datetime import date, timedelta

from sleepscape.domain.calendar import dates
from sleepscape.domain.models import DataRequest

TOKEN_PATH = "/personalapitoken-service/personal-api/personal-api-key/token"
PATHS = {
    "sleep": "/sleep-service/sleep/dailySleep",
    "sleep_summaries": "/sleep-service/sleep/dailySleepSummariesByDate",
    "heart_rate": "/wellness-service/wellness/dailyHeartRate",
    "hrv": "/hrv-service/hrv/{date}",
    "hrv_summaries": "/hrv-service/hrv/daily/{start}/{end}",
    "daily": "/usersummary-service/usersummary/daily",
    "daily_summaries": "/usersummary-service/v2/dailysummaries",
    "stress": "/usersummary-service/stats/stress/daily/{start}/{end}",
    "steps": "/usersummary-service/stats/steps/daily/{start}/{end}",
    "body_battery": "/wellness-service/wellness/bodyBattery/reports/daily",
    "spo2": "/wellness-service/wellness/daily/spo2acclimation/{date}",
    "wellness_activities": "/wellnessactivity-service/activity/summary/range/{start}/{end}",
    "activities": "/activitylist-service/activities/search/activities",
}
PROVISIONAL_RESOURCES = frozenset(
    {"sleep", "hrv", "heart_rate", "spo2", "body_battery", "wellness_activities"}
)
DATE_PATTERN = r"\d{4}-\d{2}-\d{2}"
ALLOWED_GET_PATHS = tuple(
    re.compile(
        "^"
        + re.escape(path)
        .replace(r"\{date\}", DATE_PATTERN)
        .replace(r"\{start\}", DATE_PATTERN)
        .replace(r"\{end\}", DATE_PATTERN)
        + "$"
    )
    for path in PATHS.values()
)


def daily_request(resource: str, day: date) -> DataRequest:
    value = day.isoformat()
    path = PATHS[resource].format(date=value)
    params: dict[str, str | int] = {}
    if resource in {"sleep", "heart_rate"}:
        params["date"] = value
    elif resource == "daily":
        params["calendarDate"] = value
    return DataRequest(resource, value, path, params, value, value)


def range_request(resource: str, start: date, end: date) -> DataRequest:
    first, last = start.isoformat(), end.isoformat()
    params: dict[str, str | int] = {}
    if resource in {"daily_summaries", "sleep_summaries", "body_battery", "activities"}:
        params.update(startDate=first, endDate=last)
    if resource == "activities":
        params.update(start=0, limit=100, excludeChildren="true")
    return DataRequest(
        resource,
        f"{first}:{last}",
        PATHS[resource].format(start=first, end=last),
        params,
        first,
        last,
    )


def _daily_details(start, end, resources):
    for day in dates(start, end):
        for resource in resources:
            yield daily_request(resource, day)
    # The first sleep window can begin the previous calendar day.
    for day in dates(start - timedelta(days=1), end):
        yield daily_request("heart_rate", day)


def _chunks(resource, first, end, maximum_days):
    while first <= end:
        last = min(end, first + timedelta(days=maximum_days - 1))
        yield range_request(resource, first, last)
        first = last + timedelta(days=1)


def build_plan(end: date, detail_days: int = 7, history_days: int = 31) -> list[DataRequest]:
    if not 1 <= detail_days <= 31 or not detail_days <= history_days <= 366:
        raise ValueError("Require 1 <= detail_days <= 31 and detail_days <= history_days <= 366")
    detail_start = end - timedelta(days=detail_days - 1)
    history_start = end - timedelta(days=history_days - 1)
    requests = list(_daily_details(detail_start, end, ("sleep", "hrv", "daily", "spo2")))
    for resource, maximum_days in (
        ("daily_summaries", 365),
        ("sleep_summaries", 31),
        ("hrv_summaries", 28),
        ("stress", 28),
        ("steps", 28),
    ):
        requests.extend(_chunks(resource, history_start, end, maximum_days))
    for resource in ("body_battery", "wellness_activities"):
        requests.append(range_request(resource, detail_start, end))
    # CN returned HTTP 500 for a 38-day query in validation. Smaller windows
    # keep failures local and bound each pagination transaction; not an API limit.
    requests.extend(_chunks("activities", history_start, end, 7))
    return requests


def build_sync_plan(today: date, detail_days: int = 7, history_days: int = 38) -> list[DataRequest]:
    """Read provisional current-night data, keeping full-day summaries in the past.

    history_days counts completed calendar days ending yesterday. Aggregate sleep
    and HRV history also stops there; today's individual endpoints supply the new
    night. The original build_plan contract remains unchanged.
    """
    yesterday = today - timedelta(days=1)
    historical = build_plan(yesterday, detail_days, history_days)
    detail_start = today - timedelta(days=detail_days - 1)
    requests = list(_daily_details(detail_start, today, ("sleep", "hrv", "spo2")))
    for resource in ("body_battery", "wellness_activities"):
        requests.append(range_request(resource, detail_start, today))
    requests.extend(r for r in historical if r.resource not in PROVISIONAL_RESOURCES)
    return requests


def build_daily_plan(today: date, lookback_days: int) -> list[DataRequest]:
    """Strict sleep/HRV window, separate 30-day load baselines for every included night."""
    plan = build_sync_plan(today, lookback_days, lookback_days + 30)
    first = today - timedelta(days=lookback_days - 1)
    result = []
    for request in plan:
        if request.resource in {"sleep_summaries", "hrv_summaries"}:
            start = max(first, date.fromisoformat(request.start_date))
            end = date.fromisoformat(request.end_date)
            if start <= end:
                result.append(range_request(request.resource, start, end))
        else:
            result.append(request)
    # The current-day legacy summary can already contain the Garmin wake value.
    result.append(daily_request("daily", today))
    return result
