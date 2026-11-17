"""Shared storage for the blood request system in Neon Postgres.

Blood requests, donor alerts, donor replies ("I can donate") and the request status log
live in four tables, so every server (each teammate's laptop, a deployed server, the
WhatsApp bot) sees the same data. User accounts stay in the `users` table (auth.py).

Queries go over Neon's HTTPS SQL endpoint, like auth.py, so port 5432 does not need to be
open. When DATABASE_URL is not set, the code falls back to CSV files in data/ (local
development only). BLOOD_DATA_STORE=csv or =db forces one or the other.

The SQL here is plain enough to also run on SQLite, which the tests use as a stand-in.
"""

import logging
import os
import re
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any, Callable, Optional

import requests
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent / ".env")
logger = logging.getLogger("uvicorn.error")

DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
MODE = os.getenv("BLOOD_DATA_STORE", "auto").strip().lower()  # auto | db | csv


class DatabaseError(RuntimeError):
    pass


def enabled() -> bool:
    if MODE == "csv":
        return False
    if MODE == "db":
        return True
    return bool(DATABASE_URL)


# One HTTP session for every query: it keeps the HTTPS connection to Neon open, so a
# query no longer pays for a new connection and TLS handshake each time.
_http = requests.Session()
_http.mount("https://", requests.adapters.HTTPAdapter(pool_connections=4, pool_maxsize=32))


def _neon_http(sql: str, params: list[Any]) -> list[dict]:
    parsed = urllib.parse.urlparse(DATABASE_URL)
    body: dict[str, Any] = {"query": sql}
    if params:
        body["params"] = [None if p is None else str(p) for p in params]
    try:
        resp = _http.post(
            f"https://{parsed.hostname}/sql",
            headers={"Content-Type": "application/json", "Neon-Connection-String": DATABASE_URL},
            json=body, timeout=20,
        )
    except requests.RequestException as exc:
        raise DatabaseError(f"Database unreachable: {exc}") from exc
    if resp.status_code != 200:
        raise DatabaseError(f"Database error: {resp.text[:300]}")
    return resp.json().get("rows", [])


# Tests replace this with a SQLite executor: (sql with $1.. placeholders, params) -> rows
executor: Callable[[str, list[Any]], list[dict]] = _neon_http


def query(sql: str, params: Optional[list[Any]] = None) -> list[dict]:
    ensure_schema()
    return executor(sql, list(params or []))


# ---------------------------------------------------------------------------
# Tables: column names are the CSV field names in lower case
# ---------------------------------------------------------------------------

REQUEST_FIELDS = [
    "Request_ID", "Patient_First_Name", "Patient_Last_Name", "Age", "Gender",
    "Blood_Group_Required", "Component_Required", "Units_Required", "Urgency_Level",
    "Diagnosis_Reason", "Hospital_Name", "State", "City_District", "Pincode",
    "Attendant_Name", "Attendant_Contact", "Request_Date", "Required_By_Date",
]
RESPONSE_FIELDS = ["Response_ID", "Request_ID", "Donor_Name", "Phone", "Blood_Group",
                   "Responder_Role", "Note", "Accepted_At"]
NOTIFICATION_FIELDS = ["Notification_ID", "Request_ID", "Donor_Key", "Donor_Name", "Phone", "Email",
                       "Blood_Group", "City", "Source", "Eligible_Hint", "Status", "Note",
                       "Created_At", "Responded_At"]
STATUS_FIELDS = ["Status_ID", "Request_ID", "Status", "Note", "Updated_By", "Updated_At"]
# Which account made a request, so a patient can follow their own requests
OWNER_FIELDS = ["Request_ID", "User_ID"]


def _text_columns(fields: list[str], skip: str) -> str:
    return ",\n".join(f"  {f.lower()} TEXT NOT NULL DEFAULT ''" for f in fields if f != skip)


SCHEMA = [
    f"""CREATE TABLE IF NOT EXISTS blood_requests (
  request_id TEXT PRIMARY KEY,
  num INTEGER NOT NULL UNIQUE,
  seq BIGINT NOT NULL,
{_text_columns(REQUEST_FIELDS, "Request_ID")}
)""",
    f"""CREATE TABLE IF NOT EXISTS request_responses (
  response_id TEXT PRIMARY KEY,
  seq BIGINT NOT NULL,
{_text_columns(RESPONSE_FIELDS, "Response_ID")}
)""",
    f"""CREATE TABLE IF NOT EXISTS donor_notifications (
  notification_id TEXT PRIMARY KEY,
  seq BIGINT NOT NULL,
{_text_columns(NOTIFICATION_FIELDS, "Notification_ID")},
  UNIQUE (request_id, donor_key)
)""",
    f"""CREATE TABLE IF NOT EXISTS request_status (
  status_id TEXT PRIMARY KEY,
  seq BIGINT NOT NULL,
{_text_columns(STATUS_FIELDS, "Status_ID")}
)""",
    """CREATE TABLE IF NOT EXISTS request_owners (
  request_id TEXT PRIMARY KEY,
  seq BIGINT NOT NULL,
  user_id TEXT NOT NULL DEFAULT ''
)""",
    "CREATE INDEX IF NOT EXISTS request_owners_user ON request_owners (user_id)",
    "CREATE INDEX IF NOT EXISTS request_responses_request ON request_responses (request_id)",
    "CREATE INDEX IF NOT EXISTS donor_notifications_request ON donor_notifications (request_id)",
    "CREATE INDEX IF NOT EXISTS request_status_request ON request_status (request_id)",
]

_schema_ready = False
_schema_lock = threading.Lock()
# Run once, right after the tables exist (main.py imports old CSV data here).
on_first_ready: list[Callable[[], None]] = []


def ensure_schema() -> None:
    global _schema_ready
    if _schema_ready:
        return
    with _schema_lock:
        if _schema_ready:
            return
        for statement in SCHEMA:
            executor(statement, [])
        _schema_ready = True
    for hook in on_first_ready:
        try:
            hook()
        except Exception:
            logger.exception("Database start-up step failed")


def reset_for_tests() -> None:
    global _schema_ready
    _schema_ready = False


# ---------------------------------------------------------------------------
# Row helpers
# ---------------------------------------------------------------------------

_seq_lock = threading.Lock()
_last_seq = 0


def next_seq() -> int:
    """Increasing number that keeps rows in the order they were written."""
    global _last_seq
    with _seq_lock:
        _last_seq = max(_last_seq + 1, time.time_ns() // 1000)
        return _last_seq


def clean(value) -> str:
    return re.sub(r"[\r\n]+", " ", "" if value is None else str(value)).strip()


def rows_as(fields: list[str], rows: list[dict]) -> list[dict]:
    """Database rows -> dicts keyed by the CSV field names, every value a string."""
    out = []
    for r in rows:
        out.append({f: "" if r.get(f.lower()) is None else str(r.get(f.lower())) for f in fields})
    return out


def select(table: str, fields: list[str], where: str = "", params: Optional[list] = None) -> list[dict]:
    cols = ", ".join(f.lower() for f in fields)
    sql = f"SELECT {cols} FROM {table}" + (f" WHERE {where}" if where else "") + " ORDER BY seq"
    return rows_as(fields, query(sql, params))


def insert(table: str, fields: list[str], rows: list[dict], extra: Optional[dict] = None) -> None:
    """Insert rows (dicts keyed by field names); rows whose key already exists are skipped."""
    cols = [f.lower() for f in fields] + ["seq"] + list((extra or {}).keys())
    # Parameters arrive as text; numeric columns get an explicit cast (Postgres needs it in
    # multi-row VALUES, SQLite accepts it too)
    numeric = {"seq", "num"}
    for start in range(0, len(rows), 40):
        chunk = rows[start:start + 40]
        params: list[Any] = []
        groups = []
        for row in chunk:
            values = [clean(row.get(f)) for f in fields] + [next_seq()]
            values += [fn(row) for fn in (extra or {}).values()]
            base = len(params)
            groups.append("(" + ", ".join(
                f"CAST(${base + k + 1} AS BIGINT)" if cols[k] in numeric else f"${base + k + 1}"
                for k in range(len(values))) + ")")
            params.extend(values)
        query(f"INSERT INTO {table} ({', '.join(cols)}) VALUES {', '.join(groups)} ON CONFLICT DO NOTHING",
              params)
