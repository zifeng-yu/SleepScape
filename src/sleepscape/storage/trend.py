"""Optional daily derived heart-rate segments in the existing fact database.

Reading never creates a database or schema. The caller verifies a backup before
invoking the explicit migration; the daily job only upserts after preparation.
"""

import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from sleepscape.storage.reader import DashboardReader, validate_dates
from sleepscape.storage.usage import require_capacity

SCHEMA = """CREATE TABLE daily_hr_segments (
    date TEXT NOT NULL PRIMARY KEY,
    full_avg REAL, full_n INTEGER NOT NULL CHECK(full_n >= 0),
    sleep_avg REAL, sleep_n INTEGER NOT NULL CHECK(sleep_n >= 0),
    awake_avg REAL, awake_n INTEGER NOT NULL CHECK(awake_n >= 0),
    exercise_avg REAL, exercise_n INTEGER NOT NULL CHECK(exercise_n >= 0),
    nonexercise_avg REAL, nonexercise_n INTEGER NOT NULL CHECK(nonexercise_n >= 0),
    computed_at TEXT NOT NULL,
    input_hash TEXT NOT NULL
)"""
FIELDS = (
    "full_avg",
    "full_n",
    "sleep_avg",
    "sleep_n",
    "awake_avg",
    "awake_n",
    "exercise_avg",
    "exercise_n",
    "nonexercise_avg",
    "nonexercise_n",
)
MAX_READ_DATES = 131


class TrendStorageError(Exception):
    """Static errors only; never expose paths, payloads or SQLite text."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)
        self.__suppress_context__ = True


def available(connection) -> bool:
    row = connection.execute(
        "SELECT sql FROM sqlite_master WHERE name='daily_hr_segments'"
    ).fetchone()
    if row is None:
        return False
    if row[0] != SCHEMA:
        raise TrendStorageError("trend_schema_invalid")
    return True


def _writer(directory: Path):
    require_capacity(directory, "write")
    path = directory / "sleepscape.sqlite3"
    if path.is_symlink() or not path.is_file():
        raise TrendStorageError("trend_database_unavailable")
    connection = sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True, timeout=5)
    connection.row_factory = sqlite3.Row
    return connection


def migrate(directory: Path) -> None:
    with closing(_writer(directory)) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        if not available(connection):
            connection.execute(SCHEMA)


def read_window(connection, start: date, end: date) -> dict[str, dict]:
    validate_dates(start, end, MAX_READ_DATES)
    if connection is None or not available(connection):
        raise TrendStorageError("trend_not_initialized")
    rows = connection.execute(
        "SELECT date, full_avg, full_n, sleep_avg, sleep_n, awake_avg, awake_n, "
        "exercise_avg, exercise_n, nonexercise_avg, nonexercise_n, computed_at, input_hash "
        "FROM daily_hr_segments WHERE date BETWEEN ? AND ? ORDER BY date",
        (start.isoformat(), end.isoformat()),
    ).fetchall()
    return {row["date"]: dict(row) for row in rows}


def daily_refresh_dates(connection, run_id: str | None, today: date, zone: ZoneInfo) -> list[date]:
    """Replay this collection's committed HR partitions and recover older unfinished work."""
    days = {
        date.fromisoformat(row[0])
        for row in connection.execute(
            """SELECT DISTINCT start_date FROM requests
               WHERE run_id=? AND resource='heart_rate' AND status IN ('ok','partial','empty')
                 AND start_date=end_date AND start_date < ?""",
            (run_id, today.isoformat()),
        )
    }
    for row in connection.execute(
        """SELECT h.date, h.fetched_at, s.computed_at FROM normalized_records h
           LEFT JOIN daily_hr_segments s ON s.date=h.date
           WHERE h.kind='heart_rate_daily' AND h.resource='heart_rate' AND h.date < ?""",
        (today.isoformat(),),
    ):
        day = date.fromisoformat(row["date"])
        fetched = datetime.fromisoformat(row["fetched_at"])
        if fetched.astimezone(zone).date() > day and (
            row["computed_at"] is None or datetime.fromisoformat(row["computed_at"]) < fetched
        ):
            days.add(day)
    return sorted(days)


def save(
    directory: Path,
    day: date,
    segments: dict,
    input_hash: str,
    *,
    snapshot_at: datetime | None = None,
) -> dict:
    if not isinstance(input_hash, str) or len(input_hash) != 64:
        raise TrendStorageError("trend_input_invalid")
    values = []
    for field in FIELDS:
        value = segments.get(field)
        if field.endswith("_n"):
            if type(value) is not int or value < 0:
                raise TrendStorageError("trend_input_invalid")
        elif value is not None and not isinstance(value, (int, float)):
            raise TrendStorageError("trend_input_invalid")
        values.append(value)
    if segments["sleep_n"] + segments["awake_n"] != segments["full_n"]:
        raise TrendStorageError("trend_partition_invalid")
    if segments["exercise_n"] + segments["nonexercise_n"] != segments["awake_n"]:
        raise TrendStorageError("trend_partition_invalid")
    stamp = (snapshot_at or datetime.now(UTC)).isoformat()
    with closing(_writer(directory)) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        if not available(connection):
            raise TrendStorageError("trend_not_initialized")
        connection.execute(
            """INSERT INTO daily_hr_segments
               (date, full_avg, full_n, sleep_avg, sleep_n, awake_avg, awake_n,
                exercise_avg, exercise_n, nonexercise_avg, nonexercise_n, computed_at, input_hash)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(date) DO UPDATE SET
                 full_avg=excluded.full_avg, full_n=excluded.full_n,
                 sleep_avg=excluded.sleep_avg, sleep_n=excluded.sleep_n,
                 awake_avg=excluded.awake_avg, awake_n=excluded.awake_n,
                 exercise_avg=excluded.exercise_avg, exercise_n=excluded.exercise_n,
                 nonexercise_avg=excluded.nonexercise_avg, nonexercise_n=excluded.nonexercise_n,
                 computed_at=excluded.computed_at, input_hash=excluded.input_hash
               WHERE excluded.computed_at >= daily_hr_segments.computed_at""",
            (day.isoformat(), *values, stamp, input_hash),
        )
        row = connection.execute(
            "SELECT date, nonexercise_avg, nonexercise_n, computed_at "
            "FROM daily_hr_segments WHERE date=?",
            (day.isoformat(),),
        ).fetchone()
        return dict(row)


def prepared(directory: Path) -> bool:
    with DashboardReader(directory) as reader:
        return reader.connection is not None and available(reader.connection)
