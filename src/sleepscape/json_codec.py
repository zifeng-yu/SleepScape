"""JSON formats used at SleepScape's input and persistence boundaries."""

import json


def canonical_json(value, *, ensure_ascii=False) -> str:
    """Stable text for stored facts and hashes, using the caller’s wire encoding."""
    return json.dumps(
        value, ensure_ascii=ensure_ascii, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def _unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate_json_key")
        value[key] = item
    return value


def _invalid_constant(value):
    raise ValueError("nonfinite_json_number")


def load_unique_json(raw: str | bytes) -> object:
    """Reject repeated keys and the nonstandard NaN and Infinity literals."""
    return json.loads(raw, object_pairs_hook=_unique_object, parse_constant=_invalid_constant)
