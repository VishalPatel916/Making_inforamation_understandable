"""
auth.py — Blood Warriors authentication module
===============================================
Owner : Shubhi (login portal + database)

Responsibilities
----------------
* PostgreSQL (Neon) via HTTP API — works even when port 5432 is blocked by
  college/office networks. Queries are sent over HTTPS (port 443).
* Password hashing       (PBKDF2-SHA256, 600 000 iterations — stdlib only)
* Sign-in tokens         (user_sessions table: SHA-256 of the token, expires after
                          SESSION_DAYS; shared by every server process)
* Pydantic request/response models
* Four FastAPI routes mounted on an APIRouter:
      POST  /api/auth/register   Create donor or patient account
      POST  /api/auth/login      Authenticate and receive a session token
      GET   /api/auth/me         Return the profile for the current token
      POST  /api/auth/logout     Invalidate the current token

How to wire into main.py (two lines only)
-----------------------------------------
    from auth import auth_router
    app.include_router(auth_router)

Database
--------
PostgreSQL on Neon (cloud). All queries go via Neon's HTTP SQL endpoint
(https://<host>/sql with Neon-Connection-String header) so port 5432 does
NOT need to be open — it works on any network with HTTPS access.

DATABASE_URL must be set in backend/.env.  Example:
    DATABASE_URL=postgresql://neondb_owner:pass@ep-xxx.neon.tech/neondb?sslmode=require
"""

import hashlib
import logging
import os
import re
import secrets
import urllib.parse
from pathlib import Path
from hashlib import pbkdf2_hmac
from typing import Any

import requests as http_requests
from dotenv import load_dotenv
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field, field_validator

# ---------------------------------------------------------------------------
# Load environment variables from backend/.env
# ---------------------------------------------------------------------------

# Next to this file, so it is found whichever folder the server is started from.
load_dotenv(Path(__file__).resolve().parent / ".env")

DATABASE_URL = os.getenv("DATABASE_URL")
if not DATABASE_URL:
    raise RuntimeError(
        "DATABASE_URL is not set. "
        "Add it to backend/.env — get the value from your Neon dashboard."
    )

# Derive the HTTPS SQL endpoint from the connection string
_parsed = urllib.parse.urlparse(DATABASE_URL)
_NEON_SQL_URL = f"https://{_parsed.hostname}/sql"
_NEON_HEADERS = {
    "Content-Type": "application/json",
    "Neon-Connection-String": DATABASE_URL,
}

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

# PBKDF2 iteration count — NIST SP 800-132 recommendation as of 2023.
_PBKDF2_ITERATIONS = 600_000

# Valid blood groups recognised by the system.
VALID_BLOOD_GROUPS = {"A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"}

# Sign-ins live in the user_sessions table (not in this process's memory), so they
# survive a restart and work when several server processes run. Only a SHA-256 hash
# of each token is stored: a leaked table cannot be used to sign in.
SESSION_DAYS = int(os.getenv("SESSION_DAYS", "7"))

logger = logging.getLogger("uvicorn.error")

# Checked against when the email is unknown, so a wrong email takes as long as a wrong
# password and the timing does not reveal which emails have accounts.
_DUMMY_SALT = secrets.token_bytes(16)

# ---------------------------------------------------------------------------
# APIRouter
# ---------------------------------------------------------------------------

auth_router = APIRouter(prefix="/api/auth", tags=["Authentication"])

# ---------------------------------------------------------------------------
# Neon HTTP query helper
# ---------------------------------------------------------------------------


def _query(sql: str, params: list[Any] | None = None) -> list[dict]:
    """
    Run a SQL statement on Neon via the HTTP SQL endpoint.
    Returns a list of row-dicts.  Raises HTTPException on DB errors.

    Parameters
    ----------
    sql    : SQL string with $1, $2, ... placeholders
    params : list of values matching the placeholders
    """
    body: dict[str, Any] = {"query": sql}
    if params:
        body["params"] = [str(p) if p is not None else None for p in params]

    # The real error goes to the server log only: database messages name tables,
    # columns and constraints, which users (and attackers) should not see.
    try:
        resp = http_requests.post(
            _NEON_SQL_URL,
            headers=_NEON_HEADERS,
            json=body,
            timeout=15,
        )
    except http_requests.RequestException as exc:
        logger.error("Database unreachable: %s", exc)
        raise HTTPException(
            status_code=503,
            detail="Sign-in is not available right now. Please try again in a few minutes.",
        ) from exc

    if resp.status_code != 200:
        logger.error("Database error %s: %s", resp.status_code, resp.text[:500])
        raise HTTPException(
            status_code=500,
            detail="Something went wrong on our side. Please try again.",
        )

    data = resp.json()
    return data.get("rows", [])


def _execute(sql: str, params: list[Any] | None = None) -> None:
    """Run a SQL statement that returns no rows (INSERT without RETURNING, etc.)."""
    _query(sql, params)


_table_ready = False


def _ensure_table() -> None:
    """Create the users table if it does not exist yet (once per server run)."""
    global _table_ready
    if _table_ready:
        return
    _query("""
        CREATE TABLE IF NOT EXISTS users (
            id            SERIAL PRIMARY KEY,
            role          TEXT        NOT NULL
                              CHECK (role IN ('donor', 'patient', 'volunteer')),
            name          TEXT        NOT NULL,
            email         TEXT        NOT NULL UNIQUE,
            phone         TEXT        NOT NULL,
            blood_group   TEXT        NOT NULL,
            address       TEXT        NOT NULL,
            password_hash TEXT        NOT NULL,
            password_salt TEXT        NOT NULL,
            created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)
    # City lets blood requests reach donors in the same city (added after launch).
    _query("ALTER TABLE users ADD COLUMN IF NOT EXISTS city TEXT NOT NULL DEFAULT ''")
    # Volunteer accounts are added by Blood Warriors (scripts/seed_volunteer.py), never
    # through /register. Older tables only allowed donor and patient.
    _query("ALTER TABLE users DROP CONSTRAINT IF EXISTS users_role_check")
    _query("ALTER TABLE users ADD CONSTRAINT users_role_check "
           "CHECK (role IN ('donor', 'patient', 'volunteer'))")
    _query("""
        CREATE TABLE IF NOT EXISTS user_sessions (
            token_hash TEXT        PRIMARY KEY,
            user_id    INTEGER     NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            expires_at TIMESTAMPTZ NOT NULL
        )
    """)
    _query("CREATE INDEX IF NOT EXISTS user_sessions_user ON user_sessions (user_id)")
    _table_ready = True

# ---------------------------------------------------------------------------
# Password helpers (stdlib only — no bcrypt needed)
# ---------------------------------------------------------------------------


def _hash_password(password: str, salt: bytes | None = None) -> tuple[str, str]:
    """
    Hash *password* with PBKDF2-SHA256.

    Returns
    -------
    (hex_hash, hex_salt)  — both strings, safe to store in the DB.
    """
    if salt is None:
        salt = secrets.token_bytes(16)
    digest = pbkdf2_hmac("sha256", password.encode(), salt, _PBKDF2_ITERATIONS)
    return digest.hex(), salt.hex()


def _verify_password(password: str, stored_hash: str, stored_salt: str) -> bool:
    """Constant-time comparison to prevent timing attacks."""
    candidate_hash, _ = _hash_password(password, bytes.fromhex(stored_salt))
    return secrets.compare_digest(candidate_hash, stored_hash)

# ---------------------------------------------------------------------------
# Token helpers
# ---------------------------------------------------------------------------


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _bearer(authorization: str) -> str:
    return authorization[len("Bearer "):].strip() if authorization.startswith("Bearer ") else ""


def _issue_token(user_id: int) -> str:
    """Create a sign-in that lasts SESSION_DAYS. Expired sign-ins of this user are
    cleared at the same time, so the table does not grow forever."""
    _ensure_table()
    token = secrets.token_urlsafe(32)
    _query("DELETE FROM user_sessions WHERE user_id = $1 AND expires_at < NOW()", [user_id])
    _query(
        "INSERT INTO user_sessions (token_hash, user_id, expires_at) "
        "VALUES ($1, $2, NOW() + make_interval(days => $3::int))",
        [_token_hash(token), user_id, SESSION_DAYS],
    )
    return token


def _user_from_token(authorization: str) -> dict:
    """
    Resolve a Bearer token from the Authorization header to a user-dict.
    Raises HTTP 401 if the token is missing, unknown, expired, or the account is gone.
    """
    token = _bearer(authorization)
    if not token:
        raise HTTPException(
            status_code=401,
            detail="A valid Bearer token is required.",
        )

    _ensure_table()
    rows = _query(
        "SELECT u.id, u.role, u.name, u.email, u.phone, u.blood_group, u.address, u.city "
        "FROM user_sessions s JOIN users u ON u.id = s.user_id "
        "WHERE s.token_hash = $1 AND s.expires_at > NOW()",
        [_token_hash(token)],
    )
    if not rows:
        raise HTTPException(
            status_code=401,
            detail="Session expired or invalid. Please log in again.",
        )

    return rows[0]

# ---------------------------------------------------------------------------
# Helper: strip private fields before sending to client
# ---------------------------------------------------------------------------


def find_user_by_phone(phone: str, role: str = "") -> dict | None:
    """
    The newest account whose phone number ends in the same 10 digits, preferring
    accounts with `role`. The WhatsApp bot uses this to offer a user's saved details.
    """
    digits = re.sub(r"\D", "", phone)[-10:]
    if len(digits) < 10:
        return None
    rows = _query(
        "SELECT id, role, name, email, phone, blood_group, address FROM users "
        "WHERE RIGHT(REGEXP_REPLACE(phone, '\\D', '', 'g'), 10) = $1 "
        "ORDER BY (role = $2) DESC, id DESC LIMIT 1",
        [digits, role],
    )
    return _public_user(rows[0]) if rows else None


def _public_user(row: dict) -> dict:
    """Return only fields that are safe to expose to the frontend."""
    return {
        "id":          row["id"],
        "role":        row["role"],
        "name":        row["name"],
        "email":       row["email"],
        "phone":       row["phone"],
        "blood_group": row["blood_group"],
        "address":     row["address"],
        "city":        row.get("city") or "",
    }

# ---------------------------------------------------------------------------
# Pydantic models
# ---------------------------------------------------------------------------


class RegisterRequest(BaseModel):
    """Fields collected during sign-up."""

    role: str = Field(..., description="'donor' or 'patient'")
    name: str = Field(..., min_length=2, max_length=100)
    email: str = Field(..., min_length=5, max_length=254)
    phone: str = Field(..., min_length=7, max_length=20)
    blood_group: str = Field(..., description="One of: A+, A-, B+, B-, AB+, AB-, O+, O-")
    address: str = Field(..., min_length=5, max_length=300)
    city: str = Field(..., min_length=2, max_length=80, description="City or district, used to match blood requests")
    password: str = Field(..., min_length=8, max_length=128)

    @field_validator("role", "name", "email", "phone", "blood_group", "address", "city",
                     mode="before")
    @classmethod
    def strip_whitespace(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("This field cannot be empty.")
        return v

    @field_validator("role")
    @classmethod
    def validate_role(cls, v: str) -> str:
        v = v.lower()
        if v not in {"donor", "patient"}:
            raise ValueError("Role must be 'donor' or 'patient'.")
        return v

    @field_validator("blood_group")
    @classmethod
    def validate_blood_group(cls, v: str) -> str:
        v = v.upper()
        if v not in VALID_BLOOD_GROUPS:
            raise ValueError(
                f"Blood group must be one of: {', '.join(sorted(VALID_BLOOD_GROUPS))}."
            )
        return v

    @field_validator("email")
    @classmethod
    def validate_email(cls, v: str) -> str:
        v = v.lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", v):
            raise ValueError("Please enter a valid email address.")
        return v

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, v: str) -> str:
        if not re.fullmatch(r"[0-9+\-\s()]{7,20}", v):
            raise ValueError("Please enter a valid phone number.")
        return v


class LoginRequest(BaseModel):
    """Credentials for signing in."""

    email: str = Field(..., min_length=5, max_length=254)
    password: str = Field(..., min_length=1, max_length=128)

    @field_validator("email", mode="before")
    @classmethod
    def normalise_email(cls, v: str) -> str:
        return v.strip().lower()

# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@auth_router.post("/register", status_code=201, summary="Create a donor or patient account")
def register(payload: RegisterRequest):
    """
    Register a new user (donor or patient).
    Returns a session token and the user's public profile.
    Password is hashed with PBKDF2-SHA256; plaintext is never stored.
    """
    _ensure_table()
    password_hash, password_salt = _hash_password(payload.password)

    duplicate = HTTPException(
        status_code=409,
        detail="An account with this email address already exists.",
    )
    # Check duplicate email first (gives a cleaner error than parsing DB message)
    existing = _query("SELECT id FROM users WHERE email = $1", [payload.email])
    if existing:
        raise duplicate

    # ON CONFLICT: two sign-ups with the same email at the same moment get a clear
    # 409 instead of a database error.
    rows = _query(
        """
        INSERT INTO users
            (role, name, email, phone, blood_group, address,
             password_hash, password_salt, city)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
        ON CONFLICT (email) DO NOTHING
        RETURNING id, role, name, email, phone, blood_group, address, city
        """,
        [
            payload.role,
            payload.name,
            payload.email,
            payload.phone,
            payload.blood_group,
            payload.address,
            password_hash,
            password_salt,
            payload.city,
        ],
    )
    if not rows:
        raise duplicate

    user = rows[0]
    token = _issue_token(int(user["id"]))
    return {"token": token, "user": _public_user(user)}


@auth_router.post("/login", summary="Sign in with email and password")
def login(payload: LoginRequest):
    """
    Authenticate with email and password.
    Returns a session token and the user's public profile.
    """
    _ensure_table()
    rows = _query(
        "SELECT id, role, name, email, phone, blood_group, address, city, "
        "password_hash, password_salt "
        "FROM users WHERE email = $1",
        [payload.email],
    )

    # Deliberately vague error: don't reveal whether the email exists. An unknown email
    # still runs one full password hash, so it is not answered faster either.
    if not rows:
        _hash_password(payload.password, _DUMMY_SALT)
        raise HTTPException(status_code=401, detail="Incorrect email or password.")
    if not _verify_password(payload.password, rows[0]["password_hash"], rows[0]["password_salt"]):
        raise HTTPException(status_code=401, detail="Incorrect email or password.")

    row = rows[0]
    token = _issue_token(int(row["id"]))
    return {"token": token, "user": _public_user(row)}


@auth_router.get("/me", summary="Get the signed-in user's profile")
def current_user(authorization: str = Header(default="")):
    """
    Return the public profile for the currently authenticated user.
    Requires `Authorization: Bearer <token>` in the request header.
    """
    return {"user": _public_user(_user_from_token(authorization))}


class ProfileUpdate(BaseModel):
    """Fields a signed-in user may change. Email and role stay fixed: the email is the
    sign-in name and the role decides what the person may see."""

    name: str = Field(..., min_length=2, max_length=100)
    phone: str = Field(..., min_length=7, max_length=20)
    blood_group: str = Field(default="", max_length=3)
    city: str = Field(..., min_length=2, max_length=80)
    address: str = Field(..., min_length=2, max_length=300)
    current_password: str = Field(default="", max_length=128)
    new_password: str = Field(default="", max_length=128)

    @field_validator("name", "phone", "blood_group", "city", "address", mode="before")
    @classmethod
    def strip_whitespace(cls, v: str) -> str:
        return str(v or "").strip()

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, v: str) -> str:
        if not re.fullmatch(r"[0-9+\-\s()]{7,20}", v):
            raise ValueError("Please enter a valid phone number.")
        return v


@auth_router.put("/me", summary="Update the signed-in user's profile")
def update_profile(payload: ProfileUpdate, authorization: str = Header(default="")):
    """Change name, phone, blood group, city and address; optionally the password
    (the current password is required for that)."""
    user = _user_from_token(authorization)
    group = payload.blood_group.upper()
    if user["role"] == "volunteer":
        group = group or user["blood_group"]   # volunteers need not give one
    if group != "-" and group not in VALID_BLOOD_GROUPS:
        raise HTTPException(status_code=422, detail="Please choose your blood group.")

    rows = _query("SELECT password_hash, password_salt FROM users WHERE id = $1", [user["id"]])
    password_hash, password_salt = rows[0]["password_hash"], rows[0]["password_salt"]
    if payload.new_password:
        if len(payload.new_password) < 8:
            raise HTTPException(status_code=422, detail="The new password must be at least 8 characters.")
        if not _verify_password(payload.current_password, password_hash, password_salt):
            raise HTTPException(status_code=403, detail="Your current password is not correct.")
        password_hash, password_salt = _hash_password(payload.new_password)

    rows = _query(
        """
        UPDATE users SET name = $2, phone = $3, blood_group = $4, city = $5, address = $6,
                         password_hash = $7, password_salt = $8
        WHERE id = $1
        RETURNING id, role, name, email, phone, blood_group, address, city
        """,
        [user["id"], payload.name, payload.phone, group, payload.city, payload.address,
         password_hash, password_salt],
    )
    if payload.new_password:
        # A new password signs out every other device (e.g. a phone that was lost)
        _query("DELETE FROM user_sessions WHERE user_id = $1 AND token_hash <> $2",
               [user["id"], _token_hash(_bearer(authorization))])
    return {"user": _public_user(rows[0])}


@auth_router.post("/logout", summary="Invalidate the current session token")
def logout(authorization: str = Header(default="")):
    """
    Remove the session token from the active-token store.
    Silently succeeds even if the token was already invalid.
    """
    token = _bearer(authorization)
    if token:
        try:
            _ensure_table()
            _query("DELETE FROM user_sessions WHERE token_hash = $1", [_token_hash(token)])
        except HTTPException:
            pass  # the page signs out locally anyway
    return {"status": "logged_out"}


# ---------------------------------------------------------------------------
# Helpers for other modules (blood request notifications)
# ---------------------------------------------------------------------------


def require_user(authorization: str = Header(default="")) -> dict:
    """FastAPI dependency: the signed-in user's public profile, or HTTP 401."""
    return _public_user(_user_from_token(authorization))


def find_donor_accounts(blood_group: str) -> list[dict]:
    """Donor accounts with this exact blood group (the caller filters by city)."""
    _ensure_table()
    rows = _query(
        "SELECT id, name, email, phone, blood_group, city FROM users "
        "WHERE role = 'donor' AND blood_group = $1",
        [blood_group],
    )
    return [dict(r) for r in rows]


def optional_user(authorization: str) -> dict | None:
    """The signed-in user's public profile, or None (no token, expired, or DB down)."""
    if not authorization.startswith("Bearer "):
        return None
    try:
        return _public_user(_user_from_token(authorization))
    except HTTPException:
        return None


def upsert_volunteer(name: str, email: str, phone: str, password: str, city: str = "") -> dict:
    """Create a verified volunteer account, or reset an existing account to volunteer with
    this password. Only for Blood Warriors staff (scripts/seed_volunteer.py)."""
    _ensure_table()
    email = email.strip().lower()
    password_hash, password_salt = _hash_password(password)
    rows = _query(
        """
        INSERT INTO users (role, name, email, phone, blood_group, address,
                           password_hash, password_salt, city)
        VALUES ('volunteer', $1, $2, $3, '-', '-', $4, $5, $6)
        ON CONFLICT (email) DO UPDATE SET
            role = 'volunteer', name = EXCLUDED.name, phone = EXCLUDED.phone,
            password_hash = EXCLUDED.password_hash, password_salt = EXCLUDED.password_salt,
            city = EXCLUDED.city
        RETURNING id, role, name, email, phone, blood_group, address, city
        """,
        [name.strip(), email, phone.strip(), password_hash, password_salt, city.strip()],
    )
    # A reset password signs the account out everywhere
    _query("DELETE FROM user_sessions WHERE user_id = $1", [rows[0]["id"]])
    return _public_user(rows[0])
