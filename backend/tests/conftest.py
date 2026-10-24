"""Test setup: point all runtime data at a temporary folder before the app is imported,
so tests never touch data/ or the real CSV files, and never need a helpline or token."""

import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="bw-tests-"))

os.environ["DATA_DIR"] = str(TMP)
os.environ["REQUEST_RESPONSES_CSV"] = str(TMP / "request_responses.csv")
os.environ.pop("BLOOD_REQUESTS_CSV", None)
os.environ.pop("CONTACT_PHONE", None)
os.environ.pop("VOLUNTEER_TOKEN", None)
sys.path.insert(0, str(BACKEND))


def pytest_sessionfinish(session, exitstatus):
    shutil.rmtree(TMP, ignore_errors=True)


@pytest.fixture
def requests_csv(tmp_path, monkeypatch):
    """An empty request file for one test."""
    import blood_service

    path = tmp_path / "requests.csv"
    monkeypatch.setattr(blood_service, "PATIENT_CSV", path)
    return path
