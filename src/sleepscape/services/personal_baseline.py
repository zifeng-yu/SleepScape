"""Create a private distribution package from local Garmin daily exports."""

import csv
import json
import math
import os
import tempfile
from datetime import UTC, date, datetime
from pathlib import Path

from sleepscape.domain.personal_trend import METRICS, make_baseline


def _rows(path, columns):
    result = {}
    with Path(path).open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        if (
            not reader.fieldnames
            or len(reader.fieldnames) != len(set(reader.fieldnames))
            or not {"date", *columns} <= set(reader.fieldnames)
        ):
            raise ValueError("invalid_baseline_csv_columns")
        for row in reader:
            day = row["date"]
            try:
                canonical_date = date.fromisoformat(day).isoformat()
            except (ValueError, TypeError):
                raise ValueError("invalid_baseline_csv_date") from None
            if canonical_date != day or day in result:
                raise ValueError("invalid_baseline_csv_date")
            converted = {}
            for key in columns:
                value = row[key]
                if value in ("", None):
                    converted[key] = None
                elif key == "complete":
                    if value.lower() not in ("1", "0", "true", "false"):
                        raise ValueError("invalid_baseline_csv_coverage")
                    converted[key] = value.lower() in ("1", "true")
                elif key in ("steps", "run_count"):
                    try:
                        converted[key] = int(value)
                    except ValueError:
                        raise ValueError("invalid_baseline_csv_number") from None
                else:
                    try:
                        number = float(value)
                    except ValueError:
                        raise ValueError("invalid_baseline_csv_number") from None
                    if not math.isfinite(number):
                        raise ValueError("invalid_baseline_csv_number")
                    converted[key] = number
            result[day] = converted
    return result


def generate_baseline(health_csv, exercise_csv, output, *, version, include_extended=False):
    health = _rows(health_csv, METRICS)
    exercise = _rows(exercise_csv, ("complete", "run_count", "run_km", "other_minutes", "steps"))
    package = make_baseline(
        health,
        exercise,
        version=int(version),
        generated_at=datetime.now(UTC).isoformat(),
        include_extended=include_extended,
    )
    path = Path(output)
    if path.resolve() in (Path(health_csv).resolve(), Path(exercise_csv).resolve()):
        raise ValueError("baseline_output_overlaps_input")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Link-then-unlink publishes atomically without overwriting an existing version.
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(package, f, ensure_ascii=False, sort_keys=True, allow_nan=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.link(tmp, path)
    finally:
        os.unlink(tmp)
    return package
