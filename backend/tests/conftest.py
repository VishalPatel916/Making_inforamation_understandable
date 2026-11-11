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
for name in ("DONORS_CSV", "DONOR_NOTIFICATIONS_CSV", "REQUEST_STATUS_CSV"):
    os.environ.pop(name, None)
# auth.py refuses to import without a database URL; tests never reach the database
# (donor account lookups are replaced below).
os.environ.setdefault("DATABASE_URL", "postgresql://test:test@db.invalid/test")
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


@pytest.fixture(autouse=True)
def isolated_notifications(tmp_path, monkeypatch):
    """Every test gets its own empty donor registry, alert and status files, and no
    donor-account database (tests that need accounts set account_lookup themselves)."""
    import notifications

    monkeypatch.setattr(notifications, "DONORS_CSV", tmp_path / "donors.csv")
    monkeypatch.setattr(notifications, "NOTIFICATIONS_CSV", tmp_path / "donor_notifications.csv")
    monkeypatch.setattr(notifications, "STATUS_CSV", tmp_path / "request_status.csv")
    monkeypatch.setattr(notifications, "account_lookup", None)
    return notifications
