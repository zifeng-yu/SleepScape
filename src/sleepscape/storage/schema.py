"""Inspect optional SQLite schemas and open the existing SleepScape fact database."""

import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from sleepscape.storage.usage import require_capacity

BASE_TABLES = ("runs", "raw_snapshots", "normalized_records", "requests")


def cursor_dicts(cursor):
    columns = [column[0] for column in cursor.description]
    for row in cursor:
        yield dict(zip(columns, row, strict=True))


def schema_objects(connection, names):
    slots = ",".join("?" for _ in names)
    rows = connection.execute(
        f"SELECT name,sql FROM sqlite_master WHERE name COLLATE NOCASE IN ({slots})",
        tuple(names),
    )
    # A trigger can share a table's name. Keep collisions invalid, never absent.
    objects = {}
    for name, sql in rows:
        objects[name] = None if name in objects else sql
    return objects


def check_exact_ddl(connection, ddl, invalid):
    """Optional objects whose stored SQL must match verbatim, including whitespace."""
    found = schema_objects(connection, ddl)
    if found and found != ddl:
        raise invalid
    return bool(found)


def check_optional_ddl(connection, ddl, error, prefix):
    objects = schema_objects(connection, ddl)
    if not objects:
        return False
    if objects.keys() != ddl.keys():
        raise error(f"{prefix}_schema_incomplete")
    for name, expected in ddl.items():
        sql = objects[name]
        if not sql or sql.lower().split() != expected.lower().split():
            raise error(f"{prefix}_schema_invalid")
    return True


@contextmanager
def write_transaction(directory: Path, unavailable):
    """Write rows in an existing database without implicitly creating it."""
    require_capacity(directory, "write")
    path = directory / "sleepscape.sqlite3"
    if path.is_symlink() or not path.is_file():
        raise unavailable
    with (
        closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True, timeout=5)) as db,
        db,
    ):
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        yield db


@contextmanager
def fact_database(data_dir, *, writable, timeout, error, prefix):
    path = Path(data_dir) / "sleepscape.sqlite3"
    if path.is_symlink() or path.parent.is_symlink():
        raise error(f"{prefix}_source_unavailable")
    if not path.exists() and not writable:
        yield None
        return
    if not path.is_file():
        raise error(f"{prefix}_source_unavailable")
    mode = "rw" if writable else "ro"
    with closing(
        sqlite3.connect(path.resolve().as_uri() + f"?mode={mode}", uri=True, timeout=timeout)
    ) as db:
        db.execute("PRAGMA foreign_keys=ON")
        if not writable:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not tables.issuperset(BASE_TABLES):
            raise error(f"{prefix}_base_schema_invalid")
        yield db
