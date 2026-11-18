import csv
import hashlib
import json
import logging
import os
import sys
import threading
import time
import uuid
from collections import OrderedDict
from datetime import date
from dotenv import load_dotenv
from google import genai
from google.genai import errors as genai_errors
from google.genai import types as genai_types

from typing import Literal, Optional
from pydantic import BaseModel, Field
from io import BytesIO
from pathlib import Path

import re
import secrets

import pytesseract

from docx import Document
from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, Response, UploadFile
from fastapi.exception_handlers import http_exception_handler
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, StreamingResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.concurrency import run_in_threadpool
from pdf2image import convert_from_bytes
from PIL import Image, UnidentifiedImageError
from pypdf import PdfReader

try:
    from backend.blood_service import (
        BloodRequestFields,
        ValidationReport,
        ActionCard,
        ProcessBloodRequestResponse,
        extract_blood_request_from_text,
        extract_blood_request_from_document,
        validate_blood_request,
        generate_action_card,
        read_all_patient_requests,
        read_request_rows,
        find_patient_request,
        save_new_request,
        finalize_fields,
        csv_safe,
        user_block,
        USER_TEXT_RULE,
        DATA_DIR,
    )
except ImportError:
    from blood_service import (
        BloodRequestFields,
        ValidationReport,
        ActionCard,
        ProcessBloodRequestResponse,
        extract_blood_request_from_text,
        extract_blood_request_from_document,
        validate_blood_request,
        generate_action_card,
        read_all_patient_requests,
        read_request_rows,
        find_patient_request,
        save_new_request,
        finalize_fields,
        csv_safe,
        user_block,
        USER_TEXT_RULE,
        DATA_DIR,
    )

# auth.py — Shubhi's module (login portal + database)
# Same try/except so the server works from backend/ or the repo root.
try:
    try:
        from backend.auth import auth_router, find_donor_accounts, find_user_by_phone, optional_user, require_user
    except ImportError:
        from auth import auth_router, find_donor_accounts, find_user_by_phone, optional_user, require_user
except RuntimeError as exc:  # no DATABASE_URL: run everything else without accounts
    auth_router = None
    find_donor_accounts = None
    find_user_by_phone = None
    logging.getLogger("uvicorn.error").warning("Login is switched off: %s", exc)

    def require_user() -> dict:
        raise HTTPException(status_code=503, detail="Donor sign-in is not set up on this server.")

    def optional_user(authorization: str) -> None:
        return None

try:
    from backend import bot_profiles, db, migrate, notifications, whatsapp_bot
except ImportError:
    import db
    import migrate
    import notifications
    import whatsapp_bot
    import bot_profiles

# The first time the server reaches an empty database, copy in the requests already kept
# in data/*.csv (or the sample patient_side.csv), so nothing is lost by switching.
db.on_first_ready.append(migrate.import_csv_if_empty)

# Blood request alerts also reach donors who signed up through /api/auth (when login is on).
notifications.account_lookup = find_donor_accounts

# Resolve relative to this file so the server works from any working directory.
load_dotenv(Path(__file__).resolve().parent / ".env")

logger = logging.getLogger("uvicorn.error")

# rag/ sits next to this file; make it importable whether the server is
# started as `uvicorn main:app` (in backend/) or `uvicorn backend.main:app`.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from rag.embeddings import embed_query  # noqa: E402
from rag.retriever import KnowledgeIndex, Passage  # noqa: E402

# ---------------------------------------------------------------------------
# Configurable contact information (FR-27m, FR-27q)
# ---------------------------------------------------------------------------
# No made-up defaults: a fake helpline number in an emergency is worse than none.
# Set CONTACT_PHONE (and optionally CONTACT_EMAIL / CONTACT_WEBSITE) in backend/.env.
BLOOD_WARRIORS_CONTACT = {
    "name": "Blood Warriors",
    "email": os.getenv("CONTACT_EMAIL", "").strip(),
    "phone": os.getenv("CONTACT_PHONE", "").strip(),
    "website": os.getenv("CONTACT_WEBSITE", "").strip(),
    "description": (
        "Blood Warriors is an NGO working to coordinate blood donation "
        "and support patients in need."
    ),
}
BLOOD_WARRIORS_CONTACT["configured"] = bool(BLOOD_WARRIORS_CONTACT["phone"])
if not BLOOD_WARRIORS_CONTACT["configured"]:
    logger.warning("CONTACT_PHONE is not set in backend/.env: the app will not show a helpline number.")


def contact_details() -> str:
    """'Phone: … | Email: …' from the configured contact, or '' when none is set."""
    c = BLOOD_WARRIORS_CONTACT
    parts = [f"Phone: {c['phone']}" if c["phone"] else "", f"Email: {c['email']}" if c["email"] else ""]
    return " | ".join(p for p in parts if p)


def contact_line() -> str:
    details = contact_details()
    return (f"Contact Blood Warriors: {details}" if details
            else "Contact Blood Warriors through their official helpline")


CONTACT_RULE = (
    "Only give Blood Warriors' contact details exactly as written in these instructions. "
    "Never invent a phone number, and never present a number from the user's text as a "
    "Blood Warriors number."
)

# ---------------------------------------------------------------------------
# Who may see volunteer data, and how often anyone may write
# ---------------------------------------------------------------------------
# Volunteer screens show patient names and phone numbers: only verified volunteer
# accounts (added with scripts/seed_volunteer.py) may open them. VOLUNTEER_TOKEN in
# backend/.env is an extra access code for tools (sent as X-Volunteer-Token).
# The blood request system (requesting, seeing and accepting requests) needs any
# signed-in account; guests only get information (explain, ask, eligibility, guides).
# When login is switched off (no DATABASE_URL) nobody could sign in, so for local
# development these checks then fall back to the access code alone.
VOLUNTEER_TOKEN = os.getenv("VOLUNTEER_TOKEN", "").strip()


def current_user_or_none(request: Request) -> Optional[dict]:
    return optional_user(request.headers.get("authorization", ""))


def login_enabled() -> bool:
    return auth_router is not None


def require_volunteer(request: Request) -> None:
    user = current_user_or_none(request)
    if user and user["role"] == "volunteer":
        return
    given = request.headers.get("x-volunteer-token", "")
    if VOLUNTEER_TOKEN and secrets.compare_digest(given.encode(), VOLUNTEER_TOKEN.encode()):
        return
    if not VOLUNTEER_TOKEN and not login_enabled():
        return
    raise HTTPException(status_code=401, detail="Please sign in with a Blood Warriors volunteer account.")


def require_member(request: Request) -> Optional[dict]:
    """Any signed-in account (patient, donor or volunteer)."""
    user = current_user_or_none(request)
    if user or not login_enabled():
        return user
    raise HTTPException(status_code=401, detail="Please sign in or create an account to use blood requests.")


_rate_hits: dict[str, list[float]] = {}
_rate_lock = threading.Lock()
SAVE_LIMIT_PER_HOUR = int(os.getenv("SAVE_LIMIT_PER_HOUR", "10"))
ACCEPT_LIMIT_PER_HOUR = int(os.getenv("ACCEPT_LIMIT_PER_HOUR", "20"))


def rate_limit(request: Request, bucket: str, limit: int, window: int = 3600) -> None:
    """Simple per-device limit so one person cannot flood the request list."""
    key = f"{bucket}:{request.client.host if request.client else '?'}"
    now = time.time()
    with _rate_lock:
        hits = [t for t in _rate_hits.get(key, []) if now - t < window]
        if len(hits) >= limit:
            raise HTTPException(status_code=429, detail="Too many requests from this device. Please try again later.")
        hits.append(now)
        _rate_hits[key] = hits

app = FastAPI(
    title="Making Information Understandable API",
    description="Backend for simplifying complex information.",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    # The UI is served from /app on the same origin; this only matters when the
    # page is opened from another local server.
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:[0-9]+)?$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Register authentication routes (POST /api/auth/register, /login, /logout; GET /api/auth/me)
if auth_router is not None:
    app.include_router(auth_router)
else:
    # Say why, instead of a bare "Not Found", when the page tries to sign in
    @app.api_route("/api/auth/{rest:path}", methods=["GET", "POST"], include_in_schema=False)
    def auth_switched_off(rest: str):
        raise HTTPException(status_code=503, detail=(
            "Donor accounts are switched off on this server: DATABASE_URL is missing "
            "from backend/.env. Ask the team for it, then restart the server."))

MAX_FILE_SIZE = 10 * 1024 * 1024

SUPPORTED_EXTENSIONS = {
    ".pdf",
    ".docx",
    ".txt",
    ".jpg",
    ".jpeg",
    ".png",
}

MAX_PDF_PAGES = 20

# ---------------------------------------------------------------------------
# In-memory session store for chat history (FR-18)
# ---------------------------------------------------------------------------
chat_sessions: dict[str, list[dict[str, str]]] = {}
session_last_active: dict[str, float] = {}
# Platform sessions remember the role so follow-up questions search again.
session_roles: dict[str, str] = {}

# Sessions (and the document text inside them) are dropped after this much
# inactivity, even if the browser never sent a delete request (FR-27i, FR-27l).
SESSION_TTL_SECONDS = int(os.getenv("SESSION_TTL_SECONDS", "1800"))


# Requests run on several threads at once, so every change to the store takes the lock.
_sessions_lock = threading.RLock()
MAX_SESSIONS = int(os.getenv("MAX_SESSIONS", "500"))
# A session keeps its opening context (document / first answer) plus the latest turns.
SESSION_KEEP_FIRST = 2
SESSION_KEEP_LAST = 12


def _drop_session(session_id: str) -> None:
    chat_sessions.pop(session_id, None)
    session_last_active.pop(session_id, None)
    session_roles.pop(session_id, None)


def purge_expired_sessions() -> None:
    cutoff = time.time() - SESSION_TTL_SECONDS
    with _sessions_lock:
        for session_id in [sid for sid, last in session_last_active.items() if last < cutoff]:
            _drop_session(session_id)
        # Too many open sessions: drop the least recently used ones
        extra = len(session_last_active) - MAX_SESSIONS
        if extra > 0:
            for session_id in sorted(session_last_active, key=session_last_active.get)[:extra]:
                _drop_session(session_id)


def create_session(history: list[dict[str, str]]) -> str:
    session_id = str(uuid.uuid4())
    with _sessions_lock:
        chat_sessions[session_id] = history
        session_last_active[session_id] = time.time()
    purge_expired_sessions()
    return session_id


def trimmed_history(history: list[dict[str, str]]) -> list[dict[str, str]]:
    if len(history) <= SESSION_KEEP_FIRST + SESSION_KEEP_LAST:
        return list(history)
    return history[:SESSION_KEEP_FIRST] + history[-SESSION_KEEP_LAST:]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

# One client for the whole server: it keeps its connection to Google open, so each
# call skips the connection setup (TLS handshake) instead of paying it every time.
_gemini_clients: dict[str, genai.Client] = {}
_gemini_clients_lock = threading.Lock()


def get_gemini_client():
    api_key = os.getenv("GEMINI_API_KEY") or os.getenv("AI_API_KEY")
    if not api_key:
        raise HTTPException(
            status_code=503,
            detail="Gemini is not configured. Add GEMINI_API_KEY to backend/.env.",
        )
    with _gemini_clients_lock:
        client = _gemini_clients.get(api_key)
        if client is None:
            client = genai.Client(api_key=api_key, http_options=genai_types.HttpOptions(timeout=GEMINI_TIMEOUT_MS))
            _gemini_clients[api_key] = client
    return client


# A stuck Gemini call must not hold a worker thread for minutes.
GEMINI_TIMEOUT_MS = int(os.getenv("GEMINI_TIMEOUT_MS", "90000"))
GEMINI_BUDGET_SECONDS = float(os.getenv("GEMINI_BUDGET_SECONDS", "150"))


def get_model_names(fast: bool = False) -> list[str]:
    """The configured model first, then fallbacks used when it is overloaded.
    fast=True puts the quick model (GEMINI_FAST_MODEL) first, for small jobs such as
    understanding a voice command, translating search words or reading request fields."""
    primary = os.getenv("GEMINI_MODEL", "gemini-flash-latest")
    fallbacks = os.getenv(
        "GEMINI_FALLBACK_MODELS",
        "gemini-3-flash-preview,gemini-3.5-flash,gemini-flash-lite-latest,gemini-3.1-flash-lite",
    )
    quick = os.getenv("GEMINI_FAST_MODEL", "gemini-flash-lite-latest").strip() if fast else ""
    names = ([quick] if quick else []) + [primary] + [m.strip() for m in fallbacks.split(",") if m.strip()]
    return list(dict.fromkeys(names))


# Small jobs don't need the model to "think" before answering: that only adds seconds.
# Gemini 2.x turns thinking off with thinking_budget=0, Gemini 3 with a thinking level,
# and some models accept neither; remember per model which setting it took.
_thinking_style: dict[str, str] = {}


def _thinking_styles(model: str) -> list[str]:
    known = _thinking_style.get(model)
    if known:
        return [known]
    return ["level", "budget", "none"] if "gemini-3" in model else ["budget", "level", "none"]


def _less_thinking(config, style: str):
    if style == "none":
        return config
    config = config.model_copy() if config is not None else genai_types.GenerateContentConfig()
    config.thinking_config = (
        genai_types.ThinkingConfig(thinking_budget=0) if style == "budget"
        else genai_types.ThinkingConfig(thinking_level=genai_types.ThinkingLevel.MINIMAL)
    )
    return config


def _chain(first, rest):
    if first is not None:
        yield first
    yield from rest


def _call_model(client, model: str, contents, config, fast: bool, stream: bool):
    """One model, one request. For a stream, the first chunk is read here so that a
    busy model fails now (and the next one is tried) rather than halfway through."""
    def request(cfg):
        if not stream:
            return client.models.generate_content(model=model, contents=contents, config=cfg)
        chunks = iter(client.models.generate_content_stream(model=model, contents=contents, config=cfg))
        return _chain(next(chunks, None), chunks)

    if not fast:
        return request(config)
    styles = _thinking_styles(model)
    for i, style in enumerate(styles):
        try:
            result = request(_less_thinking(config, style))
            _thinking_style[model] = style
            return result
        except genai_errors.APIError as exc:
            # This model does not take that thinking setting: try the next form, and in
            # the end no setting at all. Google often says only "Request contains an
            # invalid argument", so any 400 counts; a 400 with no setting is a real error.
            if exc.code == 400 and i < len(styles) - 1:
                logger.info("Gemini model %s refused thinking setting '%s'; trying the next", model, style)
                continue
            raise


def _with_fallback(client, contents, config, fast: bool, stream: bool):
    last_error: Exception | None = None
    started = time.time()

    for model in get_model_names(fast):
        if last_error is not None and time.time() - started > GEMINI_BUDGET_SECONDS:
            break  # out of time: don't start another model
        try:
            return _call_model(client, model, contents, config, fast, stream), model
        except genai_errors.APIError as exc:
            if exc.code not in (404, 429, 500, 503, 504):
                raise
            logger.warning("Gemini model %s unavailable (%s); trying next", model, exc.code)
            last_error = exc

    assert last_error is not None
    raise last_error


def generate_with_fallback(client, contents, config=None, fast: bool = False):
    """
    Call Gemini, moving to the next model when one is temporarily unavailable
    (503 high demand, 429 rate limit, 404 retired model).
    fast=True: quick model first and no thinking, for small jobs.
    Returns (response, model_name).
    """
    return _with_fallback(client, contents, config, fast, stream=False)


def stream_with_fallback(client, contents, config=None, fast: bool = False):
    """Like generate_with_fallback, but returns (chunks, model_name): the answer arrives
    in pieces, so the page can show the first words while the rest is still written."""
    return _with_fallback(client, contents, config, fast, stream=True)


def quick_generate(contents, config=None):
    """Small structured jobs (reading request fields from text): quick model, no thinking."""
    return generate_with_fallback(get_gemini_client(), contents, config, fast=True)[0]


def careful_generate(contents, config=None):
    """Reading handwriting from a photo or scan: the main model, as the OCR step used."""
    return generate_with_fallback(get_gemini_client(), contents, config)[0]


# ---------------------------------------------------------------------------
# Answer cache (sample notices and quick questions are asked again and again)
# ---------------------------------------------------------------------------
# Only text that holds nothing personal is cached: knowledge-base questions without a
# document, and the built-in sample notices. User documents are never kept here.
ANSWER_CACHE_SECONDS = int(os.getenv("ANSWER_CACHE_SECONDS", "21600"))
ANSWER_CACHE_SIZE = int(os.getenv("ANSWER_CACHE_SIZE", "300"))
_answer_cache: "OrderedDict[str, tuple[float, dict]]" = OrderedDict()
_answer_cache_lock = threading.Lock()


def cache_key(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, default=str).encode()).hexdigest()


def cache_get(key: str) -> Optional[dict]:
    with _answer_cache_lock:
        hit = _answer_cache.get(key)
        if not hit:
            return None
        if time.time() - hit[0] > ANSWER_CACHE_SECONDS:
            _answer_cache.pop(key, None)
            return None
        _answer_cache.move_to_end(key)
        return dict(hit[1])


def cache_put(key: str, value: dict) -> None:
    with _answer_cache_lock:
        _answer_cache[key] = (time.time(), dict(value))
        _answer_cache.move_to_end(key)
        while len(_answer_cache) > ANSWER_CACHE_SIZE:
            _answer_cache.popitem(last=False)


# ---------------------------------------------------------------------------
# Streaming answers: one JSON object per line (NDJSON)
# ---------------------------------------------------------------------------
# A streamed endpoint sends {"type": "delta", "text": ...} pieces while the model writes,
# then {"type": "done", ...} with the same fields the plain JSON answer has. An error
# after the stream started arrives as {"type": "error", "status": ..., "detail": ...}.

def _error_event(exc: Exception, fallback_detail: str) -> dict:
    if isinstance(exc, HTTPException):
        return {"type": "error", "status": exc.status_code, "detail": exc.detail}
    logger.exception("Streaming answer failed", exc_info=exc)
    return {"type": "error", "status": 502, "detail": fallback_detail}


def ndjson_response(events, fallback_detail: str) -> StreamingResponse:
    def lines():
        try:
            for event in events:
                yield json.dumps(event, ensure_ascii=False) + "\n"
        except Exception as exc:  # noqa: BLE001 — the client must hear about it
            yield json.dumps(_error_event(exc, fallback_detail), ensure_ascii=False) + "\n"

    # X-Accel-Buffering: a proxy (nginx) must pass the pieces on at once, not collect them.
    return StreamingResponse(lines(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def final_event(events, fallback_detail: str) -> dict:
    """Run an answer's events to the end and return the 'done' payload (plain JSON mode)."""
    try:
        done = None
        for event in events:
            if event.get("type") == "done":
                done = event
        if done is None:
            raise HTTPException(status_code=502, detail=fallback_detail)
        return {k: v for k, v in done.items() if k != "type"}
    except HTTPException:
        raise
    except Exception:
        logger.exception("Gemini request failed")
        raise HTTPException(status_code=502, detail=fallback_detail)


LANGUAGE_INSTRUCTIONS = {
    "en": "Respond entirely in English.",
    "hi": "Respond entirely in Hindi (हिंदी). Use Devanagari script.",
    "te": "Respond entirely in Telugu (తెలుగు). Use Telugu script.",
}


def language_instruction(lang: str) -> str:
    return LANGUAGE_INSTRUCTIONS.get(lang, LANGUAGE_INSTRUCTIONS["en"])


# ---------------------------------------------------------------------------
# Basic routes
# ---------------------------------------------------------------------------

@app.get("/", include_in_schema=False)
def home():
    """People who open the bare address get the app, not a JSON message."""
    return RedirectResponse("/app", status_code=307)


# A drop of blood, used as the browser-tab icon (no image file to keep in sync)
FAVICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
    '<path d="M32 4C32 4 12 28 12 42a20 20 0 0 0 40 0C52 28 32 4 32 4z" fill="#c62828"/>'
    '<path d="M24 42a8 8 0 0 0 8 8" stroke="#fff" stroke-width="4" fill="none" stroke-linecap="round"/>'
    "</svg>"
)


@app.get("/favicon.ico", include_in_schema=False)
@app.get("/favicon.svg", include_in_schema=False)
def favicon():
    return Response(FAVICON_SVG, media_type="image/svg+xml",
                    headers={"Cache-Control": "public, max-age=86400"})


NOT_FOUND_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Page not found · Blood Warriors</title>
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<style>
  :root { color-scheme: light dark; }
  body { margin: 0; min-height: 100vh; display: grid; place-items: center; padding: 16px;
         font-family: system-ui, sans-serif; background: #fff8f6; color: #2b1b1b; }
  @media (prefers-color-scheme: dark) { body { background: #1c1414; color: #f3e9e7; } }
  main { max-width: 420px; text-align: center; }
  h1 { font-size: 1.5rem; margin: 12px 0 8px; }
  p { line-height: 1.5; margin: 6px 0; }
  a { display: inline-block; margin-top: 18px; padding: 12px 22px; border-radius: 10px;
      background: #c62828; color: #fff; text-decoration: none; font-weight: 600; }
  a:focus-visible { outline: 3px solid #ff8a80; outline-offset: 3px; }
</style></head>
<body><main>
  <svg width="56" height="56" viewBox="0 0 64 64" aria-hidden="true">
    <path d="M32 4C32 4 12 28 12 42a20 20 0 0 0 40 0C52 28 32 4 32 4z" fill="#c62828"/></svg>
  <h1>This page does not exist</h1>
  <p lang="hi">यह पेज मौजूद नहीं है।</p>
  <p lang="te">ఈ పేజీ లేదు.</p>
  <a href="/app">Go to the app · ऐप खोलें · యాప్ తెరవండి</a>
</main></body></html>"""


@app.exception_handler(StarletteHTTPException)
async def not_found_page(request: Request, exc: StarletteHTTPException):
    """Unknown pages opened in a browser get a friendly page in all three languages.
    API calls (and every other error) keep the usual JSON answer the app expects."""
    if (exc.status_code == 404 and not request.url.path.startswith("/api/")
            and "text/html" in request.headers.get("accept", "")):
        return HTMLResponse(NOT_FOUND_PAGE, status_code=404)
    return await http_exception_handler(request, exc)


@app.get("/health")
def health_check():
    return {
        "status": "healthy",
        "service": "document-processing-backend",
    }


@app.get("/api/contact")
def get_contact():
    """Return the configurable Blood Warriors contact details (FR-27m).
    `configured` is false when no helpline number is set: the page then hides call buttons."""
    return BLOOD_WARRIORS_CONTACT


# The single-page "Explain & Act" UI is served from here, so it talks to the
# API on the same origin and needs no CORS setup.
EXPLAIN_AND_ACT_UI = Path(__file__).resolve().parent.parent / "explain-and-act.html"


@app.get("/app", include_in_schema=False)
def explain_and_act_ui():
    if not EXPLAIN_AND_ACT_UI.is_file():
        raise HTTPException(status_code=404, detail="explain-and-act.html not found.")
    # no-cache: the browser must ask for the page again on every load instead of
    # reusing a stale copy, so UI updates show up without a hard refresh.
    return FileResponse(EXPLAIN_AND_ACT_UI, media_type="text/html", headers={"Cache-Control": "no-cache"})


# ---------------------------------------------------------------------------
# Text extraction
# ---------------------------------------------------------------------------

def extract_pdf_text(content: bytes) -> tuple[str, str]:
    """
    Extract embedded PDF text first.
    Use OCR when the PDF has no readable embedded text.
    """
    embedded_text = pdf_embedded_text(content)
    if embedded_text:
        return embedded_text, "pdf_text_extraction"
    return ocr_pdf(content)


def pdf_embedded_text(content: bytes) -> str:
    """The PDF's own text layer ('' for a scan). Rejects locked or too-long PDFs."""
    try:
        reader = PdfReader(BytesIO(content))

        if reader.is_encrypted:
            raise HTTPException(
                status_code=400,
                detail="Password-protected PDFs are not supported.",
            )

        if len(reader.pages) > MAX_PDF_PAGES:
            raise HTTPException(
                status_code=413,
                detail=(
                    f"PDFs are limited to {MAX_PDF_PAGES} pages "
                    "in this prototype."
                ),
            )

        pages = [
            page.extract_text() or ""
            for page in reader.pages
        ]

        return "\n\n".join(pages).strip()

    except HTTPException:
        raise

    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail="Unable to read this PDF.",
        ) from exc


def ocr_pdf(content: bytes) -> tuple[str, str]:
    # No embedded text was found in the PDF.
    # First, attempt extraction via Gemini Multimodal Vision (supports handwriting and scans).
    try:
        response, _ = generate_with_fallback(
            get_gemini_client(),
            [
                genai_types.Part.from_bytes(data=content, mime_type="application/pdf"),
                (
                    "You are an expert OCR and medical document transcription system. "
                    "Transcribe all text from this PDF accurately, including any "
                    "handwritten doctor notes, prescriptions, blood requisition slips, "
                    "hospital details, dates, and clinical numbers in English, Hindi, or Telugu.\n\n"
                    "Rules:\n"
                    "1. Preserve the original layout, sections, labels, and numbers.\n"
                    "2. If handwriting is cursive or messy, transcribe what can be deciphered and "
                    "mark illegible parts as [unclear]. Do not guess or hallucinate.\n"
                    "3. Return ONLY the transcribed text without extra commentary."
                ),
            ],
        )
        text = (response.text or "").strip()
        if text:
            return text, "gemini_vision_ocr"
    except Exception as exc:
        logger.warning("Gemini vision PDF OCR unavailable or failed: %s. Falling back to Poppler/Tesseract.", exc)

    # Fallback: convert pages to images and run Tesseract OCR
    try:
        images = convert_from_bytes(
            content,
            dpi=200,
            fmt="ppm",
            thread_count=1,
            last_page=MAX_PDF_PAGES,
        )

        extracted_pages = [
            pytesseract.image_to_string(
                image,
                lang="eng",
            )
            for image in images
        ]

        text = "\n\n".join(extracted_pages).strip()

        if text:
            return text, "pdf_ocr"

        return "", "no_text_found"

    except HTTPException:
        raise

    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail=(
                "Could not extract text from this PDF. "
                "Ensure GEMINI_API_KEY is configured or Poppler and "
                "Tesseract are installed."
            ),
        ) from exc


def extract_image_text(content: bytes, mime_type: str = "image/jpeg") -> tuple[str, str]:
    """
    Extract text from JPG, JPEG, and PNG images.
    Uses Gemini Multimodal Vision to recognize cursive doctor handwriting,
    transcription of medical prescriptions, and Indic languages (English, Hindi, Telugu).
    Falls back to Tesseract OCR if Gemini is unavailable.
    """
    # 1. Primary: Gemini Multimodal Vision for handwriting and doctor prescriptions.
    # generate_with_fallback moves to the next model only when one is busy or missing.
    if True:
        try:
            response, _ = generate_with_fallback(
                get_gemini_client(),
                [
                    genai_types.Part.from_bytes(data=content, mime_type=mime_type),
                    (
                        "You are an expert OCR and medical document transcription system. "
                        "Transcribe all text from this image accurately, including cursive "
                        "doctor handwriting, prescription details, blood requisition slips, "
                        "hospital names, dates, blood groups, and clinical notes in English, Hindi, or Telugu.\n\n"
                        "Rules:\n"
                        "1. Preserve the original layout, lines, labels, and numbers as closely as possible.\n"
                        "2. If handwriting is messy or cursive, transcribe what is decipherable and "
                        "mark illegible parts with [unclear]. Do not invent or guess medical terms or numbers.\n"
                        "3. Return ONLY the transcribed text without conversational remarks or metadata."
                    ),
                ],
            )
            text = (response.text or "").strip()
            if text:
                return text, "gemini_vision_ocr"
        except Exception as exc:
            logger.warning("Gemini vision image OCR failed: %s", str(exc)[:200])

    # 2. Fallback: Classical Tesseract OCR (if installed)
    try:
        with Image.open(BytesIO(content)) as image:
            image.load()
            image = image.convert("RGB")
            text = pytesseract.image_to_string(
                image,
                lang="eng",
            ).strip()
            if text:
                return text, "image_ocr"
            return "", "no_text_found"

    except UnidentifiedImageError as exc:
        raise HTTPException(
            status_code=400,
            detail="The uploaded file is not a valid image.",
        ) from exc

    except HTTPException:
        raise

    except Exception as exc:
        logger.warning("Tesseract OCR failed: %s", exc)
        return "", "no_text_found"


async def read_and_extract_file(file: UploadFile) -> tuple[str, str, str]:
    """Read an uploaded file and return (text, method, filename)."""
    content, extension, filename = await read_upload(file)
    # OCR and Gemini block for seconds: run them on a worker thread so the
    # server keeps answering other requests meanwhile.
    text, method = await run_in_threadpool(extract_from_bytes, content, extension)
    return text.strip(), method, filename


IMAGE_MIME_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}


async def read_upload(file: UploadFile) -> tuple[bytes, str, str]:
    """Check and read an uploaded file: (content, extension, filename)."""
    filename = file.filename or ""
    extension = Path(filename).suffix.lower()

    if extension not in SUPPORTED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=(
                "Unsupported file format. Upload PDF, DOCX, "
                "TXT, JPG, JPEG, or PNG."
            ),
        )

    try:
        content = await file.read(MAX_FILE_SIZE + 1)

        if not content:
            raise HTTPException(
                status_code=400,
                detail="The uploaded file is empty.",
            )

        if len(content) > MAX_FILE_SIZE:
            raise HTTPException(
                status_code=413,
                detail="The file must not exceed 10 MB.",
            )

        return content, extension, filename

    finally:
        await file.close()


def extract_from_bytes(content: bytes, extension: str) -> tuple[str, str]:
    """Text from an uploaded file's bytes (blocking: call it on a worker thread)."""
    if True:
        method = ""

        if extension == ".txt":
            try:
                text = content.decode("utf-8-sig")
            except UnicodeDecodeError as exc:
                raise HTTPException(
                    status_code=400,
                    detail="The text file must use UTF-8 encoding.",
                ) from exc
            method = "text_file"

        elif extension == ".docx":
            try:
                document = Document(BytesIO(content))
                paragraphs = [
                    paragraph.text
                    for paragraph in document.paragraphs
                    if paragraph.text.strip()
                ]
                text = "\n".join(paragraphs)
                method = "docx_text_extraction"
            except Exception as exc:
                raise HTTPException(
                    status_code=400,
                    detail="Unable to read this Word document.",
                ) from exc

        elif extension == ".pdf":
            text, method = extract_pdf_text(content)

        else:
            mime_map = {
                ".png": "image/png",
                ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg",
            }
            mime_type = mime_map.get(extension, "image/jpeg")
            text, method = extract_image_text(content, mime_type)

        return text, method


@app.post("/api/extract-text")
async def extract_text(file: UploadFile = File(...)):
    """
    Extract text from supported documents and images.
    """
    text, method, filename = await read_and_extract_file(file)

    if not text:
        return {
            "filename": filename,
            "status": "no_text_found",
            "characters": 0,
            "text": "",
            "method": method,
            "message": (
                "No readable text was detected. Try a clearer "
                "image or a document with larger text."
            ),
        }

    return {
        "filename": filename,
        "status": "success",
        "characters": len(text),
        "text": text,
        "method": method,
        "message": "Text extracted successfully.",
    }


# ---------------------------------------------------------------------------
# Explain endpoint (FR-9 to FR-16a)
# ---------------------------------------------------------------------------

class ExplainRequest(BaseModel):
    text: str = Field(
        ...,
        min_length=1,
        max_length=100_000,
        description="Text extracted from the user's document",
    )
    language: str = Field(
        default="en",
        description="Language code: en, hi, or te",
    )
    stream: bool = Field(default=False, description="Send the answer in pieces (NDJSON) while it is written")
    cacheable: bool = Field(default=False, description="The text is one of the app's sample notices, so its answer may be reused")


EXPLAIN_FAILED = (
    "Gemini could not generate an explanation. "
    "Check your API key, model name, network connection, and server logs."
)


@app.post("/api/explain")
def explain_information(request: ExplainRequest):
    """Explain extracted document text using Google Gemini."""

    if not request.text.strip():
        raise HTTPException(
            status_code=400,
            detail="Please provide readable document text.",
        )

    purge_expired_sessions()
    client = get_gemini_client()
    events = _explain_events(client, request)
    if request.stream:
        return ndjson_response(events, EXPLAIN_FAILED)
    return final_event(events, EXPLAIN_FAILED)


def _explain_events(client, request: ExplainRequest):
    key = cache_key("explain", request.text, request.language, contact_line()) if request.cacheable else None
    cached = cache_get(key) if key else None
    if cached:
        explanation, model = cached["explanation"], cached["model"]
        yield {"type": "delta", "text": explanation}
    else:
        chunks, model = stream_with_fallback(
            client,
            (
                "You are an assistant for a project called Making Information "
                "Understandable, associated with the NGO Blood Warriors.\n\n"
                f"{language_instruction(request.language)}\n\n"
                "Your job is to explain complex documents in clear, simple language "
                "that a person with limited literacy can understand.\n\n"
                "Structure your response with these sections:\n\n"
                "## Simple Explanation\n"
                "Explain the document in short sentences and bullet points. "
                "Use everyday words. Explain any difficult terms in parentheses.\n\n"
                "## Key Points\n"
                "List all important facts: names, numbers, dates, amounts, "
                "eligibility conditions, deadlines.\n\n"
                "## What You Should Do Next\n"
                "Give a numbered list of concrete steps the reader should take.\n\n"
                "## Warning Signs\n"
                "If this is medical or health-related, list any urgent signs "
                "that mean the reader should see a doctor immediately. "
                "If not medical, skip this section.\n\n"
                "## Important Notice\n"
                "- If medical: 'This explanation is for understanding only. "
                "It is not medical advice. Please talk to a doctor before "
                "making health decisions.'\n"
                "- For blood donation or patient support queries, add: "
                f"'For help, {contact_line()}.'\n\n"
                "Rules:\n"
                "- Use ONLY information from the document below.\n"
                "- Keep ALL important facts: names, numbers, dates, amounts, "
                "conditions, warnings.\n"
                "- Do NOT invent facts, diagnose conditions, or suggest medicines.\n"
                "- If something is unclear or missing, say so.\n"
                "- Keep names, numbers, dates and medical terms exactly correct "
                "when writing in another language.\n"
                "- For information that changes often (blood requests, donation "
                "camps, scheme deadlines), say 'Please contact Blood Warriors for "
                "the latest information.'\n"
                f"- {CONTACT_RULE}\n"
                f"- {USER_TEXT_RULE}\n\n"
                + user_block("DOCUMENT", request.text)
            ),
        )
        parts = []
        for chunk in chunks:
            if chunk.text:
                parts.append(chunk.text)
                yield {"type": "delta", "text": chunk.text}
        explanation = "".join(parts)

        if not explanation:
            raise HTTPException(
                status_code=502,
                detail="Gemini returned an empty explanation. Please try again.",
            )
        if key:
            cache_put(key, {"explanation": explanation, "model": model})

    # Create a new session for follow-up chat
    session_id = create_session([
        {"role": "user", "content": f"Document text:\n{request.text}"},
        {"role": "assistant", "content": explanation},
    ])

    yield {
        "type": "done",
        "status": "success",
        "explanation": explanation,
        "model": model,
        "session_id": session_id,
    }


# ---------------------------------------------------------------------------
# Structured explain endpoint (Explain & Act UI)
# ---------------------------------------------------------------------------

# The Explain & Act UI fills fixed slots (summary, key points, checklist,
# urgent banner) and links each one back to the sentence it came from, so it
# needs fields instead of the markdown that /api/explain returns.

class KeyPoint(BaseModel):
    label: str = Field(description="2-4 word heading in CAPITALS, e.g. 'SAMPLE DEADLINE'")
    value: str = Field(description="The fact itself, short and simple")
    icon: str = Field(description="One emoji that fits the point")
    quote: str = Field(description="Exact sentence or phrase copied from the document that this point comes from, or ''")
    date: str = Field(description="If this point is a deadline or appointment: ISO date 'YYYY-MM-DD' or 'YYYY-MM-DDTHH:MM', else ''")


class UrgentFlag(BaseModel):
    is_urgent: bool = Field(description="True only if the reader must act within about 48 hours of today, or the document says urgent/immediately")
    message: str = Field(description="One sentence saying what must be done and by when, or ''")


class StructuredExplanation(BaseModel):
    summary: str = Field(description=(
        "What the document means for the reader, in plain words. Match the length to how much "
        "the document says: 2-3 sentences for a short note; for a report, discharge summary or "
        "letter with several findings, 2-3 short paragraphs separated by a blank line: (1) what "
        "is happening and why, (2) what the main results or terms mean in everyday words, "
        "(3) what happens next. Each paragraph 2-4 short sentences. Do not repeat the key "
        "points word for word, and never add anything the document does not say."))
    summary_quote: str = Field(description="Exact sentence copied from the document that best supports the summary, or ''")
    warning: str = Field(description="The single most important caution or condition, starting with '⚠ ', or ''")
    warning_quote: str = Field(description="Exact sentence copied from the document that the warning comes from, or ''")
    key_points: list[KeyPoint] = Field(description="2-6 important facts: dates, deadlines, names, numbers, amounts, documents, eligibility rules")
    notice: str = Field(description="What the reader must not miss or do wrong, in 1-2 sentences, or ''")
    steps: list[str] = Field(description="2-6 concrete things the reader should do next, in order")
    urgent: UrgentFlag
    disclaimer: str = Field(description="Short disclaimer, e.g. that this is for understanding only and not medical advice")


@app.post("/api/explain-structured")
def explain_structured(request: ExplainRequest):
    """Explain document text as structured fields for the Explain & Act UI."""

    if not request.text.strip():
        raise HTTPException(
            status_code=400,
            detail="Please provide readable document text.",
        )

    purge_expired_sessions()
    client = get_gemini_client()

    prompt = (
        "You are an assistant for a project called Making Information "
        "Understandable, associated with the NGO Blood Warriors, which supports "
        "thalassemia patients, caregivers and blood donors in India.\n\n"
        f"{language_instruction(request.language)} "
        "The 'quote' fields are the only exception: copy them exactly from the "
        "document, in the document's own language.\n\n"
        "Explain the document below for a person with limited literacy. Use "
        "short sentences and everyday words; explain difficult terms in "
        "parentheses. The more the document says, the fuller the summary should "
        "be: a short note needs a few sentences, a detailed report needs a few "
        "short paragraphs, but never pad or guess.\n\n"
        f"Today's date is {date.today().isoformat()}. Use it to turn relative "
        "dates such as 'Wednesday' or 'tomorrow' into real dates, and to decide "
        "whether something is urgent.\n\n"
        "Rules:\n"
        "- Use ONLY information from the document. Leave a field empty ('' or []) "
        "rather than inventing anything.\n"
        "- Keep ALL important facts: names, numbers, dates, amounts, conditions, "
        "warnings. Keep names, numbers, dates and medical terms exactly correct "
        "when writing in another language.\n"
        "- Do NOT diagnose conditions or suggest medicines.\n"
        "- Every quote must be copied character for character from the document.\n"
        "- For information that changes often (blood requests, donation camps, "
        "scheme deadlines), tell the reader to contact Blood Warriors for the "
        f"latest information ({contact_details() or 'through their official helpline'}).\n"
        f"- {CONTACT_RULE}\n"
        f"- {USER_TEXT_RULE}\n\n"
        + user_block("DOCUMENT", request.text)
    )

    # Sample notices: same text, language and day give the same answer (the prompt has today's date)
    key = (cache_key("explain-structured", request.text, request.language, date.today().isoformat(),
                     contact_details()) if request.cacheable else None)
    cached = cache_get(key) if key else None

    try:
        if cached:
            explanation = StructuredExplanation.model_validate(cached["explanation"])
            model = cached["model"]
        else:
            response, model = generate_with_fallback(
                client,
                prompt,
                config=genai_types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=StructuredExplanation,
                ),
            )

            if not response.text:
                raise HTTPException(
                    status_code=502,
                    detail="Gemini returned an empty explanation. Please try again.",
                )

            explanation = StructuredExplanation.model_validate_json(response.text)
            # Paragraph breaks sometimes arrive as the two characters "\n" instead of a
            # newline, or as a run of spaces: turn both into a real blank line.
            explanation.summary = re.sub(r"(?:\\n)+| {3,}", "\n\n", explanation.summary).strip()
            if key:
                cache_put(key, {"explanation": explanation.model_dump(), "model": model})

        # Follow-up questions go through /api/chat with this session.
        session_id = create_session([
            {"role": "user", "content": f"Document text:\n{request.text}"},
            {"role": "assistant", "content": explanation.model_dump_json()},
        ])

        return {
            "status": "success",
            "explanation": explanation.model_dump(),
            "model": model,
            "session_id": session_id,
        }

    except HTTPException:
        raise
    except Exception:
        logger.exception("Gemini request failed")
        raise HTTPException(
            status_code=502,
            detail=(
                "Gemini could not generate an explanation. "
                "Check your API key, model name, network connection, and server logs."
            ),
        )


# ---------------------------------------------------------------------------
# Blood requests for donors (Explain & Act UI)
# ---------------------------------------------------------------------------

def iso_date(value: str) -> Optional[date]:
    try:
        return date.fromisoformat((value or "").strip())
    except ValueError:
        return None


def int_or(value, default: int = 0) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default

# Only these columns ever leave the server: patient names, attendant names and
# phone numbers stay private (donors contact Blood Warriors, not the family).
URGENCY_ORDER = {"Critical": 0, "High": 1, "Normal": 2}


def phone10(value: str) -> str:
    """The last 10 digits of a phone number, used to tell whether two numbers are the same."""
    return re.sub(r"\D", "", value or "")[-10:]


@app.get("/api/blood-requests")
def blood_requests(user: Optional[dict] = Depends(require_member)):
    """Anonymous blood requests: open ones first (most urgent, soonest), then expired ones,
    which the page hides unless asked. Malformed rows are skipped, not fatal.
    `you_accepted` tells the signed-in person whether they already said "I can donate"."""
    rows = read_request_rows()
    accepted = read_responses()
    status_log = notifications.read_status_log()
    today = date.today()
    my_phone = phone10((user or {}).get("phone", ""))

    requests_out = []
    for row in rows:
        due = iso_date(row["Required_By_Date"])
        history = status_log.get(row["Request_ID"].upper(), [])
        if history and history[-1]["Status"] in notifications.FINAL_STATUSES:
            continue  # fulfilled or closed by Blood Warriors: donors no longer need to see it
        replies = accepted.get(row["Request_ID"].upper(), [])
        requests_out.append({
            "id": row["Request_ID"],
            "blood_group": row["Blood_Group_Required"],
            "component": row["Component_Required"],
            "units": int_or(row["Units_Required"]),
            "urgency": row["Urgency_Level"],
            "hospital": row["Hospital_Name"],
            "city": row["City_District"],
            "state": row["State"],
            "required_by": row["Required_By_Date"],
            "expired": bool(due and due < today),
            "accepted": len(replies),
            "you_accepted": bool(my_phone) and any(phone10(r["Phone"]) == my_phone for r in replies),
        })
    requests_out.sort(key=lambda r: (
        r["expired"], URGENCY_ORDER.get(r["urgency"], 3), iso_date(r["required_by"]) or date.max))
    return {"requests": requests_out, "today": today.isoformat()}


# ---------------------------------------------------------------------------
# Donors (and volunteers donating) accept a blood request
# ---------------------------------------------------------------------------

# One row per "I can donate": who, for which request, and how to reach them.
# Only volunteers see these contacts (in /api/blood-requests/records); the public
# request list only shows how many people accepted.
REQUEST_RESPONSES_CSV = Path(
    os.getenv("REQUEST_RESPONSES_CSV", DATA_DIR / "request_responses.csv")
)
RESPONSE_FIELDS = ["Response_ID", "Request_ID", "Donor_Name", "Phone", "Blood_Group",
                   "Responder_Role", "Note", "Accepted_At"]
_responses_lock = threading.Lock()

BLOOD_GROUPS = ["A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"]
# Red-cell compatibility: recipient -> donor groups that can give to them
RED_CELL_DONORS = {
    "O-": {"O-"},
    "O+": {"O-", "O+"},
    "A-": {"O-", "A-"},
    "A+": {"O-", "O+", "A-", "A+"},
    "B-": {"O-", "B-"},
    "B+": {"O-", "O+", "B-", "B+"},
    "AB-": {"O-", "A-", "B-", "AB-"},
    "AB+": set(BLOOD_GROUPS),
}
RED_CELL_COMPONENTS = ("whole blood", "prbc", "packed red", "red cell", "blood")


def blood_group_match(donor: str, recipient: str, component: str) -> Optional[bool]:
    """True/False for red-cell components; None when the blood bank has to decide
    (plasma and platelets follow different rules)."""
    comp = (component or "").strip().lower()
    if not any(c in comp for c in RED_CELL_COMPONENTS) or comp in ("plasma", "platelets"):
        return None
    allowed = RED_CELL_DONORS.get((recipient or "").strip().upper())
    return None if allowed is None else donor.strip().upper() in allowed


def read_responses() -> dict[str, list[dict]]:
    """Acceptances grouped by Request_ID."""
    if db.enabled():
        grouped: dict[str, list[dict]] = {}
        for row in db.select("request_responses", RESPONSE_FIELDS):
            grouped.setdefault(row["Request_ID"].upper(), []).append(row)
        return grouped
    if not REQUEST_RESPONSES_CSV.is_file():
        return {}
    grouped = {}
    with REQUEST_RESPONSES_CSV.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            if None in row or not (row.get("Request_ID") or "").strip():
                continue  # malformed line: skip it rather than break every page
            clean = {k: (row.get(k) or "").strip() for k in RESPONSE_FIELDS}
            grouped.setdefault(clean["Request_ID"].upper(), []).append(clean)
    return grouped


def record_request_response(req_id: str, name: str, phone: str, blood_group: str,
                            role: str = "donor", note: str = "") -> tuple[Optional[dict], int]:
    """Add one acceptance. Returns (row, total accepted), or (None, total) if this phone already did."""
    with _responses_lock:
        existing = read_responses().get(req_id.upper(), [])
        if any(re.sub(r"\D", "", r["Phone"])[-10:] == re.sub(r"\D", "", phone)[-10:] for r in existing):
            return None, len(existing)
        row = {
            "Response_ID": f"RSP-{uuid.uuid4().hex[:8].upper()}",
            "Request_ID": req_id,
            "Donor_Name": name,
            "Phone": phone,
            "Blood_Group": blood_group,
            "Responder_Role": role,
            "Note": note.strip().replace("\n", " "),
            "Accepted_At": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        if db.enabled():
            db.insert("request_responses", RESPONSE_FIELDS, [row])
            return row, len(existing) + 1
        REQUEST_RESPONSES_CSV.parent.mkdir(parents=True, exist_ok=True)
        new_file = not REQUEST_RESPONSES_CSV.is_file() or REQUEST_RESPONSES_CSV.stat().st_size == 0
        with REQUEST_RESPONSES_CSV.open("a", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=RESPONSE_FIELDS)
            if new_file:
                writer.writeheader()
            writer.writerow({k: csv_safe(v) for k, v in row.items()})
    return row, len(existing) + 1


BloodGroup = Literal["A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"]


class AcceptRequest(BaseModel):
    # Signed-in people are always recorded with their account's name and phone; these
    # two are only read when login is switched off (local development without a database).
    name: str = Field(default="", max_length=80)
    phone: str = Field(default="", max_length=20)
    # Used when the account has no blood group (volunteer accounts)
    blood_group: Optional[BloodGroup] = None
    role: Literal["donor", "coordinator"] = "donor"
    note: str = Field(default="", max_length=300)
    consent: bool = Field(..., description="Agreed to share name and phone with Blood Warriors")


@app.post("/api/blood-requests/{request_id}/accept")
def accept_blood_request(request_id: str, payload: AcceptRequest, request: Request,
                         user: Optional[dict] = Depends(require_member)):
    """Record that a donor (or a volunteer donating) can give blood for a request.
    The name and phone come from the signed-in account, never from the form, so nobody
    can accept in someone else's name (and block that person from accepting)."""
    rate_limit(request, "accept", ACCEPT_LIMIT_PER_HOUR)
    if not payload.consent:
        raise HTTPException(status_code=400, detail="Please agree to share your contact details with Blood Warriors.")

    if user:
        name, phone = user["name"], user["phone"]
        account_group = (user.get("blood_group") or "").upper()
        blood_group = account_group if account_group in BLOOD_GROUPS else payload.blood_group
        role = "coordinator" if user["role"] == "volunteer" else "donor"
    else:
        name, phone, blood_group, role = payload.name.strip(), payload.phone, payload.blood_group, payload.role
        if len(name) < 2:
            raise HTTPException(status_code=400, detail="Please enter your name.")
    phone = re.sub(r"[^\d+]", "", phone or "")
    if len(re.sub(r"\D", "", phone)) < 10:
        raise HTTPException(status_code=400, detail=(
            "Please add a valid phone number to your profile first." if user
            else "Please enter a valid phone number."))
    if not blood_group:
        raise HTTPException(status_code=400, detail="Please choose your blood group.")

    req = open_request_or_error(request_id)
    row, accepted = record_acceptance(req, name, phone, blood_group, role, payload.note)
    # Keep every screen in step: the donor's alert for this request (if they got one)
    # now says accepted too, in their inbox and on the volunteer screen.
    if user and user["role"] == "donor":
        notifications.mark_accepted_for_request(req["Request_ID"], user, payload.note)
    units = int_or(req.get("Units_Required"))
    return {
        "status": "accepted",
        "response_id": row["Response_ID"],
        "request_id": req["Request_ID"],
        "accepted": accepted,
        "units": units,
        "compatible": blood_group_match(blood_group, req["Blood_Group_Required"], req.get("Component_Required", "")),
        "message": "Thank you! Blood Warriors will call you to confirm the time and place.",
    }


def open_request_or_error(request_id: str) -> dict:
    """The request row, or 404 when it is gone / 409 when its date passed or it was closed."""
    req = find_patient_request(request_id)
    if req is None:
        raise HTTPException(status_code=404, detail="This blood request no longer exists.")
    due = iso_date(req["Required_By_Date"])
    if due and due < date.today():
        raise HTTPException(status_code=409, detail="This request's date has passed. Please choose another request.")
    if notifications.is_closed(req["Request_ID"]):
        raise HTTPException(status_code=409, detail="Blood Warriors has closed this request. Thank you for offering!")
    return req


def record_acceptance(req: dict, name: str, phone: str, blood_group: str, role: str, note: str = "",
                      allow_existing: bool = False) -> tuple[dict, int]:
    """Append an "I can donate" row for this request. Returns (row, accepted count).
    The same phone twice is a 409, unless allow_existing (then the earlier row is kept)."""
    row, accepted = record_request_response(req["Request_ID"], name.strip(), phone, blood_group, role, note)
    if row is not None:
        return row, accepted
    if not allow_existing:
        raise HTTPException(status_code=409, detail="You have already accepted this request. Thank you!")
    digits = re.sub(r"\D", "", phone)[-10:]
    earlier = next(r for r in read_responses().get(req["Request_ID"].upper(), [])
                   if re.sub(r"\D", "", r["Phone"])[-10:] == digits)
    return earlier, accepted


# ---------------------------------------------------------------------------
# Donor inbox: requests in the donor's city for their blood group
# ---------------------------------------------------------------------------

def notify_matching_donors(req_id: str) -> Optional[dict]:
    """Alert matching donors and the NGO dashboard. Never makes saving fail."""
    try:
        req = find_patient_request(req_id)
        return notifications.dispatch_request(req) if req else None
    except Exception:
        logger.exception("Notifying donors for %s failed", req_id)
        return None


def donor_view(n: dict, req: Optional[dict], today: date, closed_ids: Optional[set] = None,
               accepted: int = 0) -> dict:
    """What a donor sees: the need and the hospital, never the patient's name or phone.
    `accepted` is how many people have said "I can donate" so far."""
    req = req or {}
    due = iso_date(req.get("Required_By_Date", ""))
    if closed_ids is None:
        closed = notifications.is_closed(n["Request_ID"])
    else:
        closed = n["Request_ID"].upper() in closed_ids
    return {
        "id": n["Notification_ID"],
        "request_id": n["Request_ID"],
        "status": n["Status"],
        "note": n["Note"],
        "notified_at": n["Created_At"],
        "responded_at": n["Responded_At"],
        "blood_group": req.get("Blood_Group_Required") or n["Blood_Group"],
        "component": req.get("Component_Required", ""),
        "units": int_or(req.get("Units_Required")),
        "urgency": req.get("Urgency_Level", ""),
        "hospital": req.get("Hospital_Name", ""),
        "city": req.get("City_District") or n["City"],
        "state": req.get("State", ""),
        "required_by": req.get("Required_By_Date", ""),
        "expired": bool(due and due < today),
        "closed": closed or not req,
        "accepted": accepted,
    }


def closed_request_ids() -> set:
    return {rid for rid, h in notifications.read_status_log().items()
            if h and h[-1]["Status"] in notifications.FINAL_STATUSES}


@app.get("/api/donor/notifications")
def donor_notifications(user: dict = Depends(require_user)):
    """Blood requests sent to the signed-in donor, newest first."""
    if user["role"] != "donor":
        raise HTTPException(status_code=403, detail="Only donor accounts receive blood requests.")
    requests_by_id = {r["Request_ID"].upper(): r for r in read_request_rows()}
    closed = closed_request_ids()
    responses = read_responses()
    today = date.today()
    items = [donor_view(n, requests_by_id.get(n["Request_ID"].upper()), today, closed,
                        len(responses.get(n["Request_ID"].upper(), [])))
             for n in notifications.notifications_for_user(user)]
    return {
        "notifications": items,
        "pending": sum(1 for i in items if i["status"] == "pending" and not i["expired"] and not i["closed"]),
        "user": {"name": user["name"], "blood_group": user["blood_group"], "city": user.get("city", "")},
    }


class DonorResponse(BaseModel):
    action: Literal["accept", "decline"]
    note: str = Field(default="", max_length=300)


@app.post("/api/donor/notifications/{notification_id}/respond")
def respond_to_notification(notification_id: str, payload: DonorResponse, request: Request,
                            user: dict = Depends(require_user)):
    """A donor accepts or declines a blood request from their inbox."""
    if user["role"] != "donor":
        raise HTTPException(status_code=403, detail="Only donor accounts can respond to blood requests.")
    rate_limit(request, "accept", ACCEPT_LIMIT_PER_HOUR)
    mine = next((n for n in notifications.notifications_for_user(user)
                 if n["Notification_ID"].upper() == notification_id.strip().upper()), None)
    if mine is None:
        raise HTTPException(status_code=404, detail="This notification was not found.")
    req = open_request_or_error(mine["Request_ID"])
    try:
        updated, _ = notifications.respond(notification_id, user, payload.action, payload.note)
    except notifications.NotFound:
        raise HTTPException(status_code=404, detail="This notification was not found.")
    except notifications.Conflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))

    accepted = len(read_responses().get(req["Request_ID"].upper(), []))
    if payload.action == "accept":
        _, accepted = record_acceptance(req, user["name"], user["phone"], user["blood_group"], "donor",
                                        payload.note, allow_existing=True)
    return {
        "status": updated["Status"],
        "notification": donor_view(updated, req, date.today(), accepted=accepted),
        "accepted": accepted,
        "units": int_or(req.get("Units_Required")),
        "message": ("Thank you! Blood Warriors will call you to confirm the time and place."
                    if payload.action == "accept" else
                    "Thanks for letting us know. Blood Warriors will ask other donors."),
    }


# ---------------------------------------------------------------------------
# Patients follow their own requests
# ---------------------------------------------------------------------------

# Which account made which request. A separate table (not a column on blood_requests),
# so requests made by the WhatsApp bot and old imported rows need no change.
REQUEST_OWNERS_CSV = Path(os.getenv("REQUEST_OWNERS_CSV", DATA_DIR / "request_owners.csv"))
_owners_lock = threading.Lock()


def record_owner(request_id: str, user: Optional[dict]) -> None:
    """Remember who made a request. Never makes saving fail."""
    if not user:
        return
    row = {"Request_ID": request_id, "User_ID": str(user["id"])}
    try:
        if db.enabled():
            db.insert("request_owners", db.OWNER_FIELDS, [row])
            return
        with _owners_lock:
            REQUEST_OWNERS_CSV.parent.mkdir(parents=True, exist_ok=True)
            new_file = not REQUEST_OWNERS_CSV.is_file() or REQUEST_OWNERS_CSV.stat().st_size == 0
            with REQUEST_OWNERS_CSV.open("a", encoding="utf-8", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=db.OWNER_FIELDS)
                if new_file:
                    writer.writeheader()
                writer.writerow(row)
    except Exception:
        logger.exception("Recording the owner of %s failed", request_id)


def request_owners() -> dict[str, str]:
    """Request_ID (upper case) -> user id of the account that made it."""
    if db.enabled():
        rows = db.select("request_owners", db.OWNER_FIELDS)
    elif REQUEST_OWNERS_CSV.is_file():
        with REQUEST_OWNERS_CSV.open(encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
    else:
        rows = []
    return {(r.get("Request_ID") or "").upper(): (r.get("User_ID") or "") for r in rows}


# What a patient sees about donors: how many said yes, their blood group and when.
# Never a donor's name or phone: Blood Warriors connects the two sides.
@app.get("/api/my-requests")
def my_requests(user: dict = Depends(require_user)):
    """The signed-in person's own blood requests, newest first, with how many donors were
    alerted and how many accepted. Requests made before owners were recorded are matched
    by the contact number given in the request."""
    owners = request_owners()
    my_id, my_phone = str(user["id"]), phone10(user.get("phone", ""))
    responses = read_responses()
    alerts = notifications.notifications_by_request()
    status_log = notifications.read_status_log()
    today = date.today()

    out = []
    for row in reversed(read_request_rows()):
        rid = row["Request_ID"].upper()
        owner = owners.get(rid)
        mine = owner == my_id if owner else bool(my_phone) and phone10(row["Attendant_Contact"]) == my_phone
        if not mine:
            continue
        replies = responses.get(rid, [])
        notes = alerts.get(rid, [])
        due = iso_date(row["Required_By_Date"])
        out.append({
            "id": row["Request_ID"],
            "blood_group": row["Blood_Group_Required"],
            "component": row["Component_Required"],
            "units": int_or(row["Units_Required"]),
            "urgency": row["Urgency_Level"],
            "hospital": row["Hospital_Name"],
            "city": row["City_District"],
            "request_date": row["Request_Date"],
            "required_by": row["Required_By_Date"],
            "expired": bool(due and due < today),
            "status": notifications.effective_status(status_log.get(rid, []), notes, len(replies)),
            "donors_notified": len(notes),
            "accepted": len(replies),
            "offers": [{"blood_group": r["Blood_Group"], "accepted_at": r["Accepted_At"]} for r in replies],
        })
    return {"requests": out, "today": today.isoformat()}


# ---------------------------------------------------------------------------
# Follow-up chat endpoint (FR-17 to FR-21)
# ---------------------------------------------------------------------------

class ChatRequest(BaseModel):
    session_id: str = Field(..., description="Session ID from a previous explain or platform-ask call")
    message: str = Field(..., min_length=1, max_length=10_000)
    language: str = Field(default="en")
    stream: bool = Field(default=False, description="Send the answer in pieces (NDJSON) while it is written")


CHAT_FAILED = "Could not generate an answer. Please try again."


@app.post("/api/chat")
def chat_followup(request: ChatRequest):
    """Answer follow-up questions based on previous context."""

    purge_expired_sessions()
    with _sessions_lock:
        history = chat_sessions.get(request.session_id)
        if not history:
            raise HTTPException(
                status_code=404,
                detail="Your session has ended. Please explain your document or ask your question again.",
            )
        session_last_active[request.session_id] = time.time()
        history_now = trimmed_history(history)

    client = get_gemini_client()
    events = _chat_events(client, request, history, history_now)
    if request.stream:
        return ndjson_response(events, CHAT_FAILED)
    return final_event(events, CHAT_FAILED)


def _chat_events(client, request: ChatRequest, history: list[dict], history_now: list[dict]):
    # Build conversation context (opening context + the latest turns only)
    context_parts = []
    for msg in history_now:
        role_label = "User" if msg["role"] == "user" else "Assistant"
        context_parts.append(f"{role_label}: {msg['content']}")

    conversation_context = "\n\n".join(context_parts)

    # Platform sessions search the knowledge base again for each new question.
    role = session_roles.get(request.session_id)
    passages = retrieve_platform_passages(request.message, client) if role else []
    platform_part = ""
    if role:
        platform_part = (
            "Citation numbers in earlier messages refer to earlier passages. For "
            "this answer, cite only the NEW PLATFORM PASSAGES below.\n"
            + CITATION_RULES
            + f"\nNEW PLATFORM PASSAGES:\n{format_passages(passages)}\n\n"
        )

    chunks, model = stream_with_fallback(
        client,
        (
            "You are a helpful assistant for the Making Information "
            "Understandable project (Blood Warriors NGO).\n\n"
            f"{language_instruction(request.language)}\n\n"
            "Below is the conversation so far. The user has a follow-up question.\n"
            "Answer based ONLY on the information from the original document, "
            "the platform information already discussed, or the new platform "
            "passages (if any). If you don't know, "
            "say 'I don't have enough information to answer that.'\n"
            "Keep answers simple, clear, and short.\n"
            "Do NOT diagnose, suggest medicines, or invent facts.\n"
            f"{CONTACT_RULE} If they need help, {contact_line()}.\n"
            f"{USER_TEXT_RULE}\n\n"
            + user_block("CONVERSATION", conversation_context) + "\n\n"
            + platform_part
            + user_block("NEW QUESTION", request.message)
        ),
    )
    parts = []
    for chunk in chunks:
        if chunk.text:
            parts.append(chunk.text)
            yield {"type": "delta", "text": chunk.text}
    answer = "".join(parts)

    if not answer:
        raise HTTPException(
            status_code=502,
            detail="Gemini returned an empty answer.",
        )

    # Update session history, keeping it short (it is re-sent with every question)
    with _sessions_lock:
        if request.session_id in chat_sessions:
            history.append({"role": "user", "content": request.message})
            history.append({"role": "assistant", "content": answer})
            chat_sessions[request.session_id] = trimmed_history(history)

    yield {
        "type": "done",
        "status": "success",
        "answer": answer,
        "model": model,
        "session_id": request.session_id,
        "sources": cited_sources(answer, passages),
    }


# ---------------------------------------------------------------------------
# Platform question endpoint (FR-22 to FR-27l) — retrieval-augmented (RAG)
# ---------------------------------------------------------------------------

# Platform knowledge lives in backend/knowledge/ (Markdown files and uploaded
# PDFs) and is indexed by `python -m rag.ingest`. The team can add or update
# information without code changes (FR-27); the index reloads automatically.
knowledge_index = KnowledgeIndex(
    Path(__file__).resolve().parent / "knowledge" / ".index", embed_query
)

PASSAGES_PER_ANSWER = int(os.getenv("RAG_PASSAGES", "6"))

CITATION_RULES = (
    "Citation rules:\n"
    "- Every fact taken from the PLATFORM PASSAGES must end with its passage "
    "number in square brackets, e.g. 'Transfusions are needed every 2-3 weeks [2].'\n"
    "- Only use numbers from the passages listed below. Never put a number on "
    "information from the user's own document.\n"
    "- Passages from clinical guidelines are written for doctors: explain them "
    "in simple words, and never turn them into a personal treatment plan.\n"
)


NON_ENGLISH_SCRIPT = re.compile(r"[ऀ-ॿఀ-౿]")  # Devanagari, Telugu


def english_search_terms(client, text: str) -> str:
    """Translate a Hindi/Telugu question into English keywords for keyword search."""
    try:
        response, _ = generate_with_fallback(
            client,
            "Translate this question into English search keywords. Keep medical "
            "terms, scheme names and numbers. Reply with one line only.\n\n" + text[:600],
            fast=True,
        )
        return (response.text or "").strip()[:300]
    except Exception:
        logger.warning("Could not translate query for search; using original text")
        return ""


def _search_knowledge(query: str, info: Optional[dict] = None) -> list[Passage]:
    try:
        # All knowledge is open to every role; the role only shapes the answer's wording.
        return knowledge_index.search(query, k=PASSAGES_PER_ANSWER, info=info)
    except Exception:
        logger.exception("Knowledge search failed")
        return []


def retrieve_platform_passages(query: str, client=None, english_query: str = "") -> list[Passage]:
    """Passages for a question. The documents are mostly English, so a Hindi/Telugu question
    needs English words too: english_query when the caller already has them (the voice
    assistant gets them from its first call). Otherwise the multilingual embedding search
    is tried first, and the question is translated (one more Gemini call) only when that
    search could not run or found nothing."""
    english_query = english_query.strip()[:300]
    if english_query and english_query.lower() != query.strip().lower():
        return _search_knowledge(f"{query}\n{english_query}")
    info: dict = {}
    passages = _search_knowledge(query, info)
    if (client is not None and NON_ENGLISH_SCRIPT.search(query)
            and (not info.get("vector") or not passages)):
        english = english_search_terms(client, query)
        if english:
            passages = _search_knowledge(f"{query}\n{english}")
    return passages


def format_passages(passages: list[Passage]) -> str:
    if not passages:
        return "(No platform information matched this question.)"
    blocks = []
    for number, passage in enumerate(passages, 1):
        where = passage.source_name + (f", page {passage.page}" if passage.page else "")
        note = f"\n(Note: {passage.note})" if passage.note else ""
        blocks.append(f"[{number}] {passage.title} — {where}{note}\n{passage.text}")
    return "\n\n".join(blocks)


def cited_sources(answer: str, passages: list[Passage]) -> list[dict]:
    """The passages the answer actually cites, for the 'Sources' list (FR-27d)."""
    # Matches [2] as well as grouped citations like [1, 4] or [1,2,3].
    cited = {
        int(n)
        for group in re.findall(r"\[(\d{1,2}(?:\s*,\s*\d{1,2})*)\]", answer)
        for n in group.split(",")
    }
    # Passages from the same page of the same document are shown as one source.
    sources: dict[tuple, dict] = {}
    for number, passage in enumerate(passages, 1):
        if number not in cited:
            continue
        key = (passage.title, passage.source_url, passage.page)
        if key in sources:
            sources[key]["ids"].append(number)
        else:
            sources[key] = {"ids": [number], **passage.citation()}
    return list(sources.values())


class PlatformAskRequest(BaseModel):
    role: str = Field(..., max_length=20, description="'patient' or 'donor'")
    topic: str = Field(default="", max_length=200, description="Selected topic category")
    question: str = Field(default="", max_length=4000, description="User's question")
    document_text: str = Field(default="", max_length=100_000, description="Text from uploaded document, if any")
    language: str = Field(default="en", max_length=5)
    stream: bool = Field(default=False, description="Send the answer in pieces (NDJSON) while it is written")


ASK_FAILED = "Could not generate an answer. Please try again."


@app.get("/api/knowledge/status")
def knowledge_status():
    """How much platform knowledge is indexed (for checking the RAG setup)."""
    ready = knowledge_index.ready
    return {
        "ready": ready,
        "passages": len(knowledge_index.chunks),
        "embeddings": knowledge_index.embeddings is not None,
        **knowledge_index.meta,
    }


@app.post("/api/platform-ask")
def platform_ask(request: PlatformAskRequest):
    """Answer questions from retrieved platform knowledge, optionally combined with an uploaded document."""

    role = request.role.lower()
    if role not in ("patient", "donor"):
        raise HTTPException(status_code=400, detail="Role must be 'patient' or 'donor'.")

    if not request.question.strip() and not request.document_text.strip():
        raise HTTPException(
            status_code=400,
            detail="Please provide a question or upload a document.",
        )

    purge_expired_sessions()
    client = get_gemini_client()
    events = platform_answer_events(client, role, request)
    if request.stream:
        return ndjson_response(events, ASK_FAILED)
    return final_event(events, ASK_FAILED)


def platform_answer_events(client, role: str, request: PlatformAskRequest, english_query: str = ""):
    """The knowledge-base answer as events: 'delta' pieces, then 'done'. Also used by the
    voice assistant, which passes the English search words it already has."""
    has_document = bool(request.document_text.strip())

    # Questions without a document hold nothing personal: the same question gets the
    # same answer until the knowledge base changes.
    key = None if has_document else cache_key(
        "ask", role, request.topic, request.question.strip(), request.language,
        contact_line(), knowledge_index.version)
    cached = cache_get(key) if key else None
    if cached:
        yield {"type": "delta", "text": cached["answer"]}
        yield _platform_done(role, request, has_document, cached["answer"], cached["model"],
                             cached["platform_text"], cached["sources"])
        return

    # Search the knowledge base with the question (or the start of the document).
    query = request.question.strip() or request.document_text.strip()[:1500]
    if request.topic:
        query = f"{request.topic}: {query}"
    passages = retrieve_platform_passages(query, client, english_query)
    platform_text = format_passages(passages)

    # Build prompt
    prompt_parts = [
        "You are an assistant for the Making Information Understandable project "
        "(Blood Warriors NGO).\n",
        f"{language_instruction(request.language)}\n",
        f"The user is a **{role.title()}**.\n",
    ]

    if has_document:
        prompt_parts.append(
            "The user has uploaded a document AND is asking about platform information.\n\n"
            "INSTRUCTIONS:\n"
            "1. First, check if the document is related to the user's role and question.\n"
            "2. If related, combine information from BOTH sources.\n"
            "3. Label each piece of information with its source:\n"
            "   - Use '📄 From your document:' for document information\n"
            "   - Use '📚 From the platform:' for platform information (with [n] citations)\n"
            "4. If the document and platform information DISAGREE, point out the "
            "difference clearly and suggest confirming with a doctor or the NGO.\n"
            "5. If the document is NOT related, say so and answer from platform only, "
            "or ask the user to upload the right document.\n"
            "6. If the platform passages below do not cover the document or "
            "question, explain the document alone and clearly say that no related "
            "platform information was found.\n\n"
            + user_block("USER'S DOCUMENT", request.document_text) + "\n\n"
        )
    else:
        prompt_parts.append(
            "Answer using ONLY the platform passages below. "
            "Label answers with '📚 From the platform:'. If the passages do not "
            "answer the question, say clearly that the platform has no information "
            "on it yet, and suggest contacting Blood Warriors.\n\n"
        )

    prompt_parts.append(CITATION_RULES + "\n")
    prompt_parts.append(f"PLATFORM PASSAGES:\n{platform_text}\n\n")

    prompt_parts.append(USER_TEXT_RULE + "\n" + CONTACT_RULE + "\n\n")
    if request.question.strip():
        topic_line = f" (topic: {request.topic})" if request.topic else ""
        prompt_parts.append(user_block(f"USER'S QUESTION{topic_line}", request.question) + "\n\n")
    else:
        prompt_parts.append(
            "The user uploaded a document. Explain it in simple language "
            "and relate it to the platform information.\n\n"
        )

    prompt_parts.append(
        "Structure your response:\n"
        "## Answer\n"
        "A clear, simple answer using short sentences and bullet points.\n\n"
        "## What You Should Do Next\n"
        "Numbered list of concrete next steps.\n\n"
        "## Important Notice\n"
        "Include relevant disclaimers. For medical content: 'This is for "
        "understanding only, not medical advice.'\n"
        f"For blood donation or patient support: '{contact_line()}.'\n\n"
        "Rules:\n"
        "- Keep ALL facts: names, numbers, dates, amounts, conditions, warnings.\n"
        "- Do NOT invent facts, diagnose, or suggest medicines.\n"
        "- If you don't know, say 'I don't have enough information.'\n"
        "- Use simple words and explain difficult terms.\n"
        "- Keep names, numbers, dates and medical terms exactly correct "
        "when writing in another language.\n"
        "- For information that changes often (blood requests, donation camps, "
        "scheme deadlines), say 'Please contact Blood Warriors for the latest "
        "information.'"
    )

    chunks, model = stream_with_fallback(client, "".join(prompt_parts))
    parts = []
    for chunk in chunks:
        if chunk.text:
            parts.append(chunk.text)
            yield {"type": "delta", "text": chunk.text}
    answer = "".join(parts)
    if not answer:
        raise HTTPException(status_code=502, detail="Gemini returned an empty answer.")

    sources = cited_sources(answer, passages)
    if key:
        cache_put(key, {"answer": answer, "model": model, "platform_text": platform_text, "sources": sources})
    yield _platform_done(role, request, has_document, answer, model, platform_text, sources)


def _platform_done(role: str, request: PlatformAskRequest, has_document: bool, answer: str,
                   model: str, platform_text: str, sources: list[dict]) -> dict:
    # Create session for follow-up chat
    context_summary = f"Role: {role}. Topic: {request.topic or 'general'}."
    if has_document:
        context_summary += f"\nUser document:\n{request.document_text}"
    context_summary += f"\nPlatform passages used for the first answer:\n{platform_text}"

    session_id = create_session([
        {"role": "user", "content": context_summary},
        {"role": "user", "content": request.question or "Explain my document"},
        {"role": "assistant", "content": answer},
    ])
    session_roles[session_id] = role

    return {
        "type": "done",
        "status": "success",
        "answer": answer,
        "model": model,
        "session_id": session_id,
        "has_document": has_document,
        "role": role,
        "topic": request.topic,
        "sources": sources,
    }


# ---------------------------------------------------------------------------
# Voice agent (tap to talk)
# ---------------------------------------------------------------------------

# The agent never saves or sends anything: it can only move around the app,
# fill in forms, run read-only tools and answer. The page carries out the
# actions; anything not allowed for the role is dropped here before it gets there.

AGENT_ACTIONS_BY_ROLE = {
    "patient": {"navigate", "set_language", "explain", "ask", "follow_up",
                "add_calendar", "show_helpline", "triage"},
    "donor": {"navigate", "set_language", "explain", "ask", "follow_up",
              "add_calendar", "show_helpline", "eligibility", "donation_date", "filter_requests"},
    "coordinator": {"navigate", "set_language", "triage", "filter_records",
                    "filter_requests", "show_helpline"},
}

AGENT_SCREENS_BY_ROLE = {
    "patient": ["ask_explain", "result", "source", "care", "triage", "my_requests"],
    "donor": ["donor_home", "ask_explain", "result", "source", "eligibility", "calculator",
              "requests", "guide"],
    "coordinator": ["triage", "database", "requests"],
}

MAX_AGENT_AUDIO_BYTES = 6 * 1024 * 1024  # about 3 minutes of 16 kHz WAV


class AgentEligibility(BaseModel):
    age: str = Field(default="", description="'yes' if 18-65 years old, 'no' if not, '' if not said")
    weight: str = Field(default="", description="'yes' if at least 45 kg, 'no' if less, '' if not said")
    hb: str = Field(default="", description="'yes' if hemoglobin at least 12.5 g/dL, 'no' if lower, '' if not said")
    health: str = Field(default="", description="'yes' if healthy today (no fever, cold, infection), 'no' if unwell, '' if not said")
    interval: str = Field(default="", description="'yes' if last whole-blood donation was 90+ days ago (men) / 120+ days (women) or never, 'no' if more recent, '' if not said")
    recent_tattoo: str = Field(default="", description="'yes' if they GOT a tattoo or piercing within the last 12 months (this defers donation), 'no' if they have none or it was over 12 months ago, '' if not said")


class AgentAction(BaseModel):
    type: Literal["navigate", "set_language", "switch_role", "explain", "ask", "follow_up",
                  "add_calendar", "show_helpline", "eligibility", "donation_date",
                  "filter_requests", "triage", "filter_records"]
    screen: str = Field(default="", description="navigate: one of the screens allowed for the role")
    text: str = Field(default="", description="explain: notice text the user dictated ('' = use what is already entered); ask / follow_up: the question; triage: the blood request message")
    mode: str = Field(default="", description="explain: 'explain' (summary + checklist) or 'detail' (full write-up)")
    topic: str = Field(default="", description="ask, donor only: '', 'Blood Donation', 'Donor Eligibility', 'Donation Preparation' or 'Blood Donation Process'")
    language: str = Field(default="", description="set_language: en, hi or te; triage: action card language")
    role: str = Field(default="", description="switch_role: patient, donor or coordinator")
    # A fixed list: free text gets garbled ("B+" came back as "B setup")
    blood_group: Literal["any", "A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"] = Field(
        default="any", description="filter_requests / filter_records: the blood group, or 'any'")
    state: str = Field(default="", description="filter_requests: Indian state name, or ''")
    urgency: Literal["any", "Critical", "High", "Normal"] = Field(default="any", description="filter_records: urgency, or 'any'")
    city: str = Field(default="", description="filter_records: city or district, or ''")
    date: str = Field(default="", description="donation_date: last donation date as YYYY-MM-DD")
    gender: str = Field(default="", description="donation_date: 'male' or 'female'")
    index: int = Field(default=-1, description="add_calendar: number of the dated key point (0 = first)")
    answers: AgentEligibility = Field(default_factory=AgentEligibility)


class AgentTurn(BaseModel):
    transcript: str = Field(description="Exactly what the user said, in the script they used")
    reply: str = Field(description="What to say back: 1-3 short spoken sentences, no markdown, no lists")
    reply_language: str = Field(description="Language of the reply: en, hi or te")
    actions: list[AgentAction] = Field(description="App actions to carry out, in order; [] if none")
    english_query: str = Field(default="", description=(
        "Only when actions include ask: that question as short English search keywords (keep "
        "medical terms, scheme names and numbers); otherwise ''"))


AGENT_SCREEN_GUIDE = {
    "patient": (
        "ask_explain = enter or upload a hospital notice, explain it or ask a question; "
        "result = the explanation or answer with key points, dates and a checklist; "
        "source = the original notice text; care = feedback and volunteer helpline; "
        "triage = request blood: the user writes who needs blood, group, units, hospital, date and "
        "phone; the app checks it for missing details (they tap Send themselves); "
        "my_requests = the patient's own blood requests and how many donors have accepted each."
    ),
    "donor": (
        "donor_home = donor services; ask_explain = explain a donation notice or ask a question; "
        "result = the explanation or answer; source = the original text; "
        "eligibility = 6 yes/no questions on whether they can donate; "
        "calculator = next eligible donation date from the last donation date; "
        "requests = anonymous urgent blood requests filtered by blood group and state; "
        "guide = what to expect before, during and after donating. "
        "On requests, the donor taps 'I can donate' themselves to accept one."
    ),
    "coordinator": (
        "triage = paste a WhatsApp/SMS blood request, analyze it into fields, follow-up "
        "questions and a broadcast card; database = saved requests filtered by blood group, "
        "urgency and city, with the donors who accepted; requests = open requests the volunteer "
        "can accept as a donor themselves (they tap 'I can donate')."
    ),
}

AGENT_TOOL_GUIDE = (
    "Actions you can use (only the ones allowed for this role are carried out):\n"
    "- navigate(screen): open a screen.\n"
    "- set_language(language): switch the app to en, hi or te.\n"
    "- explain(mode, text): explain the notice on the Ask & Explain screen (or the text the user "
    "dictates). The app reads the summary aloud afterwards, so just say you are explaining it.\n"
    "- ask(text, topic): answer a general question from the Blood Warriors knowledge base (schemes, "
    "thalassemia care, donation rules...). ALWAYS use this for factual questions instead of "
    "answering from memory; the app reads the answer aloud with its sources.\n"
    "- follow_up(text): a question about the explanation or answer currently on screen.\n"
    "- add_calendar(index): download a calendar reminder for a dated key point of the explanation.\n"
    "- show_helpline(): show the Blood Warriors volunteer helpline.\n"
    "- eligibility(answers): fill in the donor eligibility questions the user has answered; "
    "ask about the ones still missing, one or two at a time.\n"
    "- donation_date(date, gender): work out the next eligible donation date.\n"
    "- filter_requests(blood_group, state): show anonymous urgent blood requests.\n"
    "- triage(text, language): analyze a blood request (a volunteer reading out a message, or a "
    "patient describing what they need). Analysis only: it is NOT saved or sent.\n"
    "- filter_records(blood_group, urgency, city): filter the saved request database.\n"
)


# Screen information and history sent with each turn are kept short: every extra
# character is read by Gemini on every turn.
AGENT_CONTEXT_CHARS = int(os.getenv("AGENT_CONTEXT_CHARS", "2000"))
AGENT_HISTORY_TURNS = 4
DONOR_TOPICS = {"Blood Donation", "Donor Eligibility", "Donation Preparation", "Blood Donation Process"}
VOICE_FAILED = "The assistant could not answer. Please try again."
# Sent back (status 415) when Gemini refuses the browser's compressed recording; the
# page then sends the same recording again as WAV.
UNSUPPORTED_AUDIO = "unsupported_audio"
# The finished "transcript" string at the start of the JSON the model is still writing
TRANSCRIPT_FIELD = re.compile(r'"transcript"\s*:\s*"((?:[^"\\]|\\.)*)"')


def _agent_system(role: str) -> str:
    """The fixed part of the voice assistant's instructions. It is the same for every turn
    of a role, so it goes in the system instruction, where Gemini can reuse it from its
    cache instead of reading it again each time."""
    allowed = ", ".join(sorted(AGENT_ACTIONS_BY_ROLE[role]))
    screens = ", ".join(AGENT_SCREENS_BY_ROLE[role])
    return "\n".join([
        "You are the voice assistant of Explain & Act, a Blood Warriors app for thalassemia "
        "patients, caregivers, blood donors and volunteers in India. The user talks to you by "
        "voice; you answer briefly and operate the app for them.",
        f"Current role: {role}.",
        f"Screens for this role: {AGENT_SCREEN_GUIDE[role]}",
        f"Allowed screen names: {screens}. Allowed actions: {allowed}.",
        AGENT_TOOL_GUIDE,
        "Rules:",
        "- Decide the user's language from how they SPEAK: Hindi or Telugu speech counts as "
        "hi / te even when mixed with English words (e.g. 'B positive', 'hospital'). Write the "
        "transcript in that language's own script (Devanagari / Telugu), never in Latin letters.",
        "- Reply in the language the user spoke (en, hi or te), and WRITE the reply in that "
        "language's own script (Hindi in Devanagari, Telugu in Telugu script); set reply_language "
        "to match. If it differs from the app language, also add set_language with that language.",
        "- Keep the reply to 1-3 short, friendly spoken sentences. No markdown, lists, emoji or "
        "citation numbers. Say numbers and dates plainly.",
        "- If you need more information to act (a date, blood group, which notice...), ask for "
        "it instead of guessing. Repeat important facts back, e.g. 'B positive, 2 units, right?'.",
        "- You can NEVER save, submit, send, share, broadcast, delete, call or accept a blood "
        "request for the user. If they ask, say they need to tap that button themselves; you can "
        "open the screen.",
        "- Do not diagnose, suggest medicines or doses, or advise on symptoms. For medicine, "
        "symptom or emergency questions, tell them to contact their doctor or the Blood Warriors "
        f"helpline ({BLOOD_WARRIORS_CONTACT['phone'] or 'number shown in the app'}) and use show_helpline. In an emergency, "
        "tell them to go to the hospital emergency department now.",
        "- Never read out patients' names or phone numbers from the app's data.",
        "- Questions about what is on screen: answer from SCREEN CONTEXT. General factual "
        "questions: use the ask action rather than answering yourself.",
        "- When you use ask, also fill english_query with that question as short English "
        "search keywords.",
        "- If the audio is silent or unclear, say you did not catch it and ask them to repeat; "
        "no actions.",
        "",
        f"- {CONTACT_RULE}",
        f"- {USER_TEXT_RULE}",
    ])


def _agent_prompt(language: str, screen: str, context: dict, history: list[dict], typed: str) -> str:
    """The part of the voice prompt that changes every turn."""
    lines = [
        f"App language: {language}. Current screen: {screen}.",
        "",
        user_block("SCREEN CONTEXT (JSON)", json.dumps(context, ensure_ascii=False)[:AGENT_CONTEXT_CHARS]),
    ]
    if history:
        lines += ["", user_block("CONVERSATION SO FAR", "\n".join(
            f"{'User' if h.get('role') == 'user' else 'Assistant'}: {str(h.get('text', ''))[:500]}"
            for h in history[-AGENT_HISTORY_TURNS:] if isinstance(h, dict)))]
    lines += ["", user_block("USER (typed)", typed) if typed else "The user's spoken message is in the attached audio."]
    return "\n".join(lines)


@app.post("/api/voice-agent")
async def voice_agent(
    audio: Optional[UploadFile] = File(None),
    text: str = Form(""),
    role: str = Form("patient"),
    language: str = Form("en"),
    screen: str = Form(""),
    context: str = Form("{}"),
    history: str = Form("[]"),
    stream: bool = Form(False),
):
    """One tap-to-talk turn: understand the user (audio or typed text), reply, and
    return the app actions to carry out. Nothing is saved or sent on the user's behalf.

    stream=true answers in NDJSON events: "transcript" as soon as the words are known,
    then "turn" (reply and actions). When the turn asks the knowledge base (an ask action),
    the server answers it right away in the same request: "answer_delta" pieces, then
    "answer" (with sources and a session for follow-up questions)."""
    role = role if role in AGENT_ACTIONS_BY_ROLE else "patient"
    language = language if language in LANGUAGE_INSTRUCTIONS else "en"
    try:
        context_data = json.loads(context or "{}")
        history_data = json.loads(history or "[]")
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid context.")
    if not isinstance(context_data, dict):
        context_data = {}
    if not isinstance(history_data, list):
        history_data = []

    contents: list = []
    typed = text.strip()[:2000]
    compressed_audio = False
    if audio is not None:
        data = await audio.read(MAX_AGENT_AUDIO_BYTES + 1)
        if len(data) > MAX_AGENT_AUDIO_BYTES:
            raise HTTPException(status_code=413, detail="That recording is too long. Please keep it short.")
        if data:
            # "audio/webm;codecs=opus" -> "audio/webm": Gemini wants the bare type
            mime_type = (audio.content_type or "audio/wav").split(";")[0].strip().lower() or "audio/wav"
            compressed_audio = mime_type not in ("audio/wav", "audio/x-wav", "audio/wave")
            contents.append(genai_types.Part.from_bytes(data=data, mime_type=mime_type))
    if not contents and not typed:
        raise HTTPException(status_code=400, detail="Say or type something first.")

    contents.insert(0, _agent_prompt(language, screen, context_data, history_data, typed))
    client = get_gemini_client()
    # A question about an attached document needs the document's text, which only the
    # page has: those are still answered by the page through /api/platform-ask.
    answer_here = stream and not context_data.get("attached_document")
    events = _voice_events(client, contents, role, language, typed, compressed_audio, answer_here)
    if stream:
        return ndjson_response(events, VOICE_FAILED)

    # Plain JSON (older pages): just the turn. The Gemini call blocks, so run it on a
    # worker thread (this endpoint is async to read the upload).
    def turn_only():
        try:
            for event in events:
                if event["type"] == "turn":
                    return {k: v for k, v in event.items() if k != "type"}
        except HTTPException:
            raise
        except Exception:
            logger.exception("Voice agent request failed")
        raise HTTPException(status_code=502, detail=VOICE_FAILED)

    return await run_in_threadpool(turn_only)


def _voice_events(client, contents: list, role: str, language: str, typed: str,
                  compressed_audio: bool, answer_here: bool):
    config = genai_types.GenerateContentConfig(
        system_instruction=_agent_system(role),
        response_mime_type="application/json",
        response_schema=AgentTurn,
    )
    try:
        # A small job (understand the request, pick actions): quick model, no thinking.
        chunks, model = stream_with_fallback(client, contents, config, fast=True)
        raw: list[str] = []
        transcript_sent = False
        for chunk in chunks:
            if not chunk.text:
                continue
            raw.append(chunk.text)
            if transcript_sent:
                continue
            # Show "You said …" as soon as the transcript is written, before the reply.
            found = TRANSCRIPT_FIELD.search("".join(raw))
            if found:
                transcript_sent = True
                try:
                    heard = json.loads(f'"{found.group(1)}"')
                except ValueError:
                    heard = ""
                if heard.strip():
                    yield {"type": "transcript", "text": heard}
        turn = AgentTurn.model_validate_json("".join(raw) or "{}")
    except genai_errors.APIError as exc:
        if exc.code == 400 and compressed_audio:
            logger.warning("Gemini refused the compressed recording (%s); the page will send WAV", exc)
            raise HTTPException(status_code=415, detail=UNSUPPORTED_AUDIO)
        raise

    allowed_actions = AGENT_ACTIONS_BY_ROLE[role]
    allowed_screens = set(AGENT_SCREENS_BY_ROLE[role])
    actions = []
    for action in turn.actions:
        if action.type not in allowed_actions:
            continue
        if action.type == "navigate" and action.screen not in allowed_screens:
            continue
        if action.type == "set_language" and action.language not in LANGUAGE_INSTRUCTIONS:
            continue
        if action.type == "switch_role" and action.role not in AGENT_ACTIONS_BY_ROLE:
            continue
        data = action.model_dump()
        for key in ("blood_group", "urgency"):
            if data[key] == "any":
                data[key] = ""
        actions.append(data)

    # Speaking another language switches the app to it; don't rely on the model to ask.
    reply_language = turn.reply_language if turn.reply_language in LANGUAGE_INSTRUCTIONS else language
    if reply_language != language and not any(a["type"] == "set_language" for a in actions):
        actions.insert(0, AgentAction(type="set_language", language=reply_language).model_dump())

    # The first knowledge-base question is answered here, without a second round trip
    # from the page (and with the English search words from this same call).
    ask = None
    if answer_here:
        ask = next((a for a in actions if a["type"] == "ask" and a["text"].strip()), None)
        if ask is not None:
            ask["server_answer"] = True

    yield {
        "type": "turn",
        "transcript": turn.transcript or typed,
        "reply": turn.reply,
        "reply_language": reply_language,
        "actions": actions,
        "model": model,
    }
    if ask is None:
        return

    ask_role = "donor" if role == "donor" else "patient"
    request = PlatformAskRequest(
        role=ask_role,
        topic=ask["topic"] if role == "donor" and ask["topic"] in DONOR_TOPICS else "",
        question=ask["text"].strip()[:4000],
        language=reply_language,
    )
    try:
        for event in platform_answer_events(client, ask_role, request, turn.english_query):
            if event["type"] == "delta":
                yield {"type": "answer_delta", "text": event["text"]}
            elif event["type"] == "done":
                yield {**event, "type": "answer", "question": request.question}
    except Exception as exc:  # noqa: BLE001 — the reply already went out; report the answer's failure
        yield {"type": "answer", "error": _error_event(exc, ASK_FAILED)["detail"]}


# ---------------------------------------------------------------------------
# Session cleanup (FR-27i, FR-27l)
# ---------------------------------------------------------------------------

@app.delete("/api/session/{session_id}")
def delete_session(session_id: str):
    """Delete a chat session and all associated data."""
    with _sessions_lock:
        _drop_session(session_id)
    return {"status": "deleted", "session_id": session_id}


# ---------------------------------------------------------------------------
# Blood Warriors - Blood Request & Action Card API (Hackathon 1 Deliverable)
# ---------------------------------------------------------------------------

# Full records (names and contacts) for the coordinator triage page. The plain
# GET /api/blood-requests above stays anonymous for the donor-facing UI.
@app.get("/api/blood-requests/records", dependencies=[Depends(require_volunteer)])
def list_blood_requests(
    limit: int = Query(50, ge=1, le=200),
    blood_group: Optional[str] = None,
    city: Optional[str] = None,
    urgency: Optional[str] = None,
    status: Optional[str] = None,
):
    """Full request records with contacts, donor alerts and status, newest first
    (volunteers only)."""
    requests = read_all_patient_requests(
        limit=200 if status else limit,
        blood_group=blood_group,
        city=city,
        urgency=urgency,
    )
    responses = read_responses()
    alerts = notifications.notifications_by_request()
    status_log = notifications.read_status_log()
    out = []
    for r in requests:
        rid = r["Request_ID"].upper()
        r["Accepted_Donors"] = [
            {"name": x["Donor_Name"], "phone": x["Phone"], "blood_group": x["Blood_Group"],
             "role": x["Responder_Role"], "note": x["Note"], "accepted_at": x["Accepted_At"]}
            for x in responses.get(rid, [])
        ]
        notes = alerts.get(rid, [])
        history = status_log.get(rid, [])
        r["Status"] = notifications.effective_status(history, notes, len(r["Accepted_Donors"]))
        r["Status_History"] = history
        r["Is_New"] = (not any(h["Updated_By"] != "system" for h in history)
                       and any(notifications.is_recent(h["Updated_At"]) for h in history[:1]))
        summary = whatsapp_summary(r)
        r["Notifications"] = {
            **notifications.counts(notes),
            "donors": [
                {"id": n["Notification_ID"], "name": n["Donor_Name"], "phone": n["Phone"],
                 "blood_group": n["Blood_Group"], "city": n["City"], "source": n["Source"],
                 "status": n["Status"], "note": n["Note"], "notified_at": n["Created_At"],
                 "responded_at": n["Responded_At"],
                 "eligible_hint": {"yes": True, "no": False}.get(n["Eligible_Hint"]),
                 "whatsapp": notifications.whatsapp_link(n["Phone"], summary)}
                for n in notes
            ],
        }
        if status and r["Status"].lower() != status.strip().lower():
            continue
        out.append(r)
        if len(out) >= limit:
            break
    return {
        "count": len(out),
        "requests": out,
    }


def whatsapp_summary(r: dict) -> str:
    """Message a volunteer can send a matched donor (no patient phone in it)."""
    parts = [f"Blood Warriors: {r.get('Blood_Group_Required', '')} {r.get('Component_Required', '') or 'blood'}"
             f" needed ({r.get('Units_Required', '?')} unit(s))",
             f"at {r.get('Hospital_Name', '')}, {r.get('City_District', '')}"]
    if r.get("Required_By_Date"):
        parts.append(f"by {r['Required_By_Date']}")
    return " ".join(p for p in parts if p).strip() + f". Request {r['Request_ID']}. Can you donate? Please reply."


class StatusUpdate(BaseModel):
    status: Literal["Open", "Fulfilled", "Closed"]
    note: str = Field(default="", max_length=300)


@app.post("/api/blood-requests/{request_id}/status", dependencies=[Depends(require_volunteer)])
def update_request_status(request_id: str, payload: StatusUpdate):
    """Blood Warriors marks a request fulfilled or closed (or reopens it)."""
    req = find_patient_request(request_id)
    if req is None:
        raise HTTPException(status_code=404, detail=f"Request {request_id} not found.")
    notifications.log_status(req["Request_ID"], payload.status, payload.note, by="volunteer")
    return {"request_id": req["Request_ID"], "status": status_of(req["Request_ID"])}


def status_of(request_id: str) -> str:
    """The request's status, counting "I can donate" replies from every path."""
    return notifications.request_status(request_id, len(read_responses().get(request_id.upper(), [])))


@app.post("/api/blood-requests/{request_id}/notify", dependencies=[Depends(require_volunteer)])
def renotify_request(request_id: str):
    """Alert matching donors again (only those not alerted yet), e.g. for older requests
    or donors who signed up after the request was made."""
    req = find_patient_request(request_id)
    if req is None:
        raise HTTPException(status_code=404, detail=f"Request {request_id} not found.")
    if notifications.is_closed(req["Request_ID"]):
        raise HTTPException(status_code=409, detail="This request is closed. Reopen it first.")
    result = notifications.dispatch_request(req)
    result["status"] = status_of(req["Request_ID"])
    return result


@app.get("/api/blood-requests/{request_id}", dependencies=[Depends(require_volunteer)])
def get_blood_request(request_id: str):
    """Full details for one request (volunteers only: it includes contacts)."""
    r = find_patient_request(request_id)
    if r is None:
        raise HTTPException(status_code=404, detail=f"Request {request_id} not found in database.")
    return {"request": r}


class ProcessTextBloodRequest(BaseModel):
    text: str = Field(..., max_length=20_000, description="Unstructured message or WhatsApp forward")
    preferred_language: str = Field("en", description="en, hi, or te")
    auto_save_if_complete: bool = Field(False)


PREVIEW_ID = "PREVIEW"  # the real Request_ID is only known once the request is saved


def fill_from_account(fields: BloodRequestFields, authorization: str) -> BloodRequestFields:
    """The page sends the login token only when the user ticks "use my account details".
    Their name and phone then fill an empty contact, and a patient's blood group an empty group."""
    user = optional_user(authorization) if optional_user and authorization else None
    if not user:
        return fields
    fields = fields.model_copy()
    if not fields.attendant_contact:
        fields.attendant_contact = user["phone"]
        fields.attendant_name = fields.attendant_name or user["name"]
    if user["role"] == "patient" and not fields.blood_group_required:
        fields.blood_group_required = user["blood_group"]
    return finalize_fields(fields)


def _save_and_card(extracted, validation, language: str, request: Request):
    """Save a complete request and rebuild its card with the real ID."""
    rate_limit(request, "save", SAVE_LIMIT_PER_HOUR)
    req_id = save_new_request(extracted)
    record_owner(req_id, current_user_or_none(request))
    notify_matching_donors(req_id)
    return req_id, generate_action_card(req_id, extracted, validation, language)


@app.post("/api/blood-requests/process-text", response_model=ProcessBloodRequestResponse,
          dependencies=[Depends(require_member)])
def process_blood_request_text(payload: ProcessTextBloodRequest, request: Request,
                               authorization: str = Header(default="")):
    """
    Process informal text/WhatsApp message:
    Extracts 5 core fields, detects missing/ambiguous info, generates follow-up questions,
    and returns localized Action Card in English, Hindi, or Telugu.
    """
    if not payload.text.strip():
        raise HTTPException(status_code=400, detail="Please provide a message to analyze.")

    get_gemini_client()  # 503 now if Gemini is not set up

    extracted = extract_blood_request_from_text(payload.text, quick_generate)
    extracted = fill_from_account(extracted, authorization)
    validation = validate_blood_request(extracted, payload.preferred_language)
    action_card = generate_action_card(PREVIEW_ID, extracted, validation, payload.preferred_language)

    saved = False
    assigned_id = None
    if payload.auto_save_if_complete and validation.is_complete:
        assigned_id, action_card = _save_and_card(extracted, validation, payload.preferred_language, request)
        saved = True

    return ProcessBloodRequestResponse(
        extracted_fields=extracted,
        validation=validation,
        action_card=action_card,
        saved_to_csv=saved,
        assigned_request_id=assigned_id,
    )


@app.post("/api/blood-requests/process-file", response_model=ProcessBloodRequestResponse,
          dependencies=[Depends(require_member)])
async def process_blood_request_file(
    request: Request,
    file: UploadFile = File(...),
    preferred_language: str = Form("en"),
    auto_save_if_complete: bool = Form(False),
    authorization: str = Header(default=""),
):
    """
    Process uploaded prescription slip or WhatsApp screenshot:
    Performs handwriting/multimodal OCR, extracts 5 core fields, detects missing fields,
    and returns localized Action Card.
    """
    content, extension, filename = await read_upload(file)
    get_gemini_client()  # 503 now if Gemini is not set up

    # Gemini and OCR block: keep them off the event loop.
    extracted = None
    text = ""
    if extension == ".pdf":
        text = await run_in_threadpool(pdf_embedded_text, content)
    if extension in IMAGE_MIME_TYPES or (extension == ".pdf" and not text):
        # A photo or scan: Gemini reads the fields straight from it, in one call
        # (no separate "transcribe, then extract" step).
        mime_type = IMAGE_MIME_TYPES.get(extension, "application/pdf")
        extracted = await run_in_threadpool(
            extract_blood_request_from_document, content, mime_type, careful_generate)
    if extracted is None:
        # Text files, PDFs with text, or Gemini could not read the file: text first, then fields.
        if not text:
            text, _method = await run_in_threadpool(extract_from_bytes, content, extension)
            text = text.strip()
        if not text:
            raise HTTPException(status_code=422, detail="No readable text or handwriting could be extracted from this document.")
        extracted = await run_in_threadpool(extract_blood_request_from_text, text, quick_generate)
    extracted = await run_in_threadpool(fill_from_account, extracted, authorization)
    validation = validate_blood_request(extracted, preferred_language)
    action_card = generate_action_card(PREVIEW_ID, extracted, validation, preferred_language)

    saved = False
    assigned_id = None
    if auto_save_if_complete and validation.is_complete:
        assigned_id, action_card = await run_in_threadpool(
            _save_and_card, extracted, validation, preferred_language, request)
        saved = True

    return ProcessBloodRequestResponse(
        extracted_fields=extracted,
        validation=validation,
        action_card=action_card,
        saved_to_csv=saved,
        assigned_request_id=assigned_id,
    )


class SaveRequestPayload(BaseModel):
    fields: BloodRequestFields


@app.post("/api/blood-requests/save", dependencies=[Depends(require_member)])
def save_blood_request(payload: SaveRequestPayload, request: Request):
    """Save a confirmed request. It must be complete: no made-up units, dates or groups."""
    rate_limit(request, "save", SAVE_LIMIT_PER_HOUR)
    fields = finalize_fields(payload.fields.model_copy())
    validation = validate_blood_request(fields)
    if not validation.is_complete:
        problems = validation.missing_fields + validation.ambiguous_fields
        raise HTTPException(status_code=422, detail="This request still needs: " + ", ".join(problems) + ".")
    try:
        req_id = save_new_request(fields)
    except Exception:
        logger.exception("Saving blood request failed")
        raise HTTPException(status_code=500, detail="Failed to save request to database.")
    record_owner(req_id, current_user_or_none(request))
    alert = notify_matching_donors(req_id) or {}
    return {
        "status": "success",
        "request_id": req_id,
        "message": f"Blood request saved successfully as {req_id}.",
        "notified_donors": alert.get("notified", 0),
        "city": fields.city_district,
        "blood_group": fields.blood_group_required,
    }


class CheckFieldsPayload(BaseModel):
    fields: BloodRequestFields
    preferred_language: str = Field("en", description="en, hi, or te")


@app.post("/api/blood-requests/check", response_model=ProcessBloodRequestResponse,
          dependencies=[Depends(require_member)])
def check_blood_request_fields(payload: CheckFieldsPayload):
    """Check a request again after the missing details were filled in the form
    (no Gemini call, nothing saved)."""
    fields = finalize_fields(payload.fields.model_copy())
    validation = validate_blood_request(fields, payload.preferred_language)
    return ProcessBloodRequestResponse(
        extracted_fields=fields,
        validation=validation,
        action_card=generate_action_card(PREVIEW_ID, fields, validation, payload.preferred_language),
    )


class ActionCardRequest(BaseModel):
    request_id: Optional[str] = None
    fields: Optional[BloodRequestFields] = None
    language: str = "en"


@app.post("/api/blood-requests/action-card", response_model=ActionCard,
          dependencies=[Depends(require_member)])
def create_action_card(payload: ActionCardRequest, request: Request):
    """Generate an Action Card in English, Hindi, or Telugu. Building it from a saved
    request ID reads its contacts, so that path is volunteers only."""
    fields = payload.fields
    req_id = payload.request_id or PREVIEW_ID

    if not fields and payload.request_id:
        require_volunteer(request)
        match = find_patient_request(payload.request_id)
        if match:
            fields = BloodRequestFields(
                patient_first_name=match.get("Patient_First_Name"),
                patient_last_name=match.get("Patient_Last_Name"),
                age=int_or(match.get("Age"), None),
                gender=match.get("Gender"),
                blood_group_required=match.get("Blood_Group_Required"),
                component_required=match.get("Component_Required"),
                units_required=int_or(match.get("Units_Required"), None),
                urgency_level=match.get("Urgency_Level"),
                diagnosis_reason=match.get("Diagnosis_Reason"),
                hospital_name=match.get("Hospital_Name"),
                state=match.get("State"),
                city_district=match.get("City_District"),
                pincode=match.get("Pincode"),
                attendant_name=match.get("Attendant_Name"),
                attendant_contact=match.get("Attendant_Contact"),
                required_by_date=match.get("Required_By_Date"),
            )

    if not fields:
        raise HTTPException(status_code=400, detail="Please provide request fields or a valid request_id.")

    validation = validate_blood_request(fields, payload.language)
    return generate_action_card(req_id, fields, validation, payload.language)


# ---------------------------------------------------------------------------
# WhatsApp bot (Twilio Sandbox). The conversation itself is in whatsapp_bot.py.
# ---------------------------------------------------------------------------

def bot_read_document(content: bytes, mime_type: str) -> str:
    if mime_type == "application/pdf":
        return extract_pdf_text(content)[0]
    return extract_image_text(content, mime_type or "image/jpeg")[0]


def bot_transcribe(audio: bytes, mime_type: str) -> str:
    response, _ = generate_with_fallback(get_gemini_client(), [
        genai_types.Part.from_bytes(data=audio, mime_type=mime_type),
        "Write down exactly what is said in this voice note, in the script of the language "
        "spoken (English, Hindi or Telugu). Write every number as digits (2, not two, do or "
        "రెండు; phone numbers as 10 digits) and blood groups as A+, B-, O+, AB+ and so on. "
        "Return only those words. If it is silent or unclear, return nothing.",
    ], fast=True)
    return (response.text or "").strip()


def bot_extract_fields(text: str):
    return extract_blood_request_from_text(text, quick_generate)


def bot_answer(text: str, language: str) -> str:
    """Explain a report or answer a question for someone with limited reading practice."""
    client = get_gemini_client()
    passages = retrieve_platform_passages(text[:1500], client)
    prompt = (
        "You are the Blood Warriors WhatsApp helper for people with limited reading practice.\n"
        f"{language_instruction(language)}\n"
        "Explain the message below in short, simple sentences, under 150 words. Keep every "
        "name, number and date exactly as written. Use plain text only, with no markdown "
        "and no citation numbers. Use only the message and the platform information. "
        "If something is unclear or not covered, say so. Do NOT diagnose, suggest medicines "
        f"or change doses.\n{CONTACT_RULE}\n{USER_TEXT_RULE}\n\n"
        f"PLATFORM INFORMATION:\n{format_passages(passages)}\n\n"
        + user_block("USER MESSAGE", text)
    )
    response, _ = generate_with_fallback(client, prompt)
    return (response.text or "").strip()


class ReportVisit(BaseModel):
    what: str = Field(description="Short name of the visit, e.g. 'Thalassemia OPD visit' or 'Blood transfusion'")
    date: str = Field(description="YYYY-MM-DD")
    time: str = Field("", description="24-hour HH:MM, or '' when the document gives no time")


class ReportVisits(BaseModel):
    visits: list[ReportVisit] = []


def bot_find_appointments(text: str, language: str) -> list[dict]:
    """Dated visits in a report (appointments, transfusions, tests) that the bot can offer to
    remind the person about. Only what the document states; nothing is guessed."""
    prompt = (
        f"Today is {date.today().isoformat()}. List the appointments, hospital or OPD visits, "
        "transfusions and tests in the document below that have a specific date today or later. "
        "Use only dates the document states; if a weekday is given without a date, work out its "
        "next date. Leave time empty when none is given. Write 'what' as a short phrase in "
        f"{ {'hi': 'Hindi', 'te': 'Telugu'}.get(language, 'English') }. Return no visits if there are none.\n"
        f"{USER_TEXT_RULE}\n\n" + user_block("DOCUMENT", text[:6000])
    )
    config = genai_types.GenerateContentConfig(response_mime_type="application/json", response_schema=ReportVisits)
    try:
        found = ReportVisits(**json.loads(quick_generate(prompt, config).text))
    except Exception as exc:  # noqa: BLE001 - no reminder offer is the safe fallback
        logger.warning("Could not read dates from a report: %s", str(exc)[:200])
        return []
    return [v.model_dump() for v in found.visits]


def bot_record_response(request_id: str, donor: dict) -> bool:
    req = find_patient_request(request_id)
    due = iso_date(req["Required_By_Date"]) if req else None
    if req is None or (due and due < date.today()) or notifications.is_closed(req["Request_ID"]):
        return False
    row, _ = record_request_response(
        req["Request_ID"], donor["name"], donor["phone"], donor["blood_group"], note="WhatsApp"
    )
    return row is not None


def bot_find_account(phone: str, role: str) -> Optional[dict]:
    """The website account registered with this WhatsApp number, if accounts are on."""
    if find_user_by_phone is None:
        return None
    try:
        return find_user_by_phone(phone, role)
    except Exception:
        logger.warning("Account lookup for the WhatsApp bot failed")
        return None


def bot_forget_responses(phone: str) -> None:
    """Someone deleted their details from the bot: drop the acceptances the bot recorded for them."""
    digits = re.sub(r"\D", "", phone)[-10:]
    if db.enabled():
        for rows in read_responses().values():
            for r in rows:
                if r["Note"] == "WhatsApp" and re.sub(r"\D", "", r["Phone"])[-10:] == digits:
                    db.query("DELETE FROM request_responses WHERE response_id = $1", [r["Response_ID"]])
        return
    with _responses_lock:
        if not REQUEST_RESPONSES_CSV.is_file():
            return
        with REQUEST_RESPONSES_CSV.open(encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        kept = [r for r in rows if not (r.get("Note") == "WhatsApp"
                                        and re.sub(r"\D", "", r.get("Phone") or "")[-10:] == digits)]
        if len(kept) == len(rows):
            return
        temp = REQUEST_RESPONSES_CSV.with_suffix(".tmp")
        with temp.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=RESPONSE_FIELDS, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(kept)
        temp.replace(REQUEST_RESPONSES_CSV)


_bot:Optional[whatsapp_bot.Bot] = None
_bot_lock = threading.Lock()


def get_whatsapp_bot() -> whatsapp_bot.Bot:
    global _bot
    with _bot_lock:
        if _bot is None:
            volunteers = os.getenv("WHATSAPP_VOLUNTEERS", "")
            if bridge_configured():
                send, fetch_media = whatsapp_bot.bridge_send, whatsapp_bot.bridge_fetch_media
            elif meta_configured():
                send, fetch_media = whatsapp_bot.meta_send, whatsapp_bot.meta_fetch_media
            else:
                sandbox_number = os.environ["TWILIO_WHATSAPP_FROM"]
                send = lambda to, text: whatsapp_bot.twilio_send(sandbox_number, to, text)
                fetch_media = whatsapp_bot.twilio_fetch_media
            _bot = whatsapp_bot.Bot(
                whatsapp_bot.BotServices(
                    send=send,
                    fetch_media=fetch_media,
                    read_document=bot_read_document,
                    transcribe=bot_transcribe,
                    extract_fields=bot_extract_fields,
                    answer=bot_answer,
                    find_appointments=bot_find_appointments,
                    record_response=bot_record_response,
                    forget_responses=bot_forget_responses,
                    find_account=bot_find_account,
                    find_profile=bot_profiles.find,
                    save_profile=bot_profiles.save,
                    delete_profiles=bot_profiles.delete,
                    on_saved=notify_matching_donors,
                    volunteers=tuple(v.strip() for v in volunteers.split(",") if v.strip()),
                    helpline=BLOOD_WARRIORS_CONTACT["phone"],
                ),
                whatsapp_bot.BotStore(DATA_DIR / "whatsapp_bot.json"),
            )
            threading.Thread(target=_run_bot_timers, args=(_bot,), daemon=True).start()
        return _bot


def meta_configured() -> bool:
    """Meta's WhatsApp Cloud API is used when its settings are in .env; otherwise Twilio."""
    return all(os.getenv(name) for name in ("META_WHATSAPP_TOKEN", "META_PHONE_NUMBER_ID", "META_APP_SECRET"))


def bridge_configured() -> bool:
    """The personal-number bridge is used when its settings are in .env; it wins over Meta and Twilio."""
    return all(os.getenv(name) for name in ("WHATSAPP_BRIDGE_URL", "WHATSAPP_BRIDGE_SECRET"))


def _run_bot_timers(bot: whatsapp_bot.Bot) -> None:
    while True:
        time.sleep(60)
        try:
            bot.tick()
        except Exception:
            logger.exception("WhatsApp timed follow-ups failed")


@app.post("/whatsapp", include_in_schema=False)
async def whatsapp_webhook(request: Request, background: BackgroundTasks):
    """Twilio calls this for each message. Reply at once: OCR outlasts Twilio's 15-second limit."""
    auth_token = os.getenv("TWILIO_AUTH_TOKEN", "")
    if not auth_token or not os.getenv("TWILIO_ACCOUNT_SID") or not os.getenv("TWILIO_WHATSAPP_FROM"):
        raise HTTPException(status_code=503, detail="WhatsApp is not configured. See backend/.env settings in the README.")

    form = {key: str(value) for key, value in (await request.form()).items()}
    scheme = request.headers.get("x-forwarded-proto", request.url.scheme)
    url = os.getenv("WHATSAPP_WEBHOOK_URL") or f"{scheme}://{request.headers.get('host')}{request.url.path}"
    if not whatsapp_bot.valid_twilio_signature(auth_token, url, form, request.headers.get("x-twilio-signature", "")):
        raise HTTPException(status_code=403, detail="This request did not come from Twilio.")

    background.add_task(
        get_whatsapp_bot().handle_message,
        form.get("From", ""), form.get("Body", ""), form.get("MediaUrl0", ""), form.get("MediaContentType0", ""),
        form.get("Latitude", ""), form.get("Longitude", ""), form.get("MessageSid", ""),
    )
    return Response("<Response/>", media_type="application/xml")


@app.get("/whatsapp/meta", include_in_schema=False)
def whatsapp_meta_verify(
    mode: str = Query("", alias="hub.mode"),
    token: str = Query("", alias="hub.verify_token"),
    challenge: str = Query("", alias="hub.challenge"),
):
    """Meta calls this once when the webhook is saved, to check it is really ours."""
    expected = os.getenv("META_VERIFY_TOKEN", "")
    if mode != "subscribe" or not expected or not secrets.compare_digest(token.encode(), expected.encode()):
        raise HTTPException(status_code=403, detail="Verify token does not match META_VERIFY_TOKEN.")
    return Response(challenge, media_type="text/plain")


@app.post("/whatsapp/meta", include_in_schema=False)
async def whatsapp_meta_webhook(request: Request, background: BackgroundTasks):
    """Meta calls this for each message. Reply at once: Meta retries if we take too long."""
    if not meta_configured():
        raise HTTPException(status_code=503, detail="Meta WhatsApp is not configured. See backend/.env settings in the README.")
    body = await request.body()
    if not whatsapp_bot.valid_meta_signature(os.environ["META_APP_SECRET"], body,
                                             request.headers.get("x-hub-signature-256", "")):
        raise HTTPException(status_code=403, detail="This request did not come from Meta.")
    try:
        payload = json.loads(body)
    except ValueError:
        raise HTTPException(status_code=400, detail="Expected JSON.")
    for m in whatsapp_bot.meta_messages(payload):
        background.add_task(get_whatsapp_bot().handle_message, m["sender"], m["text"], m["media_url"],
                            m["media_type"], m["latitude"], m["longitude"], m["message_id"])
    return {"status": "ok"}


class BridgeMessage(BaseModel):
    sender: str = Field(min_length=1, max_length=64)
    text: str = Field("", max_length=10000)
    media_id: str = Field("", max_length=64)
    media_type: str = Field("", max_length=100)
    latitude: str = Field("", max_length=32)
    longitude: str = Field("", max_length=32)
    message_id: str = Field("", max_length=200)


@app.post("/whatsapp/personal", include_in_schema=False)
def whatsapp_personal_webhook(message: BridgeMessage, background: BackgroundTasks,
                              x_bridge_secret: str = Header("")):
    """whatsapp-personal/bridge.js calls this for each message sent to the linked number."""
    if not bridge_configured():
        raise HTTPException(status_code=503, detail="The WhatsApp bridge is not configured. See whatsapp-personal/README.md.")
    if not secrets.compare_digest(x_bridge_secret.encode(), os.environ["WHATSAPP_BRIDGE_SECRET"].encode()):
        raise HTTPException(status_code=403, detail="This request did not come from the WhatsApp bridge.")
    if not re.fullmatch(r"whatsapp:\+\d{6,15}", message.sender):
        raise HTTPException(status_code=400, detail="sender must look like whatsapp:+919876543210.")
    media_url = ""
    if message.media_id:
        if not re.fullmatch(r"[A-Za-z0-9-]+", message.media_id):
            raise HTTPException(status_code=400, detail="Bad media_id.")
        media_url = f"{whatsapp_bot.bridge_url()}/media/{message.media_id}"
    background.add_task(get_whatsapp_bot().handle_message, message.sender, message.text, media_url,
                        message.media_type, message.latitude, message.longitude, message.message_id)
    return {"status": "ok"}


# ---------------------------------------------------------------------------
# WhatsApp demo (/whatsapp-demo): the same bot in a browser, without Twilio.
# Three demo phones (patient, donor, volunteer) share one bot, so a request can
# go from family to volunteer to donor on one screen. Gemini is still used for
# photos and answers; approved requests are saved like any other.
# ---------------------------------------------------------------------------

WHATSAPP_DEMO_UI = Path(__file__).resolve().parent.parent / "whatsapp-demo.html"
DEMO_PEOPLE = {
    "patient": "whatsapp:+919000000001",
    "donor": "whatsapp:+919000000002",
    "volunteer": "whatsapp:+919000000003",
}
DEMO_PERSON_OF = {number: person for person, number in DEMO_PEOPLE.items()}
MAX_DEMO_MESSAGES = 2000

_demo_lock = threading.Lock()
_demo: Optional[dict] = None  # {"bot", "messages", "media", "offset", "next_id"}


def _demo_add(person: str, sender: str, text: str = "", attachment: str = "") -> None:
    with _demo_lock:
        _demo["next_id"] += 1
        _demo["messages"].append({"id": _demo["next_id"], "person": person, "from": sender,
                                  "text": text, "attachment": attachment})
        del _demo["messages"][:-MAX_DEMO_MESSAGES]


def _demo_send(to: str, text: str) -> None:
    person = DEMO_PERSON_OF.get(to)
    if person:  # a real number can only come from a saved account; the demo never texts it
        for part in whatsapp_bot.split_message(text):
            _demo_add(person, "bot", part)


def _new_demo_bot() -> whatsapp_bot.Bot:
    store_path = DATA_DIR / "whatsapp_demo.json"
    store_path.unlink(missing_ok=True)  # every demo starts with an empty chat
    return whatsapp_bot.Bot(
        whatsapp_bot.BotServices(
            send=_demo_send,
            fetch_media=lambda url: _demo["media"][url],
            read_document=bot_read_document,
            transcribe=bot_transcribe,
            extract_fields=bot_extract_fields,
            answer=bot_answer,
            record_response=bot_record_response,
            forget_responses=bot_forget_responses,
            volunteers=(DEMO_PEOPLE["volunteer"],),
            helpline=BLOOD_WARRIORS_CONTACT["phone"],
            clock=lambda: time.time() + _demo["offset"],
        ),
        whatsapp_bot.BotStore(store_path),
    )


def get_demo() -> dict:
    global _demo
    with _demo_lock:
        if _demo is None:
            _demo = {"messages": [], "media": {}, "offset": 0.0, "next_id": 0}
            _demo["bot"] = _new_demo_bot()
            threading.Thread(target=_run_demo_timers, daemon=True).start()
        return _demo


def _run_demo_timers() -> None:
    while True:
        time.sleep(60)
        try:
            _demo["bot"].tick()
        except Exception:
            logger.exception("WhatsApp demo follow-ups failed")


@app.get("/whatsapp-demo", include_in_schema=False)
def whatsapp_demo_ui():
    if not WHATSAPP_DEMO_UI.is_file():
        raise HTTPException(status_code=404, detail="whatsapp-demo.html not found.")
    return FileResponse(WHATSAPP_DEMO_UI, media_type="text/html", headers={"Cache-Control": "no-cache"})


@app.get("/api/whatsapp-demo/messages", dependencies=[Depends(require_volunteer)], include_in_schema=False)
def whatsapp_demo_messages(since: int = 0):
    demo = get_demo()
    with _demo_lock:
        return {"messages": [m for m in demo["messages"] if m["id"] > since],
                "minutes_skipped": round(demo["offset"] / 60)}


@app.post("/api/whatsapp-demo/send", dependencies=[Depends(require_volunteer)], include_in_schema=False)
async def whatsapp_demo_send(
    person: str = Form(...),
    text: str = Form(""),
    latitude: str = Form(""),
    longitude: str = Form(""),
    file: Optional[UploadFile] = File(None),
):
    if person not in DEMO_PEOPLE:
        raise HTTPException(status_code=400, detail="Unknown demo person.")
    demo = get_demo()
    media_url = media_type = attachment = ""
    if file is not None and file.filename:
        content = await file.read()
        if len(content) > whatsapp_bot.MAX_MEDIA_BYTES:
            raise HTTPException(status_code=413, detail="Files over 10 MB cannot be sent on WhatsApp.")
        media_url, media_type, attachment = f"demo://{uuid.uuid4().hex}", file.content_type or "", file.filename
        demo["media"][media_url] = content
    if not (text.strip() or media_url or (latitude and longitude)):
        raise HTTPException(status_code=400, detail="Type a message, attach a file or share a location.")

    shown = text.strip() or ("📍 Location" if latitude and longitude else "")
    _demo_add(person, "me", shown, attachment)
    # OCR and Gemini calls block: keep them off the event loop
    await run_in_threadpool(demo["bot"].handle_message, DEMO_PEOPLE[person], text, media_url,
                            media_type, latitude, longitude, "")
    demo["media"].pop(media_url, None)
    return {"status": "ok"}


@app.post("/api/whatsapp-demo/skip", dependencies=[Depends(require_volunteer)], include_in_schema=False)
def whatsapp_demo_skip():
    """Move the demo clock 15 minutes on, so reminders and the next donor wave go out now."""
    demo = get_demo()
    demo["offset"] += whatsapp_bot.WAVE_SECONDS
    demo["bot"].tick()
    return {"minutes_skipped": round(demo["offset"] / 60)}


@app.post("/api/whatsapp-demo/reset", dependencies=[Depends(require_volunteer)], include_in_schema=False)
def whatsapp_demo_reset():
    demo = get_demo()
    with _demo_lock:
        demo.update(messages=[], media={}, offset=0.0)
    demo["bot"] = _new_demo_bot()
    return {"status": "reset"}
