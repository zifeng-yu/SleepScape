"""Deterministic local clock segments. All interpolation uses unbounded integer arithmetic."""

from bisect import bisect_right
from collections import defaultdict
from dataclasses import astuple, dataclass, replace
from itertools import groupby, pairwise

from sleepscape.domain.environment import MAX_SAFE_INTEGER
from sleepscape.domain.environment_time import MAX_UTC_US, MIN_UTC_US, _snapshot

ALGORITHM = "boot-local-anchors-2"
SEGMENT_POLICIES = frozenset({"boot-local-anchors-1", ALGORITHM})
MINUTE_MS = 60_000
MAX_WINDOW_US = 60_012_000
BYPASS = "isolated_anchor_bypassed"
CONFLICT = "anchor_conflict"
UNKNOWN = "no_usable_time_anchor"


@dataclass(frozen=True, slots=True)
class Segment:
    start: int  # half-open device milliseconds
    end: int
    origin: int
    utc: int | None
    rise: int  # microseconds over run milliseconds
    run: int
    ids: tuple[str, ...]
    source: str
    flag: str = ""
    overlaps: tuple[tuple[int, int], ...] = ()

    def at(self, mono_us):
        return self.utc + (mono_us - self.origin * 1000) * self.rise // (self.run * 1000)

    def pack(self):
        return astuple(self)

    @classmethod
    def unpack(cls, data):
        start, end, origin, utc, rise, run, ids, source, flag, overlaps = data
        if (
            any(type(v) is not int for v in (start, end, origin, rise, run))
            or not 0 <= start < end <= MAX_SAFE_INTEGER
            or not 0 <= origin <= MAX_SAFE_INTEGER
            or not (run > 0 and rise > 0)
            or (utc is not None and type(utc) is not int)
            or source not in {"ntp", "host_usb", "mixed"}
            or flag not in {"", BYPASS, CONFLICT}
            or (utc is None) != (flag == CONFLICT)
            or not isinstance(ids, list)
            or not ids
            or any(not isinstance(i, str) or not 1 <= len(i) <= 64 for i in ids)
            or any(type(lo) is not int or type(hi) is not int or lo >= hi for lo, hi in overlaps)
        ):
            raise ValueError("invalid_clock_segment")
        return cls(
            start,
            end,
            origin,
            utc,
            rise,
            run,
            tuple(ids),
            source,
            flag,
            tuple(tuple(pair) for pair in overlaps),
        )


@dataclass(frozen=True, slots=True)
class Interval:
    left: int | None
    right: int | None
    state: str
    ids: tuple[str, ...]
    flags: tuple[str, ...]


def project(segments, start_us, end_us):
    """Project using only intersecting segments; never bridge a discontinuity."""
    if not 0 <= start_us < end_us <= MAX_SAFE_INTEGER * 1000:
        raise ValueError("invalid_monotonic_interval")
    pos = start_us
    first = last = source = None
    ids, flags = {}, {}
    missing = False
    for s in segments:
        left, right = max(start_us, s.start * 1000), min(end_us, s.end * 1000)
        if right <= left:
            continue
        ids.update(dict.fromkeys(s.ids))
        if s.utc is None:
            return Interval(None, None, "conflict", tuple(ids), (CONFLICT,))
        u, v = s.at(left), s.at(right)
        if any(lo < v and hi > u for lo, hi in s.overlaps):
            return Interval(None, None, "conflict", tuple(ids), (CONFLICT,))
        if pos == left and last is not None and (last != u or source != s.source):
            return Interval(None, None, "conflict", tuple(ids), (CONFLICT,))
        missing |= left != pos
        if first is None:
            first = u
        last, pos, source = v, right, s.source
        if s.flag:
            flags[s.flag] = None
    if missing or pos != end_us or first is None:
        return Interval(None, None, "unknown", tuple(ids), (UNKNOWN,))
    if not MIN_UTC_US <= first < last <= MAX_UTC_US:
        return Interval(None, None, "unknown", tuple(ids), ("utc_out_of_range",))
    return Interval(first, last, "estimated", tuple(ids), ("clock_drift_unverified", *flags))


@dataclass(frozen=True, slots=True)
class _Node:
    m: int
    u: int | None
    ids: tuple[str, ...]


def _nodes(anchors, usb):
    ordered = sorted(anchors, key=lambda a: a.order)
    for _, group in groupby(
        ordered, key=lambda a: a.monotonic_ms // (5 * MINUTE_MS) if usb else a.monotonic_ms
    ):
        block = list(group)
        ids = tuple(a.anchor_id for a in block)
        offsets = sorted(a.offset_us for a in block)
        if (
            any(
                a.monotonic_ms == b.monotonic_ms and a.utc_us != b.utc_us
                for a, b in pairwise(block)
            )
            or offsets[-1] - offsets[0] > 250_000
        ):
            # Both edges of an ambiguous USB cell are barriers.
            yield _Node(block[0].monotonic_ms, None, ids)
            if block[-1].monotonic_ms != block[0].monotonic_ms:
                yield _Node(block[-1].monotonic_ms, None, ids)
        else:
            median = offsets[(len(block) - 1) // 2]
            anchor = next(a for a in block if a.offset_us == median)
            yield _Node(anchor.monotonic_ms, anchor.utc_us, ids)


def _compatible(a, b, limit):
    if a.u is None or b.u is None or not 0 < b.m - a.m <= limit:
        return False
    d = (b.m - a.m) * 1000
    return b.u > a.u and abs(b.u - a.u - d) * 1_000_000 <= min(
        250_000 * 1_000_000 + 50 * d, 200 * d
    )


def _source_segments(nodes, source):
    usb = source == "host_usb"
    limit = (10 if usb else 180) * MINUTE_MS
    horizon = (5 if usb else 75) * MINUTE_MS
    edges = [_compatible(a, b, limit) for a, b in pairwise(nodes)]
    skip = {
        i
        for i in range(3, len(nodes) - 3)
        if nodes[i].u is not None
        and not edges[i - 1]
        and not edges[i]
        and all(edges[i - 3 : i - 1])
        and all(edges[i + 1 : i + 3])
        and _compatible(nodes[i - 1], nodes[i + 1], limit)
    }
    kept = [(i, n) for i, n in enumerate(nodes) if i not in skip]
    edges = [_compatible(a, b, limit) for (_, a), (_, b) in pairwise(kept)]
    # Split at each incompatible edge. A run after a contradiction requires
    # two corroborating edges; an isolated endpoint cannot license extrapolation.
    begin = 0
    result = []
    for end in [i for i, good in enumerate(edges) if not good] + [len(kept) - 1]:
        run = kept[begin : end + 1]
        a, b = run[0][1], run[-1][1]
        prev = kept[begin - 1][1] if begin else None
        after = kept[end + 1][1] if end + 1 < len(kept) else None
        before_jump = prev is not None and (a.m - prev.m <= limit or prev.u is None)
        after_jump = after is not None and (after.m - b.m <= limit or after.u is None)
        minimum_nodes = 3 if before_jump else 2
        trusted = a.u is not None and (len(run) >= minimum_nodes or len(kept) == 1)
        if trusted:
            if not before_jump and a.m:
                result.append(Segment(max(0, a.m - horizon), a.m, a.m, a.u, 1000, 1, a.ids, source))
            for (i, x), (j, y) in pairwise(run):
                bypass = j > i + 1
                ids = x.ids + (nodes[i + 1].ids if bypass else ()) + y.ids
                result.append(
                    Segment(
                        x.m,
                        y.m,
                        x.m,
                        x.u,
                        y.u - x.u,
                        y.m - x.m,
                        ids,
                        source,
                        BYPASS if bypass else "",
                    )
                )
            if not after_jump and b.m < MAX_SAFE_INTEGER:
                result.append(
                    Segment(
                        b.m, min(MAX_SAFE_INTEGER, b.m + horizon), b.m, b.u, 1000, 1, b.ids, source
                    )
                )
        elif len(run) > 1 or before_jump or after_jump or a.u is None:
            lo = a.m if prev else max(0, a.m - horizon)
            hi = b.m if after else min(MAX_SAFE_INTEGER, b.m + horizon)
            if lo < hi:
                result.append(Segment(lo, hi, lo, None, 1000, 1, a.ids, source, CONFLICT))
        if after_jump:
            # Bounding witnesses, not an assigned timestamp for the disputed records.
            bounds = ()
            if b.u is not None and after.u is not None and b.u != after.u:
                bounds = (tuple(sorted((b.u, after.u))),)
            result.append(
                Segment(
                    b.m, after.m, b.m, None, 1000, 1, b.ids + after.ids, source, CONFLICT, bounds
                )
            )
        begin = end + 1
    return result


def _sweep(intervals):
    changes = defaultdict(list)
    for i, (left, right) in enumerate(intervals):
        changes[left].append((i, True))
        changes[right].append((i, False))
    active = set()
    previous = None
    for pos in sorted(changes):
        if active and previous is not None:
            yield previous, pos, active
        for i, adding in changes[pos]:
            if adding:
                active.add(i)
            else:
                active.remove(i)
        previous = pos


def clock_segments(anchors, algorithm=ALGORITHM):
    if algorithm not in SEGMENT_POLICIES:
        raise ValueError("unsupported_clock_policy")
    by_source = defaultdict(list)
    for raw in anchors:
        a = _snapshot(raw)
        if not raw.quality and a.uncertainty_us <= 250_000:
            by_source[a.source].append(a)
    raw = []
    for source, group in sorted(by_source.items()):
        raw.extend(_source_segments(list(_nodes(group, source == "host_usb")), source))
    pieces = []
    for left, right, active in _sweep([(s.start, s.end) for s in raw]):
        if len(active) == 1:
            pieces.append(replace(raw[next(iter(active))], start=left, end=right))
        else:
            ids = tuple(sorted({a for i in active for a in raw[i].ids}))
            pieces.append(Segment(left, right, left, None, 1000, 1, ids, "mixed", CONFLICT))
    # Isolate only the UTC intersections of distinct monotonic pieces.
    valid = [s for s in pieces if s.utc is not None]
    overlaps = []
    for lo, hi, active in _sweep([(s.at(s.start * 1000), s.at(s.end * 1000)) for s in valid]):
        if len(active) > 1:
            if overlaps and overlaps[-1][1] == lo:
                overlaps[-1] = (overlaps[-1][0], hi)
            else:
                overlaps.append((lo, hi))
    ends = [right for _, right in overlaps]
    result = []
    latest_utc = None
    for s in pieces:
        if s.utc is not None:
            lo, hi = s.at(s.start * 1000), s.at(s.end * 1000)
            blocked = []
            # A large backward step can put the entire new piece before the
            # first observed UTC, with no literal overlap. Never publish that
            # reversed chronology. Resume where the new clock catches up.
            if algorithm == ALGORITHM and latest_utc is not None and lo < latest_utc:
                blocked.append((lo, min(hi, latest_utc)))
            i = bisect_right(ends, lo)
            while i < len(overlaps) and overlaps[i][0] < hi:
                left, right = max(lo, overlaps[i][0]), min(hi, overlaps[i][1])
                if blocked and left <= blocked[-1][1]:
                    blocked[-1] = (blocked[-1][0], max(blocked[-1][1], right))
                else:
                    blocked.append((left, right))
                i += 1
            latest_utc = hi if latest_utc is None else max(latest_utc, hi)
            s = replace(s, overlaps=tuple(blocked))
        result.append(s)
    return result
