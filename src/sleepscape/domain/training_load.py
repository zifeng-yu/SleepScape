"""Pure 30-calendar-day comparison; callers decide which observations are usable."""

from datetime import date, timedelta
from statistics import mean

from sleepscape.domain.calendar import dates

BASELINE_DAYS = 30


def baseline_dates(target: date) -> list[date]:
    return dates(target - timedelta(days=BASELINE_DAYS), target - timedelta(days=1))


def load_history_start(wake_date: date) -> date:
    """The day before waking is the target, followed backwards by its full baseline."""
    return wake_date - timedelta(days=1 + BASELINE_DAYS)


def load_comparison(daily_loads, target_date: str):
    """Exclude the target day; missing days and a zero mean yield no percentage.

    Verification excludes failed-source values before calling this function.
    The dashboard may keep those same values and label the result stale.
    Neither policy is imposed by this numeric calculation.
    """
    target = date.fromisoformat(target_date)
    lookup = {row["date"]: row for row in daily_loads}
    window = [day.isoformat() for day in baseline_dates(target)]
    baseline = [lookup.get(day, {}).get("load") for day in window]
    valid = [v for v in baseline if v is not None]
    current = lookup.get(target_date, {}).get("load")
    baseline_mean = float(mean(valid)) if len(valid) == BASELINE_DAYS else None
    change = (current / baseline_mean - 1) * 100 if baseline_mean and current is not None else None
    return {
        "target_date": target_date,
        "target_load": current,
        "baseline_start": window[0],
        "baseline_end": window[-1],
        "baseline_valid_days": len(valid),
        "baseline_required_days": BASELINE_DAYS,
        "baseline_mean": baseline_mean,
        "change_percent": change,
        "definition": "all recorded activity loads; calendar days; target excluded",
        "zero_definition": (
            "complete API pagination plus daily summary; no recorded activity, not proof of rest"
        ),
    }
