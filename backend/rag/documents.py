"""
Knowledge documents: front matter, file conversion (PDF/DOCX/TXT -> Markdown)
and chunking into passages for retrieval.
"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

# ---------------------------------------------------------------------------
# Front matter
# ---------------------------------------------------------------------------

FRONT_MATTER = re.compile(r"\A---\n(.*?)\n---\n", re.S)


def parse_front_matter(text: str) -> tuple[dict, str]:
    """Parse the small YAML subset our knowledge files use."""
    match = FRONT_MATTER.match(text)
    if not match:
        return {}, text

    meta: dict = {}
    for line in match.group(1).splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        value = value.strip()
        if value.startswith("[") and value.endswith("]"):
            meta[key.strip()] = [v.strip().strip("\"'") for v in value[1:-1].split(",") if v.strip()]
        elif value.startswith('"'):
            try:
                meta[key.strip()] = json.loads(value)
            except json.JSONDecodeError:
                meta[key.strip()] = value.strip('"')
        else:
            meta[key.strip()] = value
    return meta, text[match.end():]


def render_front_matter(meta: dict) -> str:
    lines = ["---"]
    for key, value in meta.items():
        if value is None or value == "" or value == []:
            if key == "source_url":
                lines.append('source_url: ""')
            continue
        if isinstance(value, list):
            lines.append(f"{key}: [{', '.join(value)}]")
        elif isinstance(value, bool):
            lines.append(f"{key}: {'true' if value else 'false'}")
        elif key in ("source_url", "source_type", "area", "retrieved"):
            lines.append(f"{key}: {value}")
        else:
            lines.append(f"{key}: {json.dumps(value, ensure_ascii=False)}")
    lines.append("---")
    return "\n".join(lines) + "\n\n"


# ---------------------------------------------------------------------------
# Conversion
# ---------------------------------------------------------------------------

MIN_PAGE_WORDS = 25  # pages with fewer words in the text layer get OCR'd


def _ocr_page(pdf: Path, page: int, lang: str) -> str:
    with tempfile.TemporaryDirectory() as tmp:
        prefix = Path(tmp) / "p"
        subprocess.run(
            ["pdftoppm", "-r", "200", "-png", "-f", str(page), "-l", str(page), str(pdf), str(prefix)],
            check=True, capture_output=True, timeout=300,
        )
        images = sorted(Path(tmp).glob("p*.png"))
        if not images:
            return ""
        result = subprocess.run(
            ["tesseract", str(images[0]), "-", "-l", lang],
            capture_output=True, text=True, timeout=300,
        )
        return result.stdout


def pdf_pages(pdf: Path, ocr_lang: str = "eng+hin", workers: int = 8,
              log=print) -> tuple[list[str], int]:
    """Text of every page; pages without a usable text layer are OCR'd. Returns (pages, ocr_count)."""
    result = subprocess.run(
        ["pdftotext", "-enc", "UTF-8", str(pdf), "-"],
        capture_output=True, text=True, timeout=1800,
    )
    pages = result.stdout.split("\f")
    if pages and not pages[-1].strip():
        pages.pop()

    todo = [i for i, page in enumerate(pages) if len(page.split()) < MIN_PAGE_WORDS]
    if todo:
        log(f"  OCR {len(todo)} of {len(pages)} pages ({ocr_lang})...")
        with ThreadPoolExecutor(max_workers=workers) as pool:
            ocr_texts = list(pool.map(lambda i: _ocr_page(pdf, i + 1, ocr_lang), todo))
        for i, text in zip(todo, ocr_texts):
            if len(text.split()) > len(pages[i].split()):
                pages[i] = text
    return pages, len(todo)


def _clean_block(block: str) -> str:
    """Join hard-wrapped lines inside a paragraph."""
    out = ""
    for line in block.splitlines():
        line = re.sub(r"[ \t]+", " ", line).strip()
        if not line:
            continue
        if out.endswith("-") and line[:1].islower():
            out = out[:-1] + line
        elif out:
            out += " " + line
        else:
            out = line
    return out


def pages_to_markdown(pages: list[str]) -> str:
    parts = []
    for number, page in enumerate(pages, 1):
        blocks = [_clean_block(b) for b in re.split(r"\n\s*\n", page)]
        blocks = [b for b in blocks if b]
        if sum(len(b.split()) for b in blocks) < 5:
            continue
        parts.append(f"<!-- page {number} -->\n\n" + "\n\n".join(blocks))
    return "\n\n".join(parts)


def convert_file(path: Path, meta: dict, ocr_lang: str = "eng+hin", log=print) -> tuple[str, dict]:
    """Convert an uploaded file to Markdown body text. Returns (body, stats)."""
    suffix = path.suffix.lower()
    stats: dict = {}
    if suffix == ".pdf":
        pages, ocr_count = pdf_pages(path, ocr_lang, log=log)
        body = pages_to_markdown(pages)
        stats = {"pages": len(pages), "ocr_pages": ocr_count}
    elif suffix == ".docx":
        from docx import Document

        doc = Document(str(path))
        body = "\n\n".join(p.text.strip() for p in doc.paragraphs if p.text.strip())
    elif suffix in (".txt", ".md"):
        body = path.read_text(encoding="utf-8", errors="replace")
    else:
        raise ValueError(f"Unsupported file type: {path.name}")
    return body, stats


# ---------------------------------------------------------------------------
# Chunking
# ---------------------------------------------------------------------------

TARGET_WORDS = 220
MAX_WORDS = 360
OVERLAP_MAX_WORDS = 60


@dataclass
class Chunk:
    doc: str           # path relative to the knowledge folder
    title: str
    source_name: str
    source_url: str
    roles: list[str]
    area: str
    page: int | None
    heading: str
    text: str
    note: str = ""
    extra: dict = field(default_factory=dict)

    def embed_text(self) -> str:
        head = self.title + (f" — {self.heading}" if self.heading and self.heading != self.title else "")
        return f"{head}\n\n{self.text}"


# A "word" is letters, plus Devanagari / Telugu vowel signs, which Python's \w does not
# count as letters (so a clean Hindi sentence used to look like noise and was dropped).
WORD = re.compile(r"(?:[^\W\d_]|[ऀ-ॿఀ-౿]){2,}[.,;:!?)।]*")


def _looks_like_text(text: str) -> bool:
    """Drop OCR noise and number tables: most tokens should be real words."""
    tokens = text.split()
    if len(tokens) < 12:
        return False
    wordy = sum(1 for t in tokens if WORD.fullmatch(t))
    return wordy / len(tokens) >= 0.5


def _split_long(paragraph: str) -> list[str]:
    words = paragraph.split()
    if len(words) <= MAX_WORDS:
        return [paragraph]
    sentences = re.split(r"(?<=[.!?।])\s+", paragraph)
    pieces, current = [], []
    for sentence in sentences:
        if current and len(" ".join(current + [sentence]).split()) > TARGET_WORDS:
            pieces.append(" ".join(current))
            current = []
        current.append(sentence)
    if current:
        pieces.append(" ".join(current))
    # Sentences can still be huge (tables without punctuation): hard-split by words.
    out = []
    for piece in pieces:
        w = piece.split()
        for i in range(0, len(w), MAX_WORDS):
            out.append(" ".join(w[i:i + MAX_WORDS]))
    return out


def chunk_document(rel_path: str, text: str) -> list[Chunk]:
    meta, body = parse_front_matter(text)
    title = meta.get("title") or Path(rel_path).stem
    roles = meta.get("roles") or ["patient", "donor"]
    if isinstance(roles, str):
        roles = [roles]

    # Collect paragraphs with the page and heading they belong to.
    paragraphs: list[tuple[str, int | None, str]] = []
    page: int | None = None
    heading = ""
    for block in re.split(r"\n\s*\n", body):
        block = block.strip()
        if not block:
            continue
        marker = re.fullmatch(r"<!--\s*page\s+(\d+)\s*-->", block)
        if marker:
            page = int(marker.group(1))
            continue
        if block.startswith("#"):
            first, _, rest = block.partition("\n")
            heading = first.lstrip("#").strip()
            block = rest.strip()
            if not block:
                continue
        for piece in _split_long(re.sub(r"\s*\n\s*", " ", block)):
            paragraphs.append((piece, page, heading))

    small_doc = sum(len(p.split()) for p, _, _ in paragraphs) < 120
    chunks: list[Chunk] = []
    current: list[tuple[str, int | None, str]] = []
    # Big documents that are mostly about other topics (the disability gazette covers 21
    # disabilities) can list `passage_keywords`: only passages mentioning one are kept.
    keywords = meta.get("passage_keywords") or []
    if isinstance(keywords, str):
        keywords = [keywords]
    keywords = [k.lower() for k in keywords if k]

    def relevant(text_: str) -> bool:
        lowered = text_.lower()
        return not keywords or any(k in lowered for k in keywords)

    def flush():
        if not current:
            return
        text_ = "\n\n".join(p for p, _, _ in current)
        if (small_doc or _looks_like_text(text_)) and relevant(text_):
            chunks.append(Chunk(
                doc=rel_path, title=title,
                source_name=meta.get("source_name", ""),
                source_url=meta.get("source_url", ""),
                roles=roles, area=meta.get("area", "general"),
                page=current[0][1], heading=current[0][2], text=text_,
                note=meta.get("note", ""),
            ))

    for paragraph in paragraphs:
        words_now = sum(len(p.split()) for p, _, _ in current)
        if current and words_now + len(paragraph[0].split()) > MAX_WORDS:
            flush()
            last = current[-1]
            # Carry a short last paragraph into the next chunk for context.
            current = [last] if len(last[0].split()) <= OVERLAP_MAX_WORDS else []
        current.append(paragraph)
        if sum(len(p.split()) for p, _, _ in current) >= TARGET_WORDS:
            flush()
            last = current[-1]
            current = [last] if len(last[0].split()) <= OVERLAP_MAX_WORDS else []
    # Only flush the tail if it adds something beyond the overlap.
    if current and (not chunks or current[-1][0] not in chunks[-1].text or len(current) > 1):
        flush()
    return chunks
