"""Shared, opt-in synthetic sources for manual and scheduled collection."""

from datetime import date

import pytest

from sleepscape.config import Settings
from sleepscape.domain.calendar import dates
from sleepscape.domain.models import FetchResult


@pytest.fixture(autouse=True)
def settings(offline_workspace, monkeypatch):
    def forbid_account(*args, **kwargs):
        pytest.fail("Collection tests must inject a synthetic gateway")

    monkeypatch.setattr("sleepscape.services.collection.GarminGateway", forbid_account)
    return Settings(
        _env_file=None,
        data_dir=offline_workspace / "data",
        timezone="Asia/Shanghai",
        garmin_lookback_days=7,
        garmin_key_file=offline_workspace / "unused-key",
        garmin_token_cache=offline_workspace / "unused-token",
    )


class SyntheticGateway:
    def __init__(self, outcomes, *, fetched_at="2026-02-01T00:00:00Z"):
        self.outcomes = iter(outcomes)
        self.fetched_at = fetched_at
        self.calls = []

    def fetch(self, request):
        self.calls.append(request)
        result = next(self.outcomes)
        if isinstance(result, Exception):
            raise result
        return FetchResult(request, result, self.fetched_at, 200)


def covered(plan, resource):
    return [
        day
        for request in plan
        if request.resource == resource
        for day in dates(
            date.fromisoformat(request.start_date), date.fromisoformat(request.end_date)
        )
    ]
