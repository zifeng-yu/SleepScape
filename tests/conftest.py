"""Opt-in isolation for tests that construct application settings."""

import os

import pytest
import requests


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
    return isolated_workspace
