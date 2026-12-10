"""Pure daily heart-rate segment averages; no I/O, configuration or mutable globals."""

from statistics import mean


def _average(values: list[int]) -> float | None:
    return round(mean(values), 1) if values else None


def _windows(values) -> list[tuple[int, int]]:
    result = []
    for start, end in values:
        if start is None or end is None:
            continue
        result.append((int(start), int(end)))
    return result


def _inside(timestamp: int, windows: list[tuple[int, int]]) -> bool:
    return any(start <= timestamp <= end for start, end in windows)


def daily_segments(points, sleep_windows, activity_windows) -> dict:
    """Classify one local calendar day's samples into sleep / exercise / still-awake.

    ``points`` are ``(epoch_ms, bpm)`` pairs; null or non-positive bpm are dropped.
    Sleep windows take precedence; exercise windows only remove awake samples, so
    ``sleep_n + exercise_n + nonexercise_n == full_n``. Averages are simple means of
    the retained samples: no time weighting, zero fill or interpolation.
    """
    samples = [
        (int(timestamp), int(bpm))
        for timestamp, bpm in points
        if timestamp is not None and bpm is not None and int(bpm) > 0
    ]
    sleep = _windows(sleep_windows)
    activity = _windows(activity_windows)
    full, asleep, awake, moving, still = [], [], [], [], []
    for timestamp, bpm in samples:
        full.append(bpm)
        if _inside(timestamp, sleep):
            asleep.append(bpm)
            continue
        awake.append(bpm)
        if _inside(timestamp, activity):
            moving.append(bpm)
        else:
            still.append(bpm)
    return {
        "full_avg": _average(full),
        "full_n": len(full),
        "sleep_avg": _average(asleep),
        "sleep_n": len(asleep),
        "awake_avg": _average(awake),
        "awake_n": len(awake),
        "exercise_avg": _average(moving),
        "exercise_n": len(moving),
        "nonexercise_avg": _average(still),
        "nonexercise_n": len(still),
    }


def trailing_average(values: list[float | None], window: int = 7) -> list[float | None]:
    """Trailing mean of the available values in the last ``window`` entries."""
    result = []
    for index in range(len(values)):
        sample = [
            value for value in values[max(0, index - window + 1) : index + 1] if value is not None
        ]
        result.append(round(mean(sample), 1) if sample else None)
    return result
