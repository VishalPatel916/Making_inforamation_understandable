"""Gemini embeddings (multilingual, so Hindi/Telugu questions match English text)."""

from __future__ import annotations

import logging
import os
import time

from google import genai
from google.genai import errors as genai_errors
from google.genai import types

logger = logging.getLogger("uvicorn.error")

EMBED_MODEL = os.getenv("GEMINI_EMBED_MODEL", "gemini-embedding-001")
EMBED_DIMS = int(os.getenv("GEMINI_EMBED_DIMS", "768"))
BATCH_SIZE = int(os.getenv("GEMINI_EMBED_BATCH", "20"))
# Free-tier embedding quota is limited per minute; ingest paces itself under this.
TOKENS_PER_MIN = int(os.getenv("GEMINI_EMBED_TOKENS_PER_MIN", "25000"))


def estimate_tokens(text: str) -> int:
    return int(len(text.split()) * 1.5) + 8

_client: genai.Client | None = None


def get_client() -> genai.Client | None:
    global _client
    if _client is None:
        api_key = os.getenv("GEMINI_API_KEY") or os.getenv("AI_API_KEY")
        if not api_key:
            return None
        _client = genai.Client(api_key=api_key)
    return _client


def _embed_batch(client: genai.Client, texts: list[str], task: str, retries: int) -> list[list[float]]:
    delay = 5.0
    for attempt in range(retries + 1):
        try:
            result = client.models.embed_content(
                model=EMBED_MODEL,
                contents=texts,
                config=types.EmbedContentConfig(task_type=task, output_dimensionality=EMBED_DIMS),
            )
            return [e.values for e in result.embeddings]
        except genai_errors.APIError as exc:
            if exc.code not in (429, 500, 503, 504) or attempt == retries:
                raise
            if "PerDay" in str(exc):
                raise  # daily quota: waiting a minute won't help
            logger.warning("Embedding busy (%s); retrying in %.0fs", exc.code, delay)
            time.sleep(delay)
            delay = min(delay * 2, 60)
    return []


def embed_document_batch(texts: list[str]) -> list[list[float]]:
    """Embed up to BATCH_SIZE passages, retrying while the API is busy."""
    client = get_client()
    if client is None:
        raise RuntimeError("GEMINI_API_KEY is not set")
    return _embed_batch(client, [t[:6000] for t in texts], "RETRIEVAL_DOCUMENT", retries=6)


_paused_until = 0.0  # after a daily-quota error, skip query embeddings for a while


def embed_query(text: str) -> list[float] | None:
    """Embed a search query; returns None on failure so search falls back to keywords."""
    global _paused_until
    client = get_client()
    if client is None or time.time() < _paused_until:
        return None
    try:
        return _embed_batch(client, [text[:2000]], "RETRIEVAL_QUERY", retries=1)[0]
    except Exception as exc:  # noqa: BLE001 — retrieval must never break answering
        if "PerDay" in str(exc):
            _paused_until = time.time() + 1800
            logger.warning("Embedding daily quota reached; keyword search only for 30 min")
        else:
            logger.warning("Query embedding failed (%s); using keyword search only", exc)
        return None
