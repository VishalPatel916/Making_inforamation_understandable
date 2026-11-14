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
# Set to empty (not removed) so backend/.env cannot fill them in with real values
for name in ("CONTACT_PHONE", "CONTACT_EMAIL", "CONTACT_WEBSITE", "VOLUNTEER_TOKEN",
             "TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_WHATSAPP_FROM"):
    os.environ[name] = ""
for name in ("DONORS_CSV", "DONOR_NOTIFICATIONS_CSV", "REQUEST_STATUS_CSV"):
    os.environ.pop(name, None)
# auth.py refuses to import without a database URL; tests never reach the database
# (donor account lookups are replaced below).
os.environ.setdefault("DATABASE_URL", "postgresql://test:test@db.invalid/test")
sys.path.insert(0, str(BACKEND))

# Blood request storage: the CSV fallback by default; TEST_STORE=db runs every test
# against a real SQL database instead (in-memory SQLite standing in for Neon).
TEST_STORE = os.getenv("TEST_STORE", "csv").strip().lower()
os.environ["BLOOD_DATA_STORE"] = "db" if TEST_STORE == "db" else "csv"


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


VOLUNTEER = {"id": 900, "role": "volunteer", "name": "Test Volunteer", "email": "vol@example.com",
             "phone": "9000000900", "blood_group": "-", "address": "-", "city": "Hyderabad"}


@pytest.fixture(autouse=True)
def signed_in_volunteer(monkeypatch):
    """Tests run as a signed-in volunteer unless they sign in as someone else
    (sign_in_as(monkeypatch, user) / sign_in_as(monkeypatch, None) for a guest)."""
    import main
    monkeypatch.setattr(main, "current_user_or_none", lambda request: VOLUNTEER)


def sign_in_as(monkeypatch, user):
    import main
    monkeypatch.setattr(main, "current_user_or_none", lambda request: user)


def sqlite_executor():
    """A db.executor backed by in-memory SQLite. Like Neon's HTTP API, every parameter is
    sent as a string."""
    import re
    import sqlite3
    import threading

    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    lock = threading.Lock()

    def execute(sql, params):
        with lock:
            cur = conn.execute(re.sub(r"\$(\d+)", r"?\1", sql),
                               [None if p is None else str(p) for p in params])
            rows = [dict(r) for r in cur.fetchall()] if cur.description else []
            conn.commit()
            return rows

    return execute, conn


@pytest.fixture
def sqlite_db(monkeypatch):
    """Switch blood request storage to a fresh SQL database for one test."""
    import db

    execute, conn = sqlite_executor()
    monkeypatch.setattr(db, "MODE", "db")
    monkeypatch.setattr(db, "executor", execute)
    monkeypatch.setattr(db, "on_first_ready", [])
    db.reset_for_tests()
    yield conn
    db.reset_for_tests()
    conn.close()


@pytest.fixture(autouse=True)
def store_for_this_run(request):
    """With TEST_STORE=db, every test gets its own empty SQL database."""
    if TEST_STORE == "db":
        request.getfixturevalue("sqlite_db")
