"""
auth.py — Blood Warriors authentication module
===============================================
Owner : Shubhi (login portal + database)

Responsibilities
----------------
* PostgreSQL (Neon) via HTTP API — works even when port 5432 is blocked by
  college/office networks. Queries are sent over HTTPS (port 443).
* Password hashing       (PBKDF2-SHA256, 600 000 iterations — stdlib only)
* In-memory token store  (token → user_id; lives for the process lifetime)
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

import os
import re
import secrets
import urllib.parse
from hashlib import pbkdf2_hmac
from typing import Any

import requests as http_requests
from dotenv import load_dotenv
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field, field_validator

# ---------------------------------------------------------------------------
# Load environment variables from backend/.env
# ---------------------------------------------------------------------------

load_dotenv()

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

# In-memory map of  session_token → user_id.
# Tokens are invalidated on logout or when the server restarts.
_active_tokens: dict[str, int] = {}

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

    try:
        resp = http_requests.post(
            _NEON_SQL_URL,
            headers=_NEON_HEADERS,
            json=body,
            timeout=15,
        )
    except http_requests.RequestException as exc:
        raise HTTPException(status_code=503, detail=f"Database unreachable: {exc}") from exc

    if resp.status_code != 200:
        raise HTTPException(
            status_code=500,
            detail=f"Database error: {resp.text[:200]}",
        )

    data = resp.json()
    return data.get("rows", [])


def _execute(sql: str, params: list[Any] | None = None) -> None:
    """Run a SQL statement that returns no rows (INSERT without RETURNING, etc.)."""
    _query(sql, params)


def _ensure_table() -> None:
    """Create the users table if it does not exist yet."""
    _query("""
        CREATE TABLE IF NOT EXISTS users (
            id            SERIAL PRIMARY KEY,
            role          TEXT        NOT NULL
                              CHECK (role IN ('donor', 'patient')),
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


def _issue_token(user_id: int) -> str:
    """Generate a URL-safe token and record it in the in-memory store."""
    token = secrets.token_urlsafe(32)
    _active_tokens[token] = user_id
    return token


def _user_from_token(authorization: str) -> dict:
    """
    Resolve a Bearer token from the Authorization header to a user-dict.
    Raises HTTP 401 if the token is missing, unknown, or the account is gone.
    """
    if not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=401,
            detail="A valid Bearer token is required.",
        )

    token = authorization[len("Bearer "):].strip()
    user_id = _active_tokens.get(token)
    if user_id is None:
        raise HTTPException(
            status_code=401,
            detail="Session expired or invalid. Please log in again.",
        )

    rows = _query(
        "SELECT id, role, name, email, phone, blood_group, address, city "
        "FROM users WHERE id = $1",
        [user_id],
    )
    if not rows:
        _active_tokens.pop(token, None)
        raise HTTPException(status_code=401, detail="Account not found.")

    return rows[0]

# ---------------------------------------------------------------------------
# Helper: strip private fields before sending to client
# ---------------------------------------------------------------------------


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

    # Check duplicate email first (gives a cleaner error than parsing DB message)
    existing = _query("SELECT id FROM users WHERE email = $1", [payload.email])
    if existing:
        raise HTTPException(
            status_code=409,
            detail="An account with this email address already exists.",
        )

    rows = _query(
        """
        INSERT INTO users
            (role, name, email, phone, blood_group, address,
             password_hash, password_salt, city)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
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

    # Deliberately vague error: don't reveal whether the email exists.
    if not rows or not _verify_password(
        payload.password, rows[0]["password_hash"], rows[0]["password_salt"]
    ):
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


@auth_router.post("/logout", summary="Invalidate the current session token")
def logout(authorization: str = Header(default="")):
    """
    Remove the session token from the active-token store.
    Silently succeeds even if the token was already invalid.
    """
    if authorization.startswith("Bearer "):
        token = authorization[len("Bearer "):].strip()
        _active_tokens.pop(token, None)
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
