"""Explicit preparation and selected-date access for personal morning ratings."""

from sleepscape.domain.dashboard_dates import require_visible_night
from sleepscape.services.backup import prepare_optional_schema
from sleepscape.storage import morning_feeling


def prepare(settings):
    return prepare_optional_schema(settings, morning_feeling.available, morning_feeling.migrate)


def get(settings, day):
    require_visible_night(day, settings.dashboard_start_date)
    return morning_feeling.read(settings.data_dir, day)


def put(settings, day, feeling):
    require_visible_night(day, settings.dashboard_start_date)
    return morning_feeling.save(settings.data_dir, day, feeling)
