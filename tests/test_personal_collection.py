import csv
from datetime import date
from types import SimpleNamespace

import pytest

from sleepscape.adapters.garmin import GarminError
from sleepscape.config import Settings
from sleepscape.domain.models import FetchResult
from sleepscape.domain.personal_exercise import exercise_day, valid_daily_summary
from sleepscape.services import personal_collection as service

DAY = date(2025, 8, 4)


def test_partial_exercise_is_not_a_rest_day():
    result = exercise_day(
        [{"sport_type": "running", "distance_meters": None}],
        complete=True,
        steps=0,
    )
    assert result == dict(complete=True, steps=0, run_km=None, run_count=1, other_minutes=0)
    assert exercise_day([], complete=False, steps=0)["run_km"] is None
    assert exercise_day([], complete=True, steps=0)["run_km"] == 0
    assert not valid_daily_summary({"body_battery_at_wake": 35})
    assert not valid_daily_summary({"steps": 0, "includes_wellness_data": False})
    assert valid_daily_summary({"steps": 0})
    assert exercise_day([], complete=True, steps=-1, fallback_steps=9)["steps"] == 9


@pytest.mark.parametrize(
    ("summary", "expected_km"),
    [
        ({"average_stress": 101}, None),
        ({"steps": 0.5}, None),
        ({"average_stress": 0}, 0),
        ({"average_stress": 100}, 0),
        ({"average_stress": 101, "wellness_duration_seconds": 0}, 0),
    ],
)
def test_empty_activity_day_requires_valid_daily_evidence(summary, expected_km):
    activity = exercise_day([], complete=valid_daily_summary(summary), steps=summary.get("steps"))
    assert activity["run_km"] == expected_km


@pytest.mark.parametrize(("summary_stress", "expected_stress"), [(0, "0"), (101, "12")])
def test_workstation_collection_reuses_success_and_never_writes_shared_facts(
    tmp_path, monkeypatch, summary_stress, expected_stress
):
    settings = Settings(_env_file=None, data_dir=tmp_path)
    calls = []

    class Gateway:
        def __init__(self, settings):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def fetch(self, request):
            calls.append(request.resource)
            return FetchResult(request, [], "2025-08-10T16:00:00Z", 200)

    def normalized(q, payload, zone):
        sample = {
            "daily_summaries": ("daily_summary", {"steps": 0, "average_stress": summary_stress}),
            "daily": ("daily_summary_legacy", {"resting_heart_rate": 49}),
            "hrv_summaries": ("hrv_daily", {"night_average_ms": 58}),
            "stress": ("stress_daily", {"average_stress": 12}),
            "sleep_summaries": ("sleep", {"average_heart_rate": 54}),
        }
        records = []
        if q.resource in sample:
            kind, data = sample[q.resource]
            records = [dict(kind=kind, date=DAY.isoformat(), data=data)]
        return SimpleNamespace(records=records, issues=[], metrics={})

    monkeypatch.setattr(service, "GarminGateway", Gateway)
    monkeypatch.setattr(service, "normalize", normalized)
    assert service.collect_baseline_inputs(settings, DAY, DAY)["days"] == 1
    assert not (tmp_path / "sleepscape.sqlite3").exists()
    target = tmp_path / "reports" / "personal-trend" / f"{DAY}_{DAY}"
    assert target.parent.stat().st_mode & 0o777 == 0o700
    with (target / "daily.csv").open() as f:
        assert next(csv.DictReader(f))["stress"] == expected_stress
    with (target / "exercise-days.csv").open() as f:
        assert next(csv.DictReader(f))["complete"] == "1"
    original = calls.copy()
    service.collect_baseline_inputs(settings, DAY, DAY)
    assert calls == original

    def deferred(*_):
        raise GarminError("retry_after_deferred", 429, retry_after_seconds=300)

    monkeypatch.setattr(Gateway, "fetch", deferred)
    with pytest.raises(GarminError):
        service.collect_baseline_inputs(settings, DAY, DAY, refresh=True)
    with pytest.raises(ValueError, match="retry_after_wait_still_active"):
        service.collect_baseline_inputs(settings, DAY, DAY, refresh=True)
