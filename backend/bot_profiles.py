"""Basic details people give the WhatsApp/Telegram bot, kept in Neon (table bot_profiles).

One row per phone number and role (patient or donor). The website's `users` table is left
alone: it needs an email and password, which a chat cannot collect. The bot reads website
accounts separately (auth.find_user_by_phone) so registered people are still recognised.

Queries go over Neon's HTTPS SQL endpoint, like auth.py, so port 5432 need not be open.
Without DATABASE_URL every function does nothing and the bot keeps details in its own file.
"""

import logging
import os
import re
import threading
import urllib.parse
from typing import Any, Optional

import requests

logger = logging.getLogger("uvicorn.error")

FIELDS = ("name", "age", "gender", "blood_group", "city", "pincode", "diagnosis", "other_conditions",
          "conditions", "infections", "recent_events", "medications", "lang")

_table_ready = False
_table_lock = threading.Lock()


def enabled() -> bool:
    return bool(os.getenv("DATABASE_URL"))


def _query(sql: str, params: Optional[list[Any]] = None) -> list[dict]:
    url = os.environ["DATABASE_URL"]
    body: dict[str, Any] = {"query": sql}
    if params:
        body["params"] = [None if p is None else str(p) for p in params]
    response = requests.post(
        f"https://{urllib.parse.urlparse(url).hostname}/sql",
        headers={"Content-Type": "application/json", "Neon-Connection-String": url},
        json=body, timeout=15,
    )
    if response.status_code != 200:
        raise RuntimeError(f"Neon returned {response.status_code}")  # the body may echo patient data
    return response.json().get("rows", [])


def _ensure_table() -> None:
    global _table_ready
    with _table_lock:
        if _table_ready:
            return
        _query("""
            CREATE TABLE IF NOT EXISTS bot_profiles (
                phone            TEXT        NOT NULL,
                role             TEXT        NOT NULL CHECK (role IN ('patient', 'donor')),
                name             TEXT        NOT NULL,
                age              INTEGER,
                gender           TEXT,
                blood_group      TEXT,
                city             TEXT,
                pincode          TEXT,
                diagnosis        TEXT,
                other_conditions TEXT,
                conditions       TEXT,
                infections       TEXT,
                recent_events    TEXT,
                medications      TEXT,
                lang             TEXT,
                created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY (phone, role)
            )
        """)
        _table_ready = True


def _digits(phone: str) -> str:
    return re.sub(r"\D", "", phone or "")


def find(phone: str, role: str) -> Optional[dict]:
    """The saved details for this number (matched on its last 10 digits) and role."""
    digits = _digits(phone)
    if not enabled() or len(digits) < 10:
        return None
    _ensure_table()
    rows = _query(f"SELECT phone, role, {', '.join(FIELDS)} FROM bot_profiles "
                  "WHERE RIGHT(phone, 10) = $1 AND role = $2 ORDER BY updated_at DESC LIMIT 1",
                  [digits[-10:], role])
    if not rows:
        return None
    row = rows[0]
    if row.get("age") is not None:
        row["age"] = int(row["age"])
    return {key: value for key, value in row.items() if value is not None}


def save(profile: dict) -> None:
    """Insert or update the row for this number and role."""
    if not enabled():
        return
    _ensure_table()
    values = [profile.get(name) for name in FIELDS]
    columns = ", ".join(FIELDS)
    placeholders = ", ".join(f"${i}::int" if name == "age" else f"${i}"
                             for i, name in enumerate(FIELDS, start=3))
    updates = ", ".join(f"{name} = EXCLUDED.{name}" for name in FIELDS)
    _query(f"INSERT INTO bot_profiles (phone, role, {columns}) VALUES ($1, $2, {placeholders}) "
           f"ON CONFLICT (phone, role) DO UPDATE SET {updates}, updated_at = NOW()",
           [_digits(profile["phone"]), profile["role"], *values])


def delete(phone: str) -> None:
    """Remove both roles' details for this number (the bot's "delete" command)."""
    digits = _digits(phone)
    if not enabled() or len(digits) < 10:
        return
    _ensure_table()
    _query("DELETE FROM bot_profiles WHERE RIGHT(phone, 10) = $1", [digits[-10:]])
