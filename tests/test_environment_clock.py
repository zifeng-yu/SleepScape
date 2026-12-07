"""Per-record clock policy, history locality, exact arithmetic and controlled cutover."""

import copy
import sqlite3
from itertools import pairwise

import pytest
from environment_samples import sample_batch, sample_profile

from sleepscape.config import Settings
from sleepscape.domain.environment import EnvironmentBatch, TimeAnchor
from sleepscape.domain.environment_clock import (
    ALGORITHM,
    BYPASS,
    MAX_WINDOW_US,
    clock_segments,
    project,
)
from sleepscape.domain.environment_time import MIN_UTC_US, TIME_MAPPING_ALGORITHM, us_to_utc
from sleepscape.services.environment_index import (
    prepare_environment_index,
    verify_environment_index,
)
from sleepscape.storage import environment
from sleepscape.storage import environment_index as idx

H = 3_600_000
BASE = MIN_UTC_US + 100 * H * 1000


def anchor(m, offset=0, source="ntp", name=None):
    return TimeAnchor(
        anchor_id=name or str(m),
        monotonic_ms=m,
        utc_at=us_to_utc(BASE + m * 1000 + offset),
        uncertainty_ms=None,
        source=source,
        quality=[],
    )


def test_slow_drift_for_a_month_is_locally_interpolated_even_on_unaligned_minutes():
    obs = [anchor(i * H, i * 7200) for i in range(24 * 30 + 1)]
    pieces = clock_segments(obs)
    assert pieces == clock_segments(reversed(obs))
    left = (200 * H + 12_345) * 1000
    r = project(pieces, left, left + 60_000_000)
    assert r.left == BASE + left + left // 500000
    assert r.right == r.left + 60_000_120
    assert project(pieces, left + 60_000_000, left + 120_000_000).left == r.right


@pytest.mark.parametrize("sign", [-1, 1])
def test_isolated_jump_and_persistent_step(sign):
    obs = [anchor(i * H, sign * 10_000_000 * (i == 4)) for i in range(9)]
    pieces = clock_segments(obs)
    assert BYPASS in project(pieces, 4 * H * 1000, (4 * H + 60000) * 1000).flags
    assert BYPASS not in project(pieces, 0, 60000000).flags
    obs = [anchor(i * H, sign * 10_000_000 * (i >= 4)) for i in range(9)]
    pieces = clock_segments(obs)
    assert project(pieces, 2 * H * 1000, 3 * H * 1000).state == "estimated"
    assert project(pieces, 3 * H * 1000, 4 * H * 1000).state == "conflict"
    assert project(pieces, 4 * H * 1000, 5 * H * 1000).state == "estimated"
    assert project(clock_segments(obs[:6]), 4 * H * 1000, 5 * H * 1000).state == "conflict"


def test_backward_step_only_rejects_overlapping_utc_and_ambiguous_transition():
    pieces = clock_segments([anchor(i * H, -2 * H * 1000 * (i >= 4)) for i in range(9)])
    for i in (2, 3, 4):
        assert project(pieces, i * H * 1000, (i + 1) * H * 1000).state == "conflict"
    for i in (0, 1, 5, 6):
        assert project(pieces, i * H * 1000, (i + 1) * H * 1000).state == "estimated"


def test_usb_jitter_quality_conflicts_outage_and_bounded_extrapolation():
    usb = [anchor(i * 60000, o, "host_usb") for i, o in enumerate((0, 53_000, 50_000))]
    pieces = clock_segments(usb)
    assert project(pieces, 0, 60_000_000).left == BASE + 50_000
    assert project(pieces, 8 * 60_000_000, 9 * 60_000_000).state == "unknown"
    assert (
        project(clock_segments([*usb, anchor(0, 1, "host_usb", "other")]), 0, 1000).state
        == "conflict"
    )
    ntp = [anchor(i * H) for i in (0, 1, 8, 9)]
    pieces = clock_segments(ntp)
    assert project(pieces, 2 * H * 1000, (2 * H + 60000) * 1000).state == "estimated"
    assert project(pieces, 4 * H * 1000, (4 * H + 60000) * 1000).state == "unknown"
    assert project(clock_segments([anchor(0), *usb]), 0, 1000).state == "conflict"
    assert clock_segments([anchor(0).model_copy(update={"quality": ["time_unknown"]})]) == []
    assert clock_segments([anchor(0).model_copy(update={"uncertainty_ms": 251})]) == []


def test_large_backstep_into_preboot_utc_does_not_create_reversed_history():
    pieces = clock_segments([anchor(i * H, -12 * H * 1000 * (i >= 4)) for i in range(20)])
    assert project(pieces, 4 * H * 1000, 5 * H * 1000).state == "conflict"
    assert project(pieces, 16 * H * 1000, 17 * H * 1000).state == "estimated"


def test_exact_integer_limits_and_half_open_query():
    pts = [anchor(0), anchor(1000, 200), anchor(3 * H, 200)]
    pieces = clock_segments(pts)
    for a, b in pairwise(pieces):
        if a.end == b.start:
            assert a.at(a.end * 1000) == b.at(b.start * 1000)
    res = project(clock_segments([anchor(0), anchor(60000, 12000)]), 0, 60000000)
    assert res.right - res.left == MAX_WINDOW_US
    assert project(pieces, 3 * H * 1000 - 1_000, 3 * H * 1000).right == BASE + 3 * H * 1000 + 200


def test_switch_restores_old_format_including_concurrent_ingestion(tmp_path, monkeypatch):
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    batch = sample_batch()
    key = batch["device_id"]
    environment.register_local(settings.data_dir, key, "synthetic-profile", sample_profile())

    def ingest(payload):
        environment.ingest(settings.data_dir, key, EnvironmentBatch.model_validate(payload))

    ingest(batch)
    prepare_environment_index(settings)
    prepare_environment_index(settings, force=True, fixed_offset=True)
    assert verify_environment_index(settings)["status"] == "verified"
    original = idx.refresh_boot
    injected = False

    def racing(db, *args, **kwargs):
        nonlocal injected
        result = original(db, *args, **kwargs)
        if (
            not injected
            and db.execute("SELECT 1 FROM sqlite_temp_master WHERE name='stage_boot'").fetchone()
        ):
            injected = True
            newer = copy.deepcopy(batch)
            newer["records"][0].update(seq=1, mono_start_ms=60000, mono_end_ms=120000)
            ingest(newer)
            newer["boot_id"] = "new"
            ingest(newer)
        return result

    monkeypatch.setattr(idx, "refresh_boot", racing)
    prepare_environment_index(settings, force=True)
    assert injected
    path = settings.data_dir / "sleepscape.sqlite3"
    for algorithm in (ALGORITHM, TIME_MAPPING_ALGORITHM):
        with sqlite3.connect(path) as db:
            idx.validate_index(db)
            assert db.execute("SELECT algorithm FROM environment_index_schema").fetchone() == (
                algorithm,
            )
            assert db.execute("SELECT count(*) FROM environment_records").fetchone() == (3,)
            assert db.execute("SELECT count(*) FROM environment_time_index").fetchone() == (3,)
        if algorithm == ALGORITHM:
            prepare_environment_index(settings, force=True, fixed_offset=True)


def test_interrupted_cutover_and_old_two_second_backup(tmp_path, monkeypatch):
    settings = Settings(_env_file=None, data_dir=tmp_path / "facts")
    batch = sample_batch()
    device = batch["device_id"]
    environment.register_local(settings.data_dir, device, "synthetic-profile", sample_profile())
    environment.ingest(settings.data_dir, device, EnvironmentBatch.model_validate(batch))
    prepare_environment_index(settings, force=True, fixed_offset=True)
    batch.update(records=[], device_status=None)
    batch["time_anchors"][0].update(
        anchor_id="step", monotonic_ms=60000, utc_at="2026-01-01T00:01:02.500Z"
    )
    build = idx.build_time_mapper
    with monkeypatch.context() as patch:
        patch.setattr(idx, "build_time_mapper", lambda anchors: build(anchors, 2000))
        environment.ingest(settings.data_dir, device, EnvironmentBatch.model_validate(batch))
    path = settings.data_dir / "sleepscape.sqlite3"
    with sqlite3.connect(path) as db:
        idx.validate_index(db)
        assert db.execute("SELECT time_quality FROM environment_time_index").fetchone() == (
            "conflict",
        )
        db.execute("""CREATE TRIGGER fail_switch BEFORE DELETE ON environment_index_schema
                    BEGIN SELECT RAISE(ABORT,'simulated full disk'); END""")
    with pytest.raises(environment.EnvironmentError):
        prepare_environment_index(settings, force=True)
    with sqlite3.connect(path) as db:
        idx.validate_index(db)
        assert db.execute("SELECT algorithm FROM environment_index_schema").fetchone() == (
            TIME_MAPPING_ALGORITHM,
        )
        db.execute("DROP TRIGGER fail_switch")
    assert prepare_environment_index(settings, force=True)["schema"]["status"] == "switched"
