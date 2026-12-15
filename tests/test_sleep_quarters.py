import json
from datetime import UTC, datetime, timedelta

from sleepscape.domain.sleep_quarters import night_quarters
from sleepscape.storage.sleep_quarters import read_baseline


def test_bins_half_open_and_gaps():
    begin = datetime(2024, 1, 1, 20, tzinfo=UTC)
    window = dict(start_at=begin.isoformat(), end_at=(begin + timedelta(hours=8)).isoformat())
    samples = [(begin.timestamp() + i * 120, 80 + i // 60) for i in range(241)]
    assert night_quarters(window, lambda *_: samples) == [80, 81, 82, 83]
    assert night_quarters(window, lambda *_: samples[13:]) == [None, 81, 82, 83]
    assert night_quarters(window, lambda *_: samples[60:]) is None
    assert night_quarters({}, lambda *_: samples) is None


def test_private_reference(tmp_path):
    path = tmp_path / "sleep-quarters.json"
    assert read_baseline(tmp_path) is None
    data = dict(start="2024-01-01", end="2024-01-02", nights=2, medians=[75, 74, 72, 71])
    path.write_text(json.dumps(data))
    assert read_baseline(tmp_path) == data
    for override in [dict(nights=3), dict(extra=True), dict(medians=[75, 74, 72, False])]:
        path.write_text(json.dumps(data | override))
        assert read_baseline(tmp_path) is None
