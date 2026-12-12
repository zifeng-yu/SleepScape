"""Opt-in isolation for tests that construct application settings."""

import os
from datetime import date
from urllib.request import OpenerDirector

import pytest
import requests

from sleepscape.config import Settings


@pytest.fixture
def isolated_workspace(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for key in os.environ.copy():
        if key.upper().startswith(("SLEEPSCAPE_", "GARMIN_PERSONAL_API_")):
            monkeypatch.delenv(key)
    return tmp_path


@pytest.fixture
def offline_workspace(isolated_workspace, monkeypatch):
    def forbid_request(*args, **kwargs):
        pytest.fail("Offline tests must not send network requests")

    monkeypatch.setattr(requests.Session, "send", forbid_request)
    monkeypatch.setattr(OpenerDirector, "open", forbid_request)
    return isolated_workspace


@pytest.fixture
def dashboard_settings(offline_workspace):
    return Settings(
        _env_file=None, data_dir=offline_workspace / "data", dashboard_start_date=date(2026, 1, 1)
    )
