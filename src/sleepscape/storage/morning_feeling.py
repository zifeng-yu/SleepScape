"""One current rating per wake date; opening a reader never creates a database."""

import sqlite3
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from sleepscape.domain.morning_feeling import Feeling
from sleepscape.storage.reader import DashboardReader, validate_dates
from sleepscape.storage.schema import check_exact_ddl, write_transaction

VALUES = ", ".join(f"'{value}'" for value in Feeling)
SCHEMA = f"""CREATE TABLE morning_feeling (
    night_date TEXT NOT NULL PRIMARY KEY,
    feeling TEXT NOT NULL CHECK(feeling IN ({VALUES})),
    filled_at TEXT NOT NULL
)"""


def available(connection):
    return check_exact_ddl(
        connection, {"morning_feeling": SCHEMA}, ValueError("morning_feeling_schema_invalid")
    )


def _require_table(connection):
    if connection is None or not available(connection):
        raise ValueError("morning_feeling_not_prepared")


def validate(connection):
    _require_table(connection)
    for day, value, stamp in connection.execute(
        "SELECT night_date,feeling,filled_at FROM morning_feeling"
    ):
        if date.fromisoformat(day).isoformat() != day or datetime.fromisoformat(
            stamp
        ).utcoffset() != timedelta(0):
            raise ValueError("morning_feeling_record_invalid")
        Feeling(value)


def _writer(directory: Path):
    return write_transaction(directory, ValueError("morning_feeling_database_unavailable"))


def migrate(directory):
    with _writer(directory) as connection:
        if not available(connection):
            connection.execute(SCHEMA)


def _record(connection, day):
    row = connection.execute(
        "SELECT night_date, feeling, filled_at FROM morning_feeling WHERE night_date=?",
        (day.isoformat(),),
    ).fetchone()
    return dict(row) if row else None


def read(directory, day):
    with DashboardReader(directory) as reader:
        _require_table(reader.connection)
        return _record(reader.connection, day)


def read_range(connection, start, end):
    """Read only the ratings needed by a caller's existing snapshot."""
    validate_dates(start, end, 92)
    try:
        if connection is None or not available(connection):
            return "not_prepared", {}
        ratings = {}
        for day, value in connection.execute(
            "SELECT night_date, feeling FROM morning_feeling WHERE night_date BETWEEN ? AND ?",
            (start.isoformat(), end.isoformat()),
        ):
            if date.fromisoformat(day).isoformat() != day:
                return "unavailable", {}
            ratings[day] = Feeling(value)
        return "available", ratings
    except (sqlite3.Error, TypeError, ValueError):
        return "unavailable", {}


def save(directory, day, feeling):
    with _writer(directory) as connection:
        _require_table(connection)
        connection.execute(
            """INSERT INTO morning_feeling(night_date, feeling, filled_at) VALUES(?,?,?)
               ON CONFLICT(night_date) DO UPDATE SET feeling=excluded.feeling,
               filled_at=excluded.filled_at WHERE morning_feeling.feeling<>excluded.feeling""",
            (day.isoformat(), feeling.value, datetime.now(UTC).isoformat()),
        )
        return _record(connection, day)
