"""Private aggregate baseline packages; no access to Garmin or medical records."""

from contextlib import contextmanager
from pathlib import Path

from sleepscape.domain.personal_trend import validate_baseline
from sleepscape.json_codec import canonical_json, load_unique_json
from sleepscape.storage.schema import check_optional_ddl, fact_database
from sleepscape.storage.usage import require_capacity

MAX_BYTES = 512 * 1024
SQL = {
    "personal_trend_packages": """CREATE TABLE personal_trend_packages (
    version INTEGER PRIMARY KEY CHECK(version > 0),
    digest TEXT NOT NULL,
    payload TEXT NOT NULL
)""",
    "personal_trend_active": """CREATE TABLE personal_trend_active (
    singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
    version INTEGER NOT NULL REFERENCES personal_trend_packages(version)
)""",
}


class PersonalTrendError(ValueError):
    """Stable error codes suitable for CLI diagnostics."""


def available(db):
    return check_optional_ddl(db, SQL, PersonalTrendError, "personal_trend")


@contextmanager
def writer(directory: Path):
    require_capacity(directory, "write")
    with (
        fact_database(
            directory, writable=True, timeout=5, error=PersonalTrendError, prefix="personal_trend"
        ) as db,
        db,
    ):
        db.execute("BEGIN IMMEDIATE")
        yield db


def migrate(directory):
    with writer(directory) as db:
        if not available(db):
            for statement in SQL.values():
                db.execute(statement)


def decode(row):
    version, digest, payload = row
    if not isinstance(payload, str) or len(payload.encode()) > MAX_BYTES:
        raise PersonalTrendError("personal_trend_package_invalid")
    try:
        package = load_unique_json(payload)
        validate_baseline(package)
        if version != package["version"] or digest != package["digest"]:
            raise ValueError
    except (KeyError, TypeError, ValueError, OverflowError, RecursionError):
        raise PersonalTrendError("personal_trend_package_invalid") from None
    return package


def read_active(db):
    if db is None or not available(db):
        return "not_initialized", None
    row = db.execute(
        "SELECT a.version,p.digest,p.payload FROM personal_trend_active a "
        "LEFT JOIN personal_trend_packages p ON p.version=a.version WHERE a.singleton=1"
    ).fetchone()
    if row is None:
        if db.execute("SELECT 1 FROM personal_trend_packages LIMIT 1").fetchone():
            raise PersonalTrendError("personal_trend_active_invalid")
        return "not_imported", None
    return "available", decode(row)


def validate(db):
    """Validate all stored packages, including inactive rollback versions."""
    for row in db.execute("SELECT version,digest,payload FROM personal_trend_packages"):
        decode(row)
    read_active(db)


def set_active(db, version):
    db.execute(
        "INSERT INTO personal_trend_active VALUES(1,?) "
        "ON CONFLICT(singleton) DO UPDATE SET version=excluded.version",
        (version,),
    )


def install(directory, package):
    version, digest = package["version"], package["digest"]
    with writer(directory) as db:
        if not available(db):
            raise PersonalTrendError("personal_trend_not_initialized")
        row = db.execute(
            "SELECT version,digest,payload FROM personal_trend_packages WHERE version=?", (version,)
        ).fetchone()
        if row is not None:
            if decode(row)["digest"] != digest:
                raise PersonalTrendError("personal_trend_version_conflict")
            # Replaying an old import must not silently reverse an explicit rollback.
            return "already_imported"
        db.execute(
            "INSERT INTO personal_trend_packages VALUES(?,?,?)",
            (version, digest, canonical_json(package)),
        )
        set_active(db, version)
    return "imported"


def activate(directory, version):
    if type(version) is not int or not 0 < version < 2**63:
        raise PersonalTrendError("personal_trend_version_invalid")
    with writer(directory) as db:
        if not available(db):
            raise PersonalTrendError("personal_trend_not_initialized")
        row = db.execute(
            "SELECT version,digest,payload FROM personal_trend_packages WHERE version=?", (version,)
        ).fetchone()
        if row is None:
            raise PersonalTrendError("personal_trend_version_unknown")
        decode(row)
        set_active(db, version)
    return {"status": "activated", "version": version}
