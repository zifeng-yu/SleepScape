"""Daily and maintenance status share one read-only, access-controlled endpoint."""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from sleepscape.app import create_app
from sleepscape.config import Settings
from sleepscape.domain.models import DataRequest, FetchResult, NormalizedBatch
from sleepscape.services import daily, maintenance
from sleepscape.services.views import DashboardService
from sleepscape.storage import backup_manifest, daily_runtime
from sleepscape.storage.repository import Repository

DAILY_NOW = datetime(2026, 11, 17, 2, tzinfo=UTC)
MAINTENANCE_NOW = datetime(2026, 11, 17, 4, tzinfo=UTC)
PRIVATE = "SYNTHETIC_PRIVATE_ACCOUNT_VALUE"


@pytest.fixture
def settings(offline_workspace, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("GET must not execute collection or maintenance")

    monkeypatch.setattr(daily, "run_daily", forbidden)
    monkeypatch.setattr(maintenance, "run_maintenance", forbidden)
    return Settings(
        _env_file=None,
        data_dir=offline_workspace / "data",
        garmin_lookback_days=7,
        llm_config_file=Path(__file__).resolve().parents[1] / "configs" / "models.toml",
    )


def client(settings, peer="127.0.0.1"):
    return TestClient(create_app(settings), base_url="http://localhost", client=(peer, 5000))


def stored_sleep(settings):
    with Repository(settings.data_dir) as repository:
        run = repository.start_run({"end_date": "2026-11-17", "detail_start": "2026-11-11"})
        request = DataRequest(
            "sleep", "2026-11-17", "/synthetic", start_date="2026-11-17", end_date="2026-11-17"
        )
        record = {
            "kind": "sleep",
            "key": "2026-11-17",
            "date": "2026-11-17",
            "timestamp": None,
            "data": {
                "start_at": "2026-11-16T15:00:00Z",
                "end_at": "2026-11-16T23:00:00Z",
                "sleep_seconds": 28000,
                "average_heart_rate": 55,
                "owner": PRIVATE,
            },
        }
        repository.save_snapshot(
            run,
            FetchResult(request, {"private": PRIVATE}, DAILY_NOW.isoformat(), 200),
            NormalizedBatch([record]),
        )
        repository.finish_run(run, "completed", {})


@pytest.mark.parametrize(
    ("section", "scheduled_time"), [("daily", "09:00"), ("maintenance", "04:00")]
)
def test_empty_status_get_does_not_create_state_or_run_jobs(settings, section, scheduled_time):
    with client(settings) as browser:
        response = browser.get("/api/v1/status")
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        data = response.json()[section]
        assert data["state"] == "not_run"
        assert data["latest"] is None
        assert data["schedule"]["installation_state"] == "unknown"
        assert data["schedule"]["timezone"] == "Asia/Shanghai"
        assert data["schedule"]["time"] == scheduled_time
        if section == "daily":
            assert data["lookback_days"] == 7
            assert data["analysis"] == "automatic_disabled"
        else:
            assert data["offsite"]["status"] == "offsite_not_configured"
        assert browser.get(f"/static/{section}.js").status_code == 200
    assert not settings.data_dir.exists()


@pytest.mark.parametrize(
    ("section", "filename"),
    [("daily", daily_runtime.STATE_FILE), ("maintenance", backup_manifest.STATE_FILE)],
)
def test_corrupt_ledger_never_breaks_other_status_sections(settings, section, filename):
    if section == "daily":
        stored_sleep(settings)
    else:
        with Repository(settings.data_dir):
            pass
    path = settings.data_dir / filename
    path.write_text('{"private": "' + PRIVATE + '", "broken":')
    path.chmod(0o600)
    original = path.read_bytes(), path.stat().st_mtime_ns
    with client(settings) as browser:
        response = browser.get("/api/v1/status")
    assert response.status_code == 200
    payload = response.json()
    assert payload[section]["state"] == "unavailable"
    assert payload["database"]["present"] is True
    if section == "daily":
        assert payload["latest_night"] == "2026-11-17"
        assert payload["maintenance"]["state"] == "not_run"
    else:
        assert payload["daily"]["state"] == "not_run"
    assert payload["model"]["configured"] is False
    assert "environment" in payload
    encoded = json.dumps(payload)
    assert PRIVATE not in encoded
    assert str(path) not in encoded
    assert (path.read_bytes(), path.stat().st_mtime_ns) == original


@pytest.mark.parametrize("section", ["daily", "maintenance"])
def test_status_reuses_access_gate_and_has_no_start_endpoint(settings, section):
    with client(settings, "192.0.2.20") as browser:
        assert browser.get("/api/v1/status").status_code == 403
        assert browser.get(f"/static/{section}.js").status_code == 403
    with client(settings) as browser:
        assert browser.post("/api/v1/status").status_code == 405
        assert browser.post(f"/api/v1/{section}-run").status_code == 405
    assert not settings.data_dir.exists()


def test_daily_metadata_never_exports_sleep_values_or_private_fields(settings):
    stored_sleep(settings)
    service = DashboardService(settings)
    service._now = lambda: DAILY_NOW
    status = service.status()["daily"]
    encoded = json.dumps(status)
    for private in (
        PRIVATE,
        "average_heart_rate",
        "sleep_seconds",
        "run_id",
        str(settings.data_dir),
    ):
        assert private not in encoded
    assert status["analysis"] == "automatic_disabled"
    assert len(status["observations"]) == 7
    assert status["observations"][-1] == {"date": "2026-11-17", "sleep": "available"}
    assert {item["sleep"] for item in status["observations"][:-1]} == {"not_collected"}
    assert all(set(item) == {"date", "sleep"} for item in status["observations"])
    assert not (settings.data_dir / "daily-runtime.json").exists()
    assert not (settings.data_dir / "model-runtime.json").exists()


def test_maintenance_public_metadata_never_exports_bundle_ids_or_private_files(settings):
    state = backup_manifest.initial_state()
    state["bundles"] = [
        {
            "id": "a" * 32,
            "created_at": "2026-11-16T20:00:00Z",
            "size_bytes": 123456,
            "manifest_sha256": "b" * 64,
            "status": "verified",
        }
    ]
    state["runs"] = [
        {
            "day": "2026-11-17",
            "status": "completed",
            "phase": "finished",
            "started_at": "2026-11-16T20:00:00Z",
            "finished_at": "2026-11-16T20:02:00Z",
            "error_code": None,
            "backup_id": "a" * 32,
        }
    ]
    backup_manifest.write_state(settings.data_dir, state)
    path = settings.data_dir / backup_manifest.STATE_FILE
    original = path.read_bytes(), path.stat().st_mtime_ns
    service = DashboardService(settings)
    service._now = lambda: MAINTENANCE_NOW
    payload = service.status()["maintenance"]
    assert payload["state"] == "available"
    assert payload["backups"]["verified_count"] == 1
    assert payload["backups"]["total_bytes"] == 123456
    assert payload["latest"]["status"] == "completed"
    encoded = json.dumps(payload)
    for private in ("a" * 32, "b" * 64, "backup_id", "manifest_sha256", str(settings.data_dir)):
        assert private not in encoded
    assert (path.read_bytes(), path.stat().st_mtime_ns) == original
    assert not (settings.data_dir / "sleepscape.sqlite3").exists()
    assert not (settings.data_dir / "backups").exists()


def test_offsite_metadata_preserves_budget_warning_and_resets_after_target_change(
    settings, monkeypatch
):
    settings.maintenance_export_mode = "path"
    settings.maintenance_export_path = settings.data_dir.parent / "private-target"
    state = backup_manifest.initial_state()
    state["export_fingerprint"] = maintenance._export_fingerprint(settings)
    state["offsite"].update(
        status="verified",
        mode="path",
        last_success_at=MAINTENANCE_NOW.isoformat(),
        retained_count=1,
        retained_bytes=1048576,
        over_budget=True,
        location_state="location_unverified",
    )
    backup_manifest.write_state(settings.data_dir, state)
    original = (settings.data_dir / backup_manifest.STATE_FILE).read_bytes()

    def forbidden(*args, **kwargs):
        pytest.fail("Read-only status must not inspect or hash backup contents")

    monkeypatch.setattr(maintenance, "validate_bundle", forbidden)
    monkeypatch.setattr(maintenance, "_legacy_inventory", forbidden)
    status = maintenance.maintenance_status(settings, now=MAINTENANCE_NOW)
    assert status["offsite"]["status"] == "verified"
    assert status["offsite"]["over_budget"] is True
    assert status["offsite"]["retained_count"] == 1
    assert status["offsite"]["retained_bytes"] == 1048576
    assert status["offsite"]["location_verified"] is False
    assert "export_fingerprint" not in json.dumps(status)
    assert "private-target" not in json.dumps(status)

    settings.maintenance_export_path = settings.data_dir.parent / "new-private-target"
    status = maintenance.maintenance_status(settings, now=MAINTENANCE_NOW)
    assert status["offsite"]["status"] == "not_checked"
    assert status["offsite"]["last_success_at"] is None
    assert status["offsite"]["retained_count"] is None
    assert (settings.data_dir / backup_manifest.STATE_FILE).read_bytes() == original
    assert not settings.maintenance_export_path.exists()
