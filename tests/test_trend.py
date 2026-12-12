"""Synthetic tests for the physiological trend domain, storage, service and API."""

import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from sleepscape.app import create_app
from sleepscape.domain.hr_segments import daily_segments
from sleepscape.domain.models import DataRequest, FetchResult, NormalizedBatch
from sleepscape.services.trend import backfill_trend, prepare_trend, trend_view, update_trend
from sleepscape.storage import trend as trend_storage
from sleepscape.storage.repository import Repository

DAY = date(2026, 2, 1)
AT = "2026-02-02T01:00:00Z"


def row(kind, day, data, key=None, timestamp=None):
    return {"kind": kind, "key": key or day, "date": day, "timestamp": timestamp, "data": data}


def save(repository, run, resource, records, start, end=None, *, fetched_at=AT):
    request = DataRequest(
        resource, f"{start}:{end or start}", "/synthetic", start_date=start, end_date=end or start
    )
    repository.save_snapshot(
        run, FetchResult(request, {"synthetic": True}, fetched_at, 200), NormalizedBatch(records)
    )


def seed(repository):
    run = repository.start_run({"end_date": DAY.isoformat()})
    start = datetime(2026, 1, 31, 16, 0, tzinfo=UTC)
    sleep_own = (datetime(2026, 1, 31, 15, 0, tzinfo=UTC), datetime(2026, 1, 31, 23, 0, tzinfo=UTC))
    sleep_next = (datetime(2026, 2, 1, 15, 0, tzinfo=UTC), datetime(2026, 2, 1, 23, 0, tzinfo=UTC))
    activity = (datetime(2026, 2, 1, 2, 0, tzinfo=UTC), datetime(2026, 2, 1, 3, 0, tzinfo=UTC))

    def inside(moment, windows):
        return any(begin <= moment <= end for begin, end in windows)

    samples = [row("heart_rate_daily", DAY.isoformat(), {"resting_bpm": 51})]
    for index in range(720):
        moment = start + timedelta(minutes=2 * index)
        if inside(moment, [sleep_own, sleep_next]):
            bpm = 55
        elif inside(moment, [activity]):
            bpm = 150
        else:
            bpm = 70
        samples.append(
            row(
                "heart_rate_sample",
                DAY.isoformat(),
                {"bpm": bpm, "series_type": "native"},
                key="native:" + moment.isoformat(),
                timestamp=moment.isoformat(),
            )
        )
    save(repository, run, "heart_rate", samples, DAY.isoformat())
    for wake, (begin, end) in ((DAY, sleep_own), (DAY + timedelta(days=1), sleep_next)):
        save(
            repository,
            run,
            "sleep",
            [
                row(
                    "sleep",
                    wake.isoformat(),
                    {
                        "start_at": begin.isoformat(),
                        "end_at": end.isoformat(),
                        "average_heart_rate": 55,
                        "sleep_score": 80,
                        "awake_count": 1,
                    },
                )
            ],
            wake.isoformat(),
        )
    save(
        repository,
        run,
        "daily_summaries",
        [
            row(
                "daily_summary",
                DAY.isoformat(),
                {
                    "resting_heart_rate_or_minimum": 50,
                    "average_stress": 30,
                    "body_battery_charged": 55,
                },
            )
        ],
        DAY.isoformat(),
    )
    save(
        repository,
        run,
        "hrv",
        [row("hrv_daily", DAY.isoformat(), {"night_average_ms": 45})],
        DAY.isoformat(),
    )
    save(
        repository,
        run,
        "activities",
        [
            row(
                "activity",
                DAY.isoformat(),
                {
                    "sport_type": "running",
                    "start_at": activity[0].isoformat(),
                    "end_at": activity[1].isoformat(),
                    "training_load": 85,
                    "distance_meters": 5000,
                    "duration_seconds": 2100,
                    "average_heart_rate": 150,
                },
                key="synthetic-run",
                timestamp=activity[0].isoformat(),
            )
        ],
        DAY.isoformat(),
    )
    repository.finish_run(run, "completed", {"status": "completed"})


def test_domain_partition_and_average():
    points = [(index * 120000, 70) for index in range(8)]
    points += [(1000000 + index * 120000, 55) for index in range(4)]
    points += [(2000000 + index * 120000, 150) for index in range(2)]
    result = daily_segments(points, [(1000000, 1400000)], [(2000000, 2200000)])
    assert result["full_n"] == 14
    assert result["sleep_n"] + result["awake_n"] == result["full_n"]
    assert result["exercise_n"] + result["nonexercise_n"] == result["awake_n"]
    assert result["sleep_avg"] == 55
    assert result["exercise_avg"] == 150
    assert result["nonexercise_avg"] == 70


def test_prepare_update_and_view(dashboard_settings):
    with Repository(dashboard_settings.data_dir) as repository:
        seed(repository)
    assert prepare_trend(dashboard_settings)["backup_verified"]
    assert prepare_trend(dashboard_settings)["status"] == "already_initialized"
    result = update_trend(dashboard_settings, [DAY])
    assert result["updated"] == 1
    view = trend_view(dashboard_settings, end=DAY, days=1)
    day = view["days"][0]
    assert day["date"] == DAY.isoformat()
    assert day["nonexercise_hr"] == 70.0
    assert day["nonexercise_n"] == 448
    assert day["resting_hr"] == 51
    assert day["sleep_hr"] == 55
    assert day["hrv_ms"] == 45
    assert day["stress"] == 30
    assert day["sleep_score"] == 80
    assert day["body_battery_charged"] == 55
    assert day["training_load"] == 85
    assert day["run_km"] == 5.0
    assert day["awake_count"] == 1
    assert day["run_avg_hr"] == 150
    assert day["run_pace"] == 7.0
    assert view["segments_state"] == "available"
    assert view["quality"] == []
    assert view["timezone"] == "Asia/Shanghai"
    assert view["generated_at"] and view["data_as_of"]
    assert "非因果" in view["disclaimer"]


def test_morning_resting_hr_and_incomplete_heart_rate_refresh(dashboard_settings):
    iso = DAY.isoformat()
    with Repository(dashboard_settings.data_dir) as repository:
        seed(repository)
        run = repository.start_run({})
        save(repository, run, "daily_summaries", [], iso)
        request = DataRequest("heart_rate", iso, "/synthetic", start_date=iso, end_date=iso)
        repository.save_snapshot(
            run,
            FetchResult(request, {}, iso + "T01:00:00Z", 200),
            NormalizedBatch(
                [
                    row("heart_rate_daily", iso, {"resting_bpm": 54}),
                    row("heart_rate_sample", iso, {"bpm": 68}, timestamp=iso + "T01:00:00Z"),
                ]
            ),
        )
        save(
            repository,
            run,
            "daily",
            [row("daily_summary_legacy", iso, {"body_battery_at_wake": 75})],
            iso,
        )
    prepare_trend(dashboard_settings)
    update_trend(dashboard_settings, [DAY])
    day = trend_view(dashboard_settings, end=DAY, days=1)["days"][0]
    assert day["training_load"] == 85
    assert day["resting_hr"] == 54
    assert day["nonexercise_hr"] is None and day["nonexercise_n"] is None


def test_midnight_and_minimum_are_not_previous_day_observations(dashboard_settings):
    iso = DAY.isoformat()
    with Repository(dashboard_settings.data_dir) as repository:
        run = repository.start_run({})
        save(
            repository,
            run,
            "heart_rate",
            [
                row("heart_rate_daily", iso, {}),
                row("heart_rate_sample", iso, {"bpm": 68}, timestamp=iso + "T15:58:00Z"),
                row(
                    "heart_rate_sample", iso, {"bpm": 80}, key="next", timestamp=iso + "T16:00:00Z"
                ),
            ],
            iso,
        )
        save(
            repository,
            run,
            "daily",
            [row("daily_summary_legacy", iso, {"body_battery_at_wake": 75})],
            iso,
        )
    prepare_trend(dashboard_settings)
    update_trend(dashboard_settings, [DAY])
    day = trend_view(dashboard_settings, end=DAY, days=1)["days"][0]
    assert (day["nonexercise_hr"], day["nonexercise_n"]) == (68, 1)
    assert day["training_load"] is None and day["run_km"] is None
    with Repository(dashboard_settings.data_dir) as repository:
        save(
            repository,
            run,
            "daily_summaries",
            [row("daily_summary", iso, {"resting_heart_rate_or_minimum": 45})],
            iso,
        )
    assert trend_view(dashboard_settings, end=DAY, days=1)["days"][0]["resting_hr"] is None


def test_display_start_clamp_and_unknown_load(dashboard_settings):
    with Repository(dashboard_settings.data_dir) as repository:
        seed(repository)
    prepare_trend(dashboard_settings)
    update_trend(dashboard_settings, [DAY])
    dashboard_settings.dashboard_start_date = DAY
    view = trend_view(dashboard_settings, end=DAY, days=10)
    assert view["window"]["start"] == DAY.isoformat()
    assert view["window"]["days"] == 1
    dashboard_settings.dashboard_start_date = None
    unclamped = trend_view(dashboard_settings, end=DAY, days=2)
    prior = unclamped["days"][0]
    assert prior["date"] == (DAY - timedelta(days=1)).isoformat()
    assert prior["training_load"] is None
    assert prior["run_km"] is None
    assert unclamped["days"][1]["training_load"] == 85


def test_backfill_and_not_initialized(dashboard_settings):
    with Repository(dashboard_settings.data_dir) as repository:
        seed(repository)
    assert update_trend(dashboard_settings, [DAY])["status"] == "not_initialized"
    view = trend_view(dashboard_settings, end=DAY, days=1)
    assert view["segments_state"] == "not_initialized"
    assert view["days"][0]["nonexercise_hr"] is None
    prepare_trend(dashboard_settings)
    result = backfill_trend(dashboard_settings, DAY, DAY)
    assert result["updated"] == 1
    with pytest.raises(ValueError):
        backfill_trend(dashboard_settings, DAY, DAY + timedelta(days=131))


def test_storage_rejects_invalid_partition(dashboard_settings):
    prepare_trend(dashboard_settings)
    segments = daily_segments([(0, 70)], [], [])
    segments["nonexercise_n"] += 1
    with pytest.raises(trend_storage.TrendStorageError):
        trend_storage.save(dashboard_settings.data_dir, DAY, segments, "0" * 64)


def test_segment_writer_requires_existing_database_and_exact_schema(dashboard_settings):
    directory = dashboard_settings.data_dir
    with pytest.raises(trend_storage.TrendStorageError, match="trend_database_unavailable"):
        trend_storage.migrate(directory)
    assert not directory.exists()
    with Repository(directory):
        pass
    path = directory / "sleepscape.sqlite3"
    altered = trend_storage.SCHEMA.replace("date TEXT", "date  TEXT")
    with closing(sqlite3.connect(path)) as db:
        db.execute(altered)
        with pytest.raises(trend_storage.TrendStorageError, match="trend_schema_invalid"):
            trend_storage.migrate(directory)
        assert db.execute(
            "SELECT sql FROM sqlite_master WHERE name='daily_hr_segments'"
        ).fetchone() == (altered,)


@pytest.mark.parametrize("trigger_first", [True, False])
@pytest.mark.parametrize("trigger_name", ["daily_hr_segments", "DAILY_HR_SEGMENTS"])
def test_segment_schema_rejects_same_named_trigger(trigger_first, trigger_name):
    trigger = f"CREATE TRIGGER {trigger_name} AFTER INSERT ON other BEGIN SELECT 1; END"
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE other(id INTEGER)")
        statements = (trigger, trend_storage.SCHEMA)
        for sql in statements if trigger_first else reversed(statements):
            db.execute(sql)
        with pytest.raises(trend_storage.TrendStorageError, match="trend_schema_invalid"):
            trend_storage.available(db)


def test_trend_api(dashboard_settings):
    with Repository(dashboard_settings.data_dir) as repository:
        seed(repository)
    prepare_trend(dashboard_settings)
    update_trend(dashboard_settings, [DAY])
    with TestClient(
        create_app(dashboard_settings), base_url="http://localhost", client=("127.0.0.1", 80)
    ) as c:
        zone = ZoneInfo(dashboard_settings.timezone)
        before = datetime.now(zone).date()
        response = c.get(f"/api/v1/trend?end={DAY.isoformat()}&days=1")
        assert response.status_code == 200
        payload = response.json()
        assert before <= date.fromisoformat(payload["today"]) <= datetime.now(zone).date()
        assert payload["days"][0]["nonexercise_hr"] == 70.0
        assert payload["demo"] is False
        assert c.get("/api/v1/trend?days=0").status_code == 422
        assert c.get("/api/v1/trend?days=132").status_code == 422


def test_refresh_repairs_older_stale_and_missing_segments_after_retry(dashboard_settings):
    from sleepscape.services.trend import refresh_daily_trend

    prepare_trend(dashboard_settings)
    trend_storage.save(
        dashboard_settings.data_dir,
        DAY,
        daily_segments([(0, 60)], [], []),
        "0" * 64,
        snapshot_at=datetime(2026, 2, 1, 1, tzinfo=UTC),
    )
    with Repository(dashboard_settings.data_dir) as repository:
        run = repository.start_run({})
        for day in (DAY, DAY + timedelta(days=1)):
            iso = day.isoformat()
            save(
                repository,
                run,
                "heart_rate",
                [
                    row("heart_rate_daily", iso, {}),
                    row("heart_rate_sample", iso, {"bpm": 80}, timestamp=iso + "T04:00:00Z"),
                ],
                iso,
                fetched_at="2026-02-03T01:00:00Z",
            )
        retry = repository.start_run({})
    result = refresh_daily_trend(dashboard_settings, retry, DAY + timedelta(days=10))
    assert result == {"status": "updated", "updated": 2, "missing_samples": []}
    assert refresh_daily_trend(dashboard_settings, retry, DAY + timedelta(days=10))["updated"] == 0
    assert all(
        day["nonexercise_hr"] == 80
        for day in trend_view(dashboard_settings, end=DAY + timedelta(days=1), days=2)["days"]
    )
