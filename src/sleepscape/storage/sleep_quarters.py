"""Private, optional aggregate file. Only validated fields leave this module."""

import json
from datetime import date

from sleepscape.domain.sleep_quarters import BAND_EDGES, valid_rate


def read_baseline(data_dir):
    path = data_dir / "sleep-quarters.json"
    try:
        if path.is_symlink() or path.stat().st_size > 2048:
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or set(data) - {"counts"} != {
            "start",
            "end",
            "nights",
            "medians",
        }:
            return None
        start, end = (date.fromisoformat(data[k]) for k in ("start", "end"))
        n = data["nights"]
        values = data["medians"]
        if type(n) is not int or not 1 <= n <= (end - start).days + 1:
            return None
        if not isinstance(values, list) or len(values) != 4 or not all(map(valid_rate, values)):
            return None
        if "counts" in data:
            counts = data["counts"]
            if not (
                isinstance(counts, list)
                and len(counts) == len(BAND_EDGES) + 1
                and all(type(x) is int and x >= 0 for x in counts)
                and 96 * n <= sum(counts) <= 720 * n
            ):
                return None
        return data
    except (ValueError, TypeError, OSError, RecursionError):
        return None
