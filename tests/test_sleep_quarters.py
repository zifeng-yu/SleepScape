import json
from datetime import UTC, datetime, timedelta

from sleepscape.domain.sleep_quarters import night_profile
from sleepscape.storage.sleep_quarters import read_baseline


def test_bins_half_open_and_gaps():
    begin = datetime(2024, 1, 1, 20, tzinfo=UTC)
    window = dict(start_at=begin.isoformat(), end_at=(begin + timedelta(hours=8)).isoformat())
    samples = [(begin.timestamp() + i * 120, 80 + i // 60) for i in range(241)]
    assert night_profile(window, lambda *_: samples)[0] == [80, 81, 82, 83]
    assert night_profile(window, lambda *_: samples[13:])[0] == [None, 81, 82, 83]
    assert night_profile(window, lambda *_: samples[60:]) == (None, None)
    assert night_profile({}, lambda *_: samples) == (None, None)


def test_private_reference(tmp_path):
    path = tmp_path / "sleep-quarters.json"
    assert read_baseline(tmp_path) is None
    data = dict(start="2024-01-01", end="2024-01-02", nights=2, medians=[75, 74, 72, 71])
    path.write_text(json.dumps(data))
    assert read_baseline(tmp_path) == data
    for override in [dict(nights=3), dict(extra=True), dict(medians=[75, 74, 72, False])]:
        path.write_text(json.dumps(data | override))
        assert read_baseline(tmp_path) is None


def test_distribution_edges_duplicate_and_missing(tmp_path):
    start = datetime(2025, 1, 1, tzinfo=UTC)
    window = dict(start_at=start.isoformat(), end_at=(start + timedelta(hours=4)).isoformat())
    rates = [49, 50, 55, 56, 59, 60, 64, 65, 69, 70, 74, 75, 79, 80, 81, 90] * 6
    samples = [(start.timestamp() + 120 * i, x) for i, x in enumerate(rates)]
    quarters, counts = night_profile(window, lambda *_: samples + samples)
    assert quarters[-1] is None
    assert counts == [6, 12, 12, 12, 12, 12, 12, 18]
    assert night_profile(window, lambda *_: samples[:-1]) == (None, None)
    path = tmp_path / "sleep-quarters.json"
    data = dict(start="2025-01-01", end="2025-01-01", nights=1, medians=[64] * 4, counts=counts)
    path.write_text(json.dumps(data))
    assert read_baseline(tmp_path) == data
    for invalid in [counts[:-1], [-1] + counts[1:], [True] * 8, [0] * 8, [999] * 8]:
        path.write_text(json.dumps(data | dict(counts=invalid)))
        assert read_baseline(tmp_path) is None
