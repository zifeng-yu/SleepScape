"""Synthetic end-to-end checks for the private baseline and its read-only view."""

import hashlib
import json
import sqlite3
from datetime import date

import pytest
from fastapi.testclient import TestClient

from sleepscape.app import create_app
from sleepscape.config import Settings
from sleepscape.domain.models import DataRequest, FetchResult, NormalizedBatch
from sleepscape.domain.personal_trend import make_baseline
from sleepscape.services.backup import BackupError, backup_and_check_restore
from sleepscape.services.personal_trend import (
    activate_baseline,
    baseline_status,
    import_baseline,
    personal_trend_view,
    prepare_personal_trend,
)
from sleepscape.storage.personal_trend import PersonalTrendError
from sleepscape.storage.repository import Repository

DAY = date(2026, 1, 2)
ISO = DAY.isoformat()
STAMP = "2026-01-03T00:00:00Z"


def settings(tmp_path):
    return Settings(_env_file=None, data_dir=tmp_path / "data", dashboard_start_date=DAY)


def make_file(tmp_path, version, stamp=STAMP):
    raw = json.dumps(make_baseline({}, {}, version=version, generated_at=stamp)).encode()
    path = tmp_path / "fixture.json"
    path.write_bytes(raw)
    return path, hashlib.sha256(raw).hexdigest()


def record(repo, run, resource, kind, values, *, fetched=STAMP, metrics=None):
    req = DataRequest(resource, ISO, "/synthetic", start_date=ISO, end_date=ISO)
    rows = [{"key": ISO, "date": ISO, "kind": kind, "timestamp": None, "data": values}]
    repo.save_snapshot(
        run,
        FetchResult(req, {}, fetched, 200),
        NormalizedBatch(records=rows if kind else [], metrics=metrics or {}),
    )
    return req


def test_import_replay_rollback_and_restore(tmp_path):
    cfg = settings(tmp_path)
    one = make_file(tmp_path, 1)
    assert import_baseline(cfg, *one, preview=True)["status"] == "validated"
    assert not cfg.data_dir.exists()
    assert prepare_personal_trend(cfg)["backup_verified"]
    assert prepare_personal_trend(cfg)["status"] == "already_initialized"
    assert import_baseline(cfg, *one)["status"] == "imported"
    with pytest.raises(PersonalTrendError, match="checksum_mismatch"):
        import_baseline(cfg, one[0], "0" * 64)
    assert import_baseline(cfg, *make_file(tmp_path, 2))["status"] == "imported"
    assert activate_baseline(cfg, 1)["version"] == 1
    assert import_baseline(cfg, *make_file(tmp_path, 2))["status"] == "already_imported"
    assert baseline_status(cfg) == {"status": "available", "versions": [2, 1], "active_version": 1}
    with pytest.raises(PersonalTrendError, match="version_conflict"):
        import_baseline(cfg, *make_file(tmp_path, 1, "2026-01-04T00:00:00Z"))
    backup_and_check_restore(cfg)
    with sqlite3.connect(cfg.data_dir / "sleepscape.sqlite3") as db:
        db.execute("UPDATE personal_trend_packages SET digest='broken' WHERE version=2")
    with pytest.raises(BackupError, match="backup_personal_trend_invalid"):
        backup_and_check_restore(cfg)
    assert personal_trend_view(cfg, end=DAY)["baseline_state"] == "available"
    with sqlite3.connect(cfg.data_dir / "sleepscape.sqlite3") as db:
        db.execute("UPDATE personal_trend_packages SET digest='broken' WHERE version=1")
    assert personal_trend_view(cfg, end=DAY)["baseline_state"] == "incompatible"


def test_read_only_window_and_input_validation(tmp_path):
    cfg = settings(tmp_path)
    client = TestClient(create_app(cfg), base_url="http://localhost", client=("127.0.0.1", 80))
    path = "/api/v1/personal-trend"
    assert client.get(path, params={"end": "2099-01-01"}).status_code == 422
    assert client.get(path, params={"days": 31}).status_code == 422
    assert client.get(path, params={"end": "2026-01-01"}).status_code == 404
    view = client.get(path, params={"end": ISO, "days": 90}).json()
    assert view["window"] == {"start": ISO, "end": ISO, "days": 1, "requested_days": 90}
    assert view["baseline_state"] == "not_initialized"
    assert len(view["days"]) == 1 and not cfg.data_dir.exists()


def test_coverage_and_metric_fallback(tmp_path):
    cfg = settings(tmp_path)
    with Repository(cfg.data_dir) as repo:
        run = repo.start_run({})
        record(repo, run, "sleep", "sleep", {"average_heart_rate": 0})
        req = record(repo, run, "sleep_summaries", "sleep", {"average_heart_rate": 60})
        repo.record_failure(run, req, "network_error")
        record(repo, run, "daily", "daily_summary_legacy", {"body_battery_at_wake": 70})
        record(
            repo,
            run,
            "daily_summaries",
            "daily_summary",
            {"steps": 1000, "average_stress": 0, "resting_heart_rate_or_minimum": 40},
        )
        activity = record(repo, run, "activities", None, {}, metrics={"pagination_complete": False})
        row = personal_trend_view(cfg, end=DAY)["days"][0]
        assert row["metrics"]["sleep_avg_hr"]["source"] == "sleep_summaries.average_heart_rate"
        assert row["metrics"]["sleep_avg_hr"]["stale"] is True
        assert row["metrics"]["resting_hr"]["value"] is None
        assert row["metrics"]["stress"]["value"] == 0
        assert row["exercise"]["run_km"] is None
        record(repo, run, "activities", None, {}, metrics={"pagination_complete": True})
        assert personal_trend_view(cfg, end=DAY)["days"][0]["exercise"]["run_km"] == 0
        record(
            repo,
            run,
            "activities",
            None,
            {},
            fetched="2026-01-02T01:00:00Z",
            metrics={"pagination_complete": True},
        )
        assert personal_trend_view(cfg, end=DAY)["days"][0]["exercise"]["run_km"] is None
        repo.record_failure(run, activity, "activity_pagination_limit")
        assert personal_trend_view(cfg, end=DAY)["days"][0]["exercise"]["complete"] is False


def test_import_leaves_previous_views_and_collection_ledger_isolated(tmp_path, monkeypatch):
    from datetime import datetime

    from sleepscape.services.views import DashboardService

    cfg = settings(tmp_path)
    with Repository(cfg.data_dir) as repo:
        record(repo, repo.start_run({}), "sleep", "sleep", {"average_heart_rate": 60})
    prepare_personal_trend(cfg)
    monkeypatch.setattr(DashboardService, "_now", lambda self: datetime.fromisoformat(STAMP))
    client = TestClient(create_app(cfg), base_url="http://localhost", client=("127.0.0.1", 80))

    def views():
        output = []
        for suffix in (
            "/nights/" + ISO,
            f"/nights?start={ISO}&end={ISO}&include_review=true",
            "/status?navigation=true",
            "/trend?end=" + ISO,
        ):
            response = client.get("/api/v1" + suffix)
            assert response.status_code == 200
            item = response.json()
            item.pop("generated_at", None)
            output.append(item)
        return output

    before = views()
    file = make_file(tmp_path, 1)
    import_baseline(cfg, *file)
    assert views() == before
    from sleepscape.web.security import save_password

    save_password(tmp_path / "private-auth", "test", "synthetic-secret-value")
    protected = cfg.model_copy(update={"web_auth_file": tmp_path / "private-auth"})
    protected_client = TestClient(
        create_app(protected), base_url="https://localhost", client=("127.0.0.1", 443)
    )
    assert protected_client.get("/api/v1/personal-trend").status_code == 401


def test_fixed_event_before_visible_chart_uses_separate_bounded_input_window(tmp_path):
    cfg = settings(tmp_path).model_copy(
        update={
            "personal_trend_event_date": date(2026, 1, 8),
            "personal_trend_event_label": "模拟标记",
        }
    )
    with Repository(cfg.data_dir) as repo:
        record(repo, repo.start_run({}), "sleep", "sleep", {"average_heart_rate": 60})
    view = personal_trend_view(cfg, end=date(2026, 4, 30), days=30)
    assert view["window"]["start"] == "2026-04-01"
    assert view["metrics"]["sleep_avg_hr"]["event_before"]["n"] == 1
    assert view["event"] == {"date": "2026-01-08", "label": "模拟标记"}
    early = personal_trend_view(cfg, end=DAY)
    assert early["event"] is None and early["metrics"]["sleep_avg_hr"]["event_before"] is None
