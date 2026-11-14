"""Copy blood request data from the CSV files into the database.

Runs by itself the first time a server reaches an empty `blood_requests` table, and can
be run by hand (backend/scripts/import_csv_to_db.py) to bring in a teammate's local data.
Rows whose ID is already in the database are skipped, so running it twice is safe.

Sources, in data/ (or the paths set in backend/.env):
  patient_requests.csv  (or the sample patient_side.csv when there is none)
  request_responses.csv, donor_notifications.csv, request_status.csv
"""

import csv
import hashlib
import logging
import os
import re
from pathlib import Path

try:
    from backend import db
    from backend.blood_service import DATA_DIR, PATIENT_CSV, SEED_REQUESTS_CSV
except ImportError:
    import db
    from blood_service import DATA_DIR, PATIENT_CSV, SEED_REQUESTS_CSV

logger = logging.getLogger("uvicorn.error")


def _read(path: Path, key: str) -> list[dict]:
    if not path.is_file():
        return []
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = []
        for row in csv.DictReader(f):
            if None in row or not (row.get(key) or "").strip():
                continue
            # The CSV files put ' before values starting with = + - @ (spreadsheet safety)
            rows.append({k: re.sub(r"^'(?=[=+\-@])", "", (v or "").strip()) for k, v in row.items() if k})
        return rows


def _paths() -> dict[str, Path]:
    return {
        "requests": PATIENT_CSV if PATIENT_CSV.is_file() else SEED_REQUESTS_CSV,
        "responses": Path(os.getenv("REQUEST_RESPONSES_CSV", DATA_DIR / "request_responses.csv")),
        "notifications": Path(os.getenv("DONOR_NOTIFICATIONS_CSV", DATA_DIR / "donor_notifications.csv")),
        "status": Path(os.getenv("REQUEST_STATUS_CSV", DATA_DIR / "request_status.csv")),
    }


def import_csv(paths: dict[str, Path] | None = None) -> dict[str, int]:
    """Copy every CSV row into the database. Returns how many rows each file had."""
    paths = paths or _paths()
    requests = _read(paths["requests"], "Request_ID")
    numbered = []
    for r in requests:
        m = re.fullmatch(r"REQ-(\d+)", r["Request_ID"].strip().upper())
        if m:
            r["Request_ID"] = r["Request_ID"].strip().upper()
            numbered.append(r)
    db.insert("blood_requests", db.REQUEST_FIELDS, numbered,
              extra={"num": lambda r: int(r["Request_ID"].split("-")[1])})
    responses = _read(paths["responses"], "Response_ID")
    db.insert("request_responses", db.RESPONSE_FIELDS, responses)
    notes = _read(paths["notifications"], "Notification_ID")
    db.insert("donor_notifications", db.NOTIFICATION_FIELDS, notes)
    status = _read(paths["status"], "Request_ID")
    # Same row -> same ID, so importing the same file twice adds nothing
    db.insert("request_status", [f for f in db.STATUS_FIELDS if f != "Status_ID"], status,
              extra={"status_id": lambda r: "ST-" + hashlib.sha1(
                  "|".join(r.get(k, "") for k in ("Request_ID", "Status", "Note", "Updated_By", "Updated_At"))
                  .encode()).hexdigest()[:16].upper()})
    return {"requests": len(numbered), "responses": len(responses),
            "notifications": len(notes), "status": len(status), "source": str(paths["requests"])}


def import_csv_if_empty() -> None:
    if db.executor("SELECT COUNT(*) AS n FROM blood_requests", [])[0]["n"] not in (0, "0"):
        return
    counts = import_csv()
    logger.info("Copied CSV data into the database: %s", counts)
