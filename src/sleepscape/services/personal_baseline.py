"""Create a private distribution package from local Garmin daily exports."""

import csv
import json
import math
from datetime import UTC, date, datetime
from pathlib import Path

from sleepscape.domain.personal_trend import METRICS, make_baseline
from sleepscape.storage.reports import private_text_output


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
    def combine(files, columns):
        result = {}
        for file in files:
            rows = _rows(file, columns)
            if result.keys() & rows.keys():
                raise ValueError("overlapping_baseline_csv_dates")
            result.update(rows)
        return result

    health_files = health_csv if isinstance(health_csv, list) else [health_csv]
    exercise_files = exercise_csv if isinstance(exercise_csv, list) else [exercise_csv]
    health = combine(health_files, METRICS)
    exercise = combine(
        exercise_files, ("complete", "run_count", "run_km", "other_minutes", "steps")
    )
    package = make_baseline(
        health,
        exercise,
        version=int(version),
        generated_at=datetime.now(UTC).isoformat(),
        include_extended=include_extended,
    )
    path = Path(output)
    if path.resolve() in {Path(f).resolve() for f in health_files + exercise_files}:
        raise ValueError("baseline_output_overlaps_input")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with private_text_output(path, replace=False) as stream:
        json.dump(package, stream, ensure_ascii=False, sort_keys=True, allow_nan=False)
        stream.write("\n")
    return package
