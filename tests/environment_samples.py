"""Synthetic room measurements use the same instrument configuration as firmware registration."""

import json
from pathlib import Path

from sleepscape.domain.environment import EnvironmentBatch, MeasurementProfile
from sleepscape.storage import environment
from sleepscape.storage.environment_index import migrate_index, rebuild_index

PROFILE_TEMPLATE = Path(__file__).resolve().parents[1] / "firmware/profile.example.json"


def sample_profile():
    fields = json.loads(PROFILE_TEMPLATE.read_bytes())
    fields["placement_id"] = "synthetic-bedside"
    return MeasurementProfile.model_validate(fields)


def sample_batch():
    return json.loads((Path(__file__).parent / "fixtures/environment-batch.json").read_bytes())


def seed_environment_index(data_dir, payload, profile):
    environment.register_local(data_dir, payload["device_id"], "synthetic-profile", profile)
    environment.ingest(data_dir, payload["device_id"], EnvironmentBatch.model_validate(payload))
    migrate_index(data_dir)
    rebuild_index(data_dir)


def merged_sound_event():
    return {
        "record_type": "event",
        "seq": 0,
        "measurement_profile_id": "synthetic-profile",
        "mono_start_ms": 0,
        "mono_end_ms": 60000,
        "quality": ["merged"],
        "event_kind": "relative_sound",
        "active_duration_ms": 2000,
        "max_1s_rms_dbfs": -30.0,
        "baseline_dbfs": None,
        "threshold_profile_id": "relative-sound-60s-10db-6db",
        "merged": True,
        "incomplete": False,
    }
