import csv
import logging
import os
import sys
import time
import uuid
from datetime import date
from dotenv import load_dotenv
from google import genai
from google.genai import errors as genai_errors
from google.genai import types as genai_types

from typing import Optional
from pydantic import BaseModel, Field
from io import BytesIO
from pathlib import Path

import re

import pytesseract

from docx import Document
from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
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
        validate_blood_request,
        generate_action_card,
        get_next_request_id,
        read_all_patient_requests,
        append_patient_request,
    )
except ImportError:
    from blood_service import (
        BloodRequestFields,
        ValidationReport,
        ActionCard,
        ProcessBloodRequestResponse,
        extract_blood_request_from_text,
        validate_blood_request,
        generate_action_card,
        get_next_request_id,
        read_all_patient_requests,
        append_patient_request,
    )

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
BLOOD_WARRIORS_CONTACT = {
    "name": "Blood Warriors",
    "email": os.getenv("CONTACT_EMAIL", "contact@bloodwarriors.org"),
    "phone": os.getenv("CONTACT_PHONE", "+91-9876543210"),
    "website": os.getenv("CONTACT_WEBSITE", "https://bloodwarriors.org"),
    "description": (
        "Blood Warriors is an NGO working to coordinate blood donation "
        "and support patients in need."
    ),
}

app = FastAPI(
    title="Making Information Understandable API",
    description="Backend for simplifying complex information.",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:3001",
        "http://127.0.0.1:3001",
        "http://localhost:3002",
        "http://127.0.0.1:3002",
        "http://localhost:3003",
        "http://127.0.0.1:3003",
    ],
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:[0-9]+)?$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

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


def purge_expired_sessions() -> None:
    cutoff = time.time() - SESSION_TTL_SECONDS
    for session_id in [
        sid for sid, last in session_last_active.items() if last < cutoff
    ]:
        chat_sessions.pop(session_id, None)
        session_last_active.pop(session_id, None)
        session_roles.pop(session_id, None)


def create_session(history: list[dict[str, str]]) -> str:
    session_id = str(uuid.uuid4())
    chat_sessions[session_id] = history
    session_last_active[session_id] = time.time()
    return session_id


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def get_gemini_client():
    api_key = os.getenv("GEMINI_API_KEY") or os.getenv("AI_API_KEY")
    if not api_key:
        raise HTTPException(
            status_code=503,
            detail="Gemini is not configured. Add GEMINI_API_KEY to backend/.env.",
        )
    return genai.Client(api_key=api_key)


def get_model_names() -> list[str]:
    """The configured model first, then fallbacks used when it is overloaded."""
    primary = os.getenv("GEMINI_MODEL", "gemini-flash-latest")
    fallbacks = os.getenv(
        "GEMINI_FALLBACK_MODELS",
        "gemini-3-flash-preview,gemini-3.5-flash,gemini-flash-lite-latest,gemini-3.1-flash-lite",
    )
    names = [primary] + [m.strip() for m in fallbacks.split(",") if m.strip()]
    return list(dict.fromkeys(names))


def generate_with_fallback(client, contents: str, config=None):
    """
    Call Gemini, moving to the next model when one is temporarily unavailable
    (503 high demand, 429 rate limit, 404 retired model).
    Returns (response, model_name).
    """
    last_error: Exception | None = None

    for model in get_model_names():
        try:
            return (
                client.models.generate_content(
                    model=model, contents=contents, config=config
                ),
                model,
            )
        except genai_errors.APIError as exc:
            if exc.code not in (404, 429, 500, 503, 504):
                raise
            logger.warning("Gemini model %s unavailable (%s); trying next", model, exc.code)
            last_error = exc

    assert last_error is not None
    raise last_error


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

@app.get("/")
def home():
    return {
        "message": "Making Information Understandable API is running!"
    }


@app.get("/health")
def health_check():
    return {
        "status": "healthy",
        "service": "document-processing-backend",
    }


@app.get("/api/contact")
def get_contact():
    """Return the configurable Blood Warriors contact details (FR-27m)."""
    return BLOOD_WARRIORS_CONTACT


# The single-page "Explain & Act" UI is served from here, so it talks to the
# API on the same origin and needs no CORS setup.
EXPLAIN_AND_ACT_UI = Path(__file__).resolve().parent.parent / "explain-and-act.html"


@app.get("/app", include_in_schema=False)
def explain_and_act_ui():
    if not EXPLAIN_AND_ACT_UI.is_file():
        raise HTTPException(status_code=404, detail="explain-and-act.html not found.")
    return FileResponse(EXPLAIN_AND_ACT_UI, media_type="text/html")


# ---------------------------------------------------------------------------
# Text extraction
# ---------------------------------------------------------------------------

def extract_pdf_text(content: bytes) -> tuple[str, str]:
    """
    Extract embedded PDF text first.
    Use OCR when the PDF has no readable embedded text.
    """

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

        embedded_text = "\n\n".join(pages).strip()

        if embedded_text:
            return embedded_text, "pdf_text_extraction"

    except HTTPException:
        raise

    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail="Unable to read this PDF.",
        ) from exc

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
    # 1. Primary: Gemini Multimodal Vision for handwriting and doctor prescriptions
    # Free-tier quota is per model, so try every model before giving up.
    for candidate_model in get_model_names():
        try:
            client = get_gemini_client()
            response = client.models.generate_content(
                model=candidate_model,
                contents=[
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
            logger.warning("Gemini vision image OCR with %s failed: %s", candidate_model, str(exc)[:200])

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

        return text.strip(), method, filename

    finally:
        await file.close()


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

    try:
        response, model = generate_with_fallback(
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
                f"'For help, contact Blood Warriors: "
                f"Email: {BLOOD_WARRIORS_CONTACT['email']} | "
                f"Phone: {BLOOD_WARRIORS_CONTACT['phone']}'\n\n"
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
                "the latest information.'\n\n"
                f"DOCUMENT TEXT:\n{request.text}"
            ),
        )

        explanation = response.text

        if not explanation:
            raise HTTPException(
                status_code=502,
                detail="Gemini returned an empty explanation. Please try again.",
            )

        # Create a new session for follow-up chat
        session_id = create_session([
            {"role": "user", "content": f"Document text:\n{request.text}"},
            {"role": "assistant", "content": explanation},
        ])

        return {
            "status": "success",
            "explanation": explanation,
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
    summary: str = Field(description="2-4 short, plain sentences saying what the document means for the reader")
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
        "parentheses.\n\n"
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
        f"latest information (Phone: {BLOOD_WARRIORS_CONTACT['phone']}).\n\n"
        f"DOCUMENT TEXT:\n{request.text}"
    )

    try:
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

BLOOD_REQUESTS_CSV = Path(
    os.getenv(
        "BLOOD_REQUESTS_CSV",
        Path(__file__).resolve().parent.parent / "patient_side.csv",
    )
)

# Only these columns ever leave the server: patient names, attendant names and
# phone numbers stay private (donors contact Blood Warriors, not the family).
URGENCY_ORDER = {"Critical": 0, "High": 1, "Normal": 2}


@app.get("/api/blood-requests")
def blood_requests():
    """Anonymous open blood requests, most urgent and soonest first."""
    if not BLOOD_REQUESTS_CSV.is_file():
        raise HTTPException(status_code=503, detail="Blood request data is not available.")

    with BLOOD_REQUESTS_CSV.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))

    requests_out = [
        {
            "id": row["Request_ID"],
            "blood_group": row["Blood_Group_Required"],
            "component": row["Component_Required"],
            "units": int(row["Units_Required"] or 0),
            "urgency": row["Urgency_Level"],
            "hospital": row["Hospital_Name"],
            "city": row["City_District"],
            "state": row["State"],
            "required_by": row["Required_By_Date"],
        }
        for row in rows
    ]
    requests_out.sort(
        key=lambda r: (URGENCY_ORDER.get(r["urgency"], 3), r["required_by"])
    )
    return {"requests": requests_out}


# ---------------------------------------------------------------------------
# Follow-up chat endpoint (FR-17 to FR-21)
# ---------------------------------------------------------------------------

class ChatRequest(BaseModel):
    session_id: str = Field(..., description="Session ID from a previous explain or platform-ask call")
    message: str = Field(..., min_length=1, max_length=10_000)
    language: str = Field(default="en")


@app.post("/api/chat")
def chat_followup(request: ChatRequest):
    """Answer follow-up questions based on previous context."""

    purge_expired_sessions()
    history = chat_sessions.get(request.session_id)
    if not history:
        raise HTTPException(
            status_code=404,
            detail="Your session has ended. Please explain your document or ask your question again.",
        )
    session_last_active[request.session_id] = time.time()

    client = get_gemini_client()

    # Build conversation context
    context_parts = []
    for msg in history:
        role_label = "User" if msg["role"] == "user" else "Assistant"
        context_parts.append(f"{role_label}: {msg['content']}")

    conversation_context = "\n\n".join(context_parts)

    # Platform sessions search the knowledge base again for each new question.
    role = session_roles.get(request.session_id)
    passages = retrieve_platform_passages(request.message, role, client) if role else []
    platform_part = ""
    if role:
        platform_part = (
            "Citation numbers in earlier messages refer to earlier passages. For "
            "this answer, cite only the NEW PLATFORM PASSAGES below.\n"
            + CITATION_RULES
            + f"\nNEW PLATFORM PASSAGES:\n{format_passages(passages)}\n\n"
        )

    try:
        response, model = generate_with_fallback(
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
                "Do NOT diagnose, suggest medicines, or invent facts.\n\n"
                f"CONVERSATION:\n{conversation_context}\n\n"
                f"{platform_part}"
                f"NEW QUESTION: {request.message}"
            ),
        )

        answer = response.text

        if not answer:
            raise HTTPException(
                status_code=502,
                detail="Gemini returned an empty answer.",
            )

        # Update session history
        history.append({"role": "user", "content": request.message})
        history.append({"role": "assistant", "content": answer})

        return {
            "status": "success",
            "answer": answer,
            "model": model,
            "session_id": request.session_id,
            "sources": cited_sources(answer, passages),
        }

    except HTTPException:
        raise
    except Exception:
        logger.exception("Gemini request failed")
        raise HTTPException(
            status_code=502,
            detail="Could not generate an answer. Please try again.",
        )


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
        )
        return (response.text or "").strip()[:300]
    except Exception:
        logger.warning("Could not translate query for search; using original text")
        return ""


def retrieve_platform_passages(query: str, role: str, client=None) -> list[Passage]:
    # The documents are mostly English: add English terms for Hindi/Telugu questions.
    if client is not None and NON_ENGLISH_SCRIPT.search(query):
        english = english_search_terms(client, query)
        if english:
            query = f"{query}\n{english}"
    try:
        return knowledge_index.search(query, role=role, k=PASSAGES_PER_ANSWER)
    except Exception:
        logger.exception("Knowledge search failed")
        return []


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
    role: str = Field(..., description="'patient' or 'donor'")
    topic: str = Field(default="", description="Selected topic category")
    question: str = Field(default="", description="User's question")
    document_text: str = Field(default="", description="Text from uploaded document, if any")
    language: str = Field(default="en")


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

    has_document = bool(request.document_text.strip())

    # Search the knowledge base with the question (or the start of the document).
    query = request.question.strip() or request.document_text.strip()[:1500]
    if request.topic:
        query = f"{request.topic}: {query}"
    passages = retrieve_platform_passages(query, role, client)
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
            f"USER'S DOCUMENT:\n{request.document_text}\n\n"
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

    if request.question.strip():
        topic_line = f" (topic: {request.topic})" if request.topic else ""
        prompt_parts.append(f"USER'S QUESTION{topic_line}: {request.question}\n\n")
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
        f"For blood donation or patient support: 'Contact Blood Warriors: "
        f"Email: {BLOOD_WARRIORS_CONTACT['email']} | "
        f"Phone: {BLOOD_WARRIORS_CONTACT['phone']}'\n\n"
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

    try:
        response, model = generate_with_fallback(
            client,
            "".join(prompt_parts),
        )

        answer = response.text
        if not answer:
            raise HTTPException(status_code=502, detail="Gemini returned an empty answer.")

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
            "status": "success",
            "answer": answer,
            "model": model,
            "session_id": session_id,
            "has_document": has_document,
            "role": role,
            "topic": request.topic,
            "sources": cited_sources(answer, passages),
        }

    except HTTPException:
        raise
    except Exception:
        logger.exception("Gemini request failed")
        raise HTTPException(
            status_code=502,
            detail="Could not generate an answer. Please try again.",
        )


# ---------------------------------------------------------------------------
# Session cleanup (FR-27i, FR-27l)
# ---------------------------------------------------------------------------

@app.delete("/api/session/{session_id}")
def delete_session(session_id: str):
    """Delete a chat session and all associated data."""
    chat_sessions.pop(session_id, None)
    session_last_active.pop(session_id, None)
    session_roles.pop(session_id, None)
    return {"status": "deleted", "session_id": session_id}


# ---------------------------------------------------------------------------
# Blood Warriors - Blood Request & Action Card API (Hackathon 1 Deliverable)
# ---------------------------------------------------------------------------

# Full records (names and contacts) for the coordinator triage page. The plain
# GET /api/blood-requests above stays anonymous for the donor-facing UI.
@app.get("/api/blood-requests/records")
def list_blood_requests(
    limit: int = Query(50, ge=1, le=200),
    blood_group: Optional[str] = None,
    city: Optional[str] = None,
    urgency: Optional[str] = None,
):
    """List blood requests from patient_side.csv with optional filters."""
    requests = read_all_patient_requests(
        limit=limit,
        blood_group=blood_group,
        city=city,
        urgency=urgency,
    )
    return {
        "count": len(requests),
        "requests": requests,
    }


@app.get("/api/blood-requests/{request_id}")
def get_blood_request(request_id: str):
    """Retrieve details for a specific blood request ID."""
    all_reqs = read_all_patient_requests(limit=500)
    for r in all_reqs:
        if r.get("Request_ID", "").strip().upper() == request_id.strip().upper():
            return {"request": r}
    raise HTTPException(status_code=404, detail=f"Request {request_id} not found in database.")


class ProcessTextBloodRequest(BaseModel):
    text: str = Field(..., description="Unstructured message or WhatsApp forward")
    preferred_language: str = Field("en", description="en, hi, or te")
    auto_save_if_complete: bool = Field(False)


@app.post("/api/blood-requests/process-text", response_model=ProcessBloodRequestResponse)
def process_blood_request_text(payload: ProcessTextBloodRequest):
    """
    Process informal text/WhatsApp message:
    Extracts 5 core fields, detects missing/ambiguous info, generates follow-up questions,
    and returns localized Action Card in English, Hindi, or Telugu.
    """
    if not payload.text.strip():
        raise HTTPException(status_code=400, detail="Please provide a message to analyze.")

    client = get_gemini_client()

    extracted = extract_blood_request_from_text(payload.text, client, get_model_names())
    validation = validate_blood_request(extracted, payload.preferred_language)

    temp_id = get_next_request_id()
    action_card = generate_action_card(temp_id, extracted, validation, payload.preferred_language)

    saved = False
    assigned_id = None
    if payload.auto_save_if_complete and validation.is_complete:
        saved = append_patient_request(temp_id, extracted)
        if saved:
            assigned_id = temp_id

    return ProcessBloodRequestResponse(
        extracted_fields=extracted,
        validation=validation,
        action_card=action_card,
        saved_to_csv=saved,
        assigned_request_id=assigned_id,
    )


@app.post("/api/blood-requests/process-file", response_model=ProcessBloodRequestResponse)
async def process_blood_request_file(
    file: UploadFile = File(...),
    preferred_language: str = Form("en"),
    auto_save_if_complete: bool = Form(False),
):
    """
    Process uploaded prescription slip or WhatsApp screenshot:
    Performs handwriting/multimodal OCR, extracts 5 core fields, detects missing fields,
    and returns localized Action Card.
    """
    extracted_text, method, filename = await read_and_extract_file(file)
    if not extracted_text:
        raise HTTPException(status_code=422, detail="No readable text or handwriting could be extracted from this document.")

    client = get_gemini_client()

    extracted = extract_blood_request_from_text(extracted_text, client, get_model_names())
    validation = validate_blood_request(extracted, preferred_language)

    temp_id = get_next_request_id()
    action_card = generate_action_card(temp_id, extracted, validation, preferred_language)

    saved = False
    assigned_id = None
    if auto_save_if_complete and validation.is_complete:
        saved = append_patient_request(temp_id, extracted)
        if saved:
            assigned_id = temp_id

    return ProcessBloodRequestResponse(
        extracted_fields=extracted,
        validation=validation,
        action_card=action_card,
        saved_to_csv=saved,
        assigned_request_id=assigned_id,
    )


class SaveRequestPayload(BaseModel):
    fields: BloodRequestFields


@app.post("/api/blood-requests/save")
def save_blood_request(payload: SaveRequestPayload):
    """Explicitly save a confirmed request to patient_side.csv."""
    req_id = get_next_request_id()
    success = append_patient_request(req_id, payload.fields)
    if not success:
        raise HTTPException(status_code=500, detail="Failed to save request to database.")
    return {
        "status": "success",
        "request_id": req_id,
        "message": f"Blood request saved successfully as {req_id}."
    }


class ActionCardRequest(BaseModel):
    request_id: Optional[str] = None
    fields: Optional[BloodRequestFields] = None
    language: str = "en"


@app.post("/api/blood-requests/action-card", response_model=ActionCard)
def create_action_card(payload: ActionCardRequest):
    """Generate an Action Card in English, Hindi, or Telugu for any request."""
    fields = payload.fields
    req_id = payload.request_id or "REQ-PREVIEW"

    if not fields and payload.request_id:
        all_reqs = read_all_patient_requests(limit=500)
        match = next((r for r in all_reqs if r.get("Request_ID", "").strip().upper() == payload.request_id.strip().upper()), None)
        if match:
            fields = BloodRequestFields(
                patient_first_name=match.get("Patient_First_Name"),
                patient_last_name=match.get("Patient_Last_Name"),
                age=int(match["Age"]) if match.get("Age") and match["Age"].isdigit() else None,
                gender=match.get("Gender"),
                blood_group_required=match.get("Blood_Group_Required"),
                component_required=match.get("Component_Required"),
                units_required=int(match["Units_Required"]) if match.get("Units_Required") and match["Units_Required"].isdigit() else 1,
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
