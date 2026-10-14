import logging
import os
import time
import uuid
from dotenv import load_dotenv
from google import genai
from google.genai import types

from typing import Optional
from pydantic import BaseModel, Field
from io import BytesIO
from pathlib import Path

import pytesseract

from docx import Document
from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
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
    return genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(
            # Bound each attempt so a stalled request can't hang the worker,
            # and retry transient overload errors (the SDK does not retry at
            # all unless retry_options is set). 429 is excluded: free-tier
            # quotas are daily, so retrying only delays the model fallback.
            timeout=30_000,
            retry_options=types.HttpRetryOptions(
                attempts=3,
                initial_delay=1.0,
                max_delay=10.0,
                http_status_codes=[500, 502, 503, 504],
            ),
        ),
    )


def get_model_name() -> str:
    return os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite")


# Free-tier quota is per model, so falling back across models keeps OCR working
# after one model's daily limit is used up.
FALLBACK_MODELS = [
    "gemini-3.1-flash-lite",
    "gemini-flash-lite-latest",
    "gemini-3.5-flash",
    "gemini-3.8-flash",
]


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
        client = get_gemini_client()
        model = get_model_name()
        response = client.models.generate_content(
            model=model,
            contents=[
                types.Part.from_bytes(data=content, mime_type="application/pdf"),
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
    models_to_try = [get_model_name(), *FALLBACK_MODELS]
    seen = set()
    unique_models = [m for m in models_to_try if not (m in seen or seen.add(m))]

    for candidate_model in unique_models:
        try:
            client = get_gemini_client()
            response = client.models.generate_content(
                model=candidate_model,
                contents=[
                    types.Part.from_bytes(data=content, mime_type=mime_type),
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
    model = get_model_name()

    try:
        response = client.models.generate_content(
            model=model,
            contents=(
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
    model = get_model_name()

    # Build conversation context
    context_parts = []
    for msg in history:
        role_label = "User" if msg["role"] == "user" else "Assistant"
        context_parts.append(f"{role_label}: {msg['content']}")

    conversation_context = "\n\n".join(context_parts)

    try:
        response = client.models.generate_content(
            model=model,
            contents=(
                "You are a helpful assistant for the Making Information "
                "Understandable project (Blood Warriors NGO).\n\n"
                f"{language_instruction(request.language)}\n\n"
                "Below is the conversation so far. The user has a follow-up question.\n"
                "Answer based ONLY on the information from the original document "
                "or platform information already discussed. If you don't know, "
                "say 'I don't have enough information to answer that.'\n"
                "Keep answers simple, clear, and short.\n"
                "Do NOT diagnose, suggest medicines, or invent facts.\n\n"
                f"CONVERSATION:\n{conversation_context}\n\n"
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
# Platform question endpoint (FR-22 to FR-27l)
# ---------------------------------------------------------------------------

# Platform knowledge base — curated information for Patient and Donor roles
PLATFORM_KNOWLEDGE: dict[str, dict[str, str]] = {
    "patient": {
        "Healthcare Information": (
            "Healthcare information helps patients understand their conditions, treatments, "
            "and available support services. Key points:\n"
            "- Always follow your doctor's prescribed treatment plan\n"
            "- Keep all medical records organized and accessible\n"
            "- Ask your doctor to explain anything you don't understand\n"
            "- Regular check-ups help catch problems early\n"
            "- If you need blood or support, contact Blood Warriors"
        ),
        "Government Health Schemes": (
            "Several government schemes provide healthcare support:\n"
            "- Ayushman Bharat (PM-JAY): Free treatment up to ₹5 lakh/year for eligible families. "
            "Check eligibility at pmjay.gov.in or call 14555.\n"
            "- Janani Suraksha Yojana: Cash assistance for pregnant women for institutional delivery.\n"
            "- National Health Mission: Free essential drugs, diagnostics at public health facilities.\n"
            "- State-specific schemes vary by region — check with your local health department.\n"
            "Documents typically needed: Aadhaar card, ration card, income certificate, BPL card."
        ),
        "Understanding Medical Documents": (
            "Common medical documents explained:\n"
            "- Blood Test Report: Shows levels of different substances in your blood. "
            "Values outside the 'normal range' may need attention.\n"
            "- Prescription: Lists medicines, dosage (how much), frequency (how often), "
            "and duration (how long).\n"
            "- Discharge Summary: Given when you leave hospital. Contains diagnosis, "
            "treatment given, medicines to continue, and follow-up dates.\n"
            "- Diagnostic Reports (X-ray, CT, MRI): Imaging results with findings. "
            "The 'impression' or 'conclusion' section has the key finding.\n"
            "Always ask your doctor to explain results you don't understand."
        ),
        "Patient Support": (
            "Support services available for patients:\n"
            "- Blood Warriors NGO: Helps coordinate blood donation and patient support. "
            "Contact them for blood requests and donation camps.\n"
            "- Hospital social workers can help with paperwork and scheme applications.\n"
            "- Patient helplines: Call 104 for health information, 108 for ambulance.\n"
            "- Mental health support: iCall (9152987821), Vandrevala Foundation (1860-2662-345).\n"
            "- Support groups for specific conditions are available at most large hospitals."
        ),
    },
    "donor": {
        "Blood Donation": (
            "Blood donation is a life-saving act. Key facts:\n"
            "- One unit of blood can save up to 3 lives.\n"
            "- India needs about 5 crore (50 million) units of blood per year.\n"
            "- Donated blood is tested for infections before use.\n"
            "- Blood is separated into components: red cells, platelets, plasma.\n"
            "- Blood has a limited shelf life: red cells last 42 days, platelets 5 days.\n"
            "- Contact Blood Warriors to find donation camps or respond to blood requests."
        ),
        "Donor Eligibility": (
            "Who can donate blood:\n"
            "- Age: 18 to 65 years old\n"
            "- Weight: At least 45 kg (99 lbs)\n"
            "- Hemoglobin: At least 12.5 g/dL\n"
            "- Must be in good general health\n"
            "- Gap between donations: at least 3 months (12 weeks)\n\n"
            "You CANNOT donate if:\n"
            "- You have HIV, Hepatitis B or C\n"
            "- You are pregnant or breastfeeding\n"
            "- You had surgery in the last 6 months\n"
            "- You are on antibiotics or certain medications\n"
            "- You have a fever, cold, or infection right now\n"
            "- You consumed alcohol in the last 24 hours\n"
            "- You had a tattoo or piercing in the last 6 months\n"
            "When in doubt, the blood bank doctor will check your eligibility."
        ),
        "Donation Preparation": (
            "Before donating blood:\n"
            "- Eat a healthy meal 2-3 hours before donation\n"
            "- Drink plenty of water (at least 3-4 glasses)\n"
            "- Get a good night's sleep the night before\n"
            "- Carry a valid photo ID (Aadhaar, PAN, passport, etc.)\n"
            "- Wear a shirt with sleeves that can be rolled up\n"
            "- Do NOT skip meals before donating\n\n"
            "After donating blood:\n"
            "- Rest for 10-15 minutes at the donation center\n"
            "- Drink extra fluids for the next 24-48 hours\n"
            "- Avoid heavy lifting or exercise for 24 hours\n"
            "- Eat iron-rich foods: spinach, dates, jaggery, eggs, meat\n"
            "- If you feel dizzy, lie down and raise your feet\n"
            "- The body replaces the donated blood within 24-48 hours"
        ),
        "Blood Donation Process": (
            "Step-by-step blood donation process:\n"
            "1. Registration: Fill a form with your basic details and medical history.\n"
            "2. Health check: A doctor checks your temperature, blood pressure, pulse, "
            "weight, and hemoglobin level.\n"
            "3. If eligible, you move to the donation area.\n"
            "4. The actual donation takes only 8-10 minutes.\n"
            "5. About 350-450 mL (one unit) of blood is collected.\n"
            "6. After donation, rest for 10-15 minutes and have refreshments.\n"
            "7. You receive a donor card with your blood group and donation date.\n"
            "8. The blood is tested for infections and processed into components.\n\n"
            "The entire process from registration to leaving takes about 30-45 minutes.\n"
            "It is safe, hygienic, and all equipment is sterile and used only once."
        ),
    },
}


class PlatformAskRequest(BaseModel):
    role: str = Field(..., description="'patient' or 'donor'")
    topic: str = Field(default="", description="Selected topic category")
    question: str = Field(default="", description="User's question")
    document_text: str = Field(default="", description="Text from uploaded document, if any")
    language: str = Field(default="en")


@app.post("/api/platform-ask")
def platform_ask(request: PlatformAskRequest):
    """Answer questions using platform knowledge, optionally combined with uploaded document."""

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
    model = get_model_name()

    # Gather relevant platform knowledge
    role_knowledge = PLATFORM_KNOWLEDGE.get(role, {})
    relevant_sections = []

    if request.topic and request.topic in role_knowledge:
        relevant_sections.append(
            f"**{request.topic}**:\n{role_knowledge[request.topic]}"
        )
    else:
        # Include all knowledge for the role
        for topic_name, topic_content in role_knowledge.items():
            relevant_sections.append(
                f"**{topic_name}**:\n{topic_content}"
            )

    platform_text = "\n\n".join(relevant_sections)
    has_document = bool(request.document_text.strip())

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
            "   - Use '📚 From the platform:' for platform information\n"
            "4. If the document and platform information DISAGREE, point out the "
            "difference clearly and suggest confirming with a doctor or the NGO.\n"
            "5. If the document is NOT related, say so and answer from platform only, "
            "or ask the user to upload the right document.\n"
            "6. If the platform information below does not cover the document or "
            "question, explain the document alone and clearly say that no related "
            "platform information was found.\n\n"
            f"USER'S DOCUMENT:\n{request.document_text}\n\n"
        )
    else:
        prompt_parts.append(
            "Answer using ONLY the platform information below. "
            "Label answers with '📚 From the platform:'.\n\n"
        )

    prompt_parts.append(f"PLATFORM INFORMATION:\n{platform_text}\n\n")

    if request.question.strip():
        prompt_parts.append(f"USER'S QUESTION: {request.question}\n\n")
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
        response = client.models.generate_content(
            model=model,
            contents="".join(prompt_parts),
        )

        answer = response.text
        if not answer:
            raise HTTPException(status_code=502, detail="Gemini returned an empty answer.")

        # Create session for follow-up chat
        context_summary = f"Role: {role}. Topic: {request.topic or 'general'}."
        if has_document:
            context_summary += f"\nUser document:\n{request.document_text}"
        context_summary += f"\nPlatform info:\n{platform_text}"

        session_id = create_session([
            {"role": "user", "content": context_summary},
            {"role": "user", "content": request.question or "Explain my document"},
            {"role": "assistant", "content": answer},
        ])

        return {
            "status": "success",
            "answer": answer,
            "model": model,
            "session_id": session_id,
            "has_document": has_document,
            "role": role,
            "topic": request.topic,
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
    return {"status": "deleted", "session_id": session_id}


# ---------------------------------------------------------------------------
# Blood Warriors - Blood Request & Action Card API (Hackathon 1 Deliverable)
# ---------------------------------------------------------------------------

@app.get("/api/blood-requests")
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
    model = get_model_name()

    extracted = extract_blood_request_from_text(payload.text, client, model)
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
    model = get_model_name()

    extracted = extract_blood_request_from_text(extracted_text, client, model)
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