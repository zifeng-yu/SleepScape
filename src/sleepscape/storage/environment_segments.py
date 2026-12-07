"""Persist local clock segments and project only records affected by a change."""

import json
from bisect import bisect_right

from sleepscape.domain.environment import canonical_json
from sleepscape.domain.environment_clock import Segment, clock_segments, project

TABLE = "environment_clock_segments"
SCHEMA = f"""CREATE TABLE {TABLE} (
 device_id TEXT NOT NULL, boot_id TEXT NOT NULL, start_ms INTEGER NOT NULL, payload TEXT NOT NULL,
 conflict_from_us INTEGER, conflict_to_us INTEGER,
 PRIMARY KEY(device_id,boot_id,start_ms),
 FOREIGN KEY(device_id,boot_id) REFERENCES environment_index_boots(device_id,boot_id)
) WITHOUT ROWID"""
CONFLICT_INDEX = f"""CREATE INDEX environment_clock_conflict ON {TABLE}(conflict_to_us)
                   WHERE conflict_from_us IS NOT NULL"""


def read_segments(db, key, left=None, right=None):
    sql = (
        f"SELECT start_ms,payload,conflict_from_us,conflict_to_us FROM {TABLE} "
        "WHERE device_id=? AND boot_id=?"
    )
    args = key
    if left is not None:
        # Seek the predecessor by primary key: a window can start inside a long edge.
        sql += f""" AND start_ms >= COALESCE((SELECT MAX(start_ms) FROM {TABLE}
                  WHERE device_id=? AND boot_id=? AND start_ms<=?),0) AND start_ms<?"""
        args = (*key, *key, left, right)
    result = []
    for start, payload, low, high in db.execute(sql + " ORDER BY start_ms", args):
        s = Segment.unpack(json.loads(payload))
        if (
            start != s.start
            or (result and result[-1].end > s.start)
            or (low, high) != conflict_bounds(s)
        ):
            raise ValueError("invalid_clock_segments")
        result.append(s)
    return result


def conflict_bounds(segment):
    if segment.overlaps:
        return segment.overlaps[0][0], segment.overlaps[-1][1]
    return None, None


def window_conflict(db, start, end):
    rows = db.execute(
        f"""SELECT s.payload FROM {TABLE} s
        JOIN environment_index_boots b USING(device_id,boot_id)
        WHERE s.conflict_from_us IS NOT NULL AND s.conflict_to_us>? AND s.conflict_from_us<?
        AND b.source_revision=b.indexed_revision AND b.anchor_revision=b.indexed_anchor_revision
        LIMIT 129""",
        (start, end),
    ).fetchall()
    for row in rows[:128]:
        if any(lo < end and hi > start for lo, hi in Segment.unpack(json.loads(row[0])).overlaps):
            return True
    return None if len(rows) > 128 else False


def merged(ranges):
    out = []
    for left, right in sorted(ranges):
        if out and left <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], right))
        else:
            out.append((left, right))
    return out


def update_segments(db, key, anchors, algorithm):
    old = {s.start: s for s in read_segments(db, key)}
    new = {s.start: s for s in clock_segments(anchors, algorithm)}
    touched = {k for k in old.keys() | new.keys() if old.get(k) != new.get(k)}
    db.executemany(
        f"DELETE FROM {TABLE} WHERE device_id=? AND boot_id=? AND start_ms=?",
        ((*key, k) for k in touched if k in old),
    )
    db.executemany(
        f"INSERT INTO {TABLE} VALUES(?,?,?,?,?,?)",
        (
            (*key, k, canonical_json(new[k].pack()), *conflict_bounds(new[k]))
            for k in touched
            if k in new
        ),
    )
    return merged((m[k].start, m[k].end) for k in touched for m in (old, new) if k in m)


def projections(records, segments, version):
    starts = [s.start for s in segments]
    for device, boot, kind, seq, profile, left, right in records:
        begin = max(0, bisect_right(starts, left) - 1)
        stop = bisect_right(starts, right - 1)
        result = project(segments[begin:stop], left * 1000, right * 1000)
        yield (
            device,
            boot,
            kind,
            seq,
            profile,
            result.left,
            result.right,
            result.state,
            None,
            canonical_json(result.ids),
            canonical_json(result.flags),
            version,
        )


def refresh(db, boot, anchors, new_records, accepted_count, force, algorithm):
    key = boot["device_id"], boot["boot_id"]
    version = boot["mapping_version"] + int(force or boot["mapping_json"] is None)
    changes = []
    if (
        force
        or boot["mapping_json"] is None
        or boot["indexed_anchor_revision"] != boot["anchor_revision"]
    ):
        changes = update_segments(db, key, anchors(), algorithm)
    sql = """SELECT r.device_id,r.boot_id,r.record_type,r.seq,r.profile_id,
                  r.mono_start_ms,r.mono_end_ms FROM environment_records r
           WHERE r.device_id=? AND r.boot_id=?"""
    insert = "INSERT OR REPLACE INTO environment_time_index VALUES(?,?,?,?,?,?,?,?,?,?,?,?)"
    full = (
        force
        or new_records is None
        or boot["source_revision"] - boot["indexed_revision"] != accepted_count
    )
    counts = [boot["unknown_count"], boot["conflict_count"]]
    if full:
        rows = db.execute(sql, key)
        db.executemany(insert, projections(rows, read_segments(db, key), version))
    else:
        for left, right in changes:
            rows = db.execute(
                sql + " AND mono_start_ms>? AND mono_start_ms<? AND mono_end_ms>?",
                (*key, left - 60_000, right, left),
            )
            segments = read_segments(db, key, max(0, left - 60_000), right + 60_000)
            db.executemany(insert, projections(rows, segments, version))
        for kind, seq in new_records:
            row = db.execute(sql + " AND r.record_type=? AND r.seq=?", (*key, kind, seq)).fetchone()
            projected = next(projections([row], read_segments(db, key, row[-2], row[-1]), version))
            db.execute(insert, projected)
            counts[0] += projected[7] == "unknown"
            counts[1] += projected[7] == "conflict"
    if full or changes:
        counts = [
            db.execute(
                "SELECT count(*) FROM environment_time_index WHERE device_id=? AND boot_id=? "
                "AND time_quality=?",
                (*key, state),
            ).fetchone()[0]
            for state in ("unknown", "conflict")
        ]
    db.execute(
        """UPDATE environment_index_boots SET indexed_revision=source_revision,
               indexed_anchor_revision=anchor_revision,mapping_version=?,mapping_json='{}',
               indexed_at=strftime('%Y-%m-%dT%H:%M:%fZ','now'),unknown_count=?,conflict_count=?
               WHERE device_id=? AND boot_id=?""",
        (version, *counts, *key),
    )
