"""Within-night heart rate, independent of sleep stage estimates."""

from datetime import datetime
from math import isfinite
from statistics import median


def valid_rate(value):
    return type(value) in (int, float) and 0 < value < 255 and isfinite(value)


def partition(start, end, points):
    """Group observed two-minute samples by elapsed time in [start, end)."""
    duration = end - start
    if not 14400 <= duration <= 86400:
        return None
    groups = [[] for _ in range(4)]
    seen = set()
    for timestamp, rate in points:
        if not start <= timestamp < end or not valid_rate(rate):
            continue
        slot = int((timestamp - start) // 120)
        if slot in seen:
            continue
        seen.add(slot)
        groups[min(3, int(4 * (timestamp - start) / duration))].append(rate)
    if len(seen) * 120 < duration * 0.8:
        return None
    return groups


def night_quarters(sleep, points):
    try:
        begin, finish = (datetime.fromisoformat(sleep[k]) for k in ("start_at", "end_at"))
        if begin.tzinfo is None or finish.tzinfo is None:
            return None
    except (KeyError, TypeError, ValueError):
        return None
    a, b = begin.timestamp(), finish.timestamp()
    groups = partition(a, b, points(a, b))
    if groups is None:
        return None
    return [median(group) if len(group) * 120 >= (b - a) * 0.2 else None for group in groups]
