"""
Build the knowledge index.

    cd backend
    ./venv/bin/python -m rag.ingest              # convert new uploads, chunk, embed
    ./venv/bin/python -m rag.ingest --no-embed   # keyword search only (no API calls)
    ./venv/bin/python -m rag.ingest --force      # re-convert every upload (re-runs OCR)

Steps:
1. Convert files in knowledge/uploads/ (PDF, DOCX, TXT) into Markdown in
   knowledge/documents/, OCR-ing scanned pages. Unchanged files are skipped.
2. Split every Markdown file under knowledge/ into ~250-word passages.
3. Embed passages with Gemini (cached, so only new/changed passages cost API calls).
4. Write knowledge/.index/ — the running server picks it up automatically.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from collections import Counter
from datetime import date
from pathlib import Path

import numpy as np
from dotenv import load_dotenv

BACKEND = Path(__file__).resolve().parent.parent
KNOWLEDGE = BACKEND / "knowledge"
UPLOADS = KNOWLEDGE / "uploads"
DOCUMENTS = KNOWLEDGE / "documents"
INDEX = KNOWLEDGE / ".index"
SUPPORTED = {".pdf", ".docx", ".txt"}

load_dotenv(BACKEND / ".env")

from . import embeddings  # noqa: E402  (needs .env loaded first)
from .documents import (  # noqa: E402
    chunk_document,
    convert_file,
    parse_front_matter,
    render_front_matter,
)


def sha1_file(path: Path) -> str:
    h = hashlib.sha1()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", Path(name).stem.lower()).strip("-") or "document"


def convert_uploads(force: bool) -> None:
    DOCUMENTS.mkdir(parents=True, exist_ok=True)
    meta_path = UPLOADS / "metadata.json"
    all_meta = json.loads(meta_path.read_text()) if meta_path.exists() else {}

    produced: set[str] = set()
    for path in sorted(UPLOADS.glob("*")):
        if path.suffix.lower() not in SUPPORTED:
            continue
        info = all_meta.get(path.name, {})
        slug = info.get("slug") or slugify(path.name)
        target = DOCUMENTS / f"{slug}.md"
        produced.add(target.name)
        checksum = sha1_file(path)

        front = {
            "title": info.get("title") or Path(path.name).stem,
            "source_name": info.get("source_name", "Uploaded document"),
            "source_url": info.get("source_url", ""),
            "source_type": path.suffix.lower().lstrip("."),
            "roles": info.get("roles", ["patient", "donor"]),
            "area": info.get("area", "general"),
            "retrieved": str(date.today()),
            "note": info.get("note", ""),
            "generated_from": f"uploads/{path.name}",
            "source_checksum": checksum,
        }

        if target.exists() and not force:
            old_meta, body = parse_front_matter(target.read_text(encoding="utf-8"))
            if old_meta.get("source_checksum") == checksum:
                # Same file: only refresh the metadata, keep the converted text.
                front["retrieved"] = old_meta.get("retrieved", front["retrieved"])
                # Swap in the (possibly new) title; render_front_matter adds the blank line.
                body = re.sub(
                    r"\A# [^\n]*\n", lambda _: f"# {front['title']}\n", body.lstrip("\n"), count=1
                )
                new_text = render_front_matter(front) + body
                if new_text != target.read_text(encoding="utf-8"):
                    target.write_text(new_text, encoding="utf-8")
                    print(f"metadata updated: {target.name}")
                continue

        print(f"converting {path.name} ...")
        started = time.time()
        body, stats = convert_file(path, info, info.get("ocr_lang", "eng+hin"))
        target.write_text(
            render_front_matter(front) + f"# {front['title']}\n\n{body}\n", encoding="utf-8"
        )
        print(f"  -> documents/{target.name}: {len(body.split())} words {stats} in {time.time() - started:.0f}s")

    # Remove conversions whose upload was deleted.
    for old in DOCUMENTS.glob("*.md"):
        meta, _ = parse_front_matter(old.read_text(encoding="utf-8"))
        if meta.get("generated_from") and old.name not in produced:
            old.unlink()
            print(f"removed {old.name} (upload deleted)")


def knowledge_files() -> list[Path]:
    files = []
    for path in sorted(KNOWLEDGE.rglob("*.md")):
        rel = path.relative_to(KNOWLEDGE)
        if rel.parts[0] in (".index", "uploads") or path.name.lower() == "readme.md":
            continue
        files.append(path)
    return files


def build_index(embed: bool) -> None:
    INDEX.mkdir(parents=True, exist_ok=True)
    chunks = []
    files = knowledge_files()
    for path in files:
        rel = str(path.relative_to(KNOWLEDGE))
        doc_chunks = chunk_document(rel, path.read_text(encoding="utf-8"))
        chunks.extend(doc_chunks)
    print(f"{len(chunks)} passages from {len(files)} documents")

    # Embeddings: cached vectors are always used; new ones are fetched unless --no-embed.
    vectors = None
    mask = None
    if True:
        cache_keys_path, cache_vecs_path = INDEX / "embed_cache_keys.json", INDEX / "embed_cache.npy"
        cache: dict[str, np.ndarray] = {}
        if cache_keys_path.exists() and cache_vecs_path.exists():
            keys = json.loads(cache_keys_path.read_text())
            vecs = np.load(cache_vecs_path)
            if len(keys) == len(vecs):
                cache = dict(zip(keys, vecs))

        prefix = f"{embeddings.EMBED_MODEL}:{embeddings.EMBED_DIMS}:"
        keys = [hashlib.sha1((prefix + c.embed_text()).encode()).hexdigest() for c in chunks]
        missing = [i for i, key in enumerate(keys) if key not in cache]
        # Smaller documents first: the free tier allows ~1000 passages a day, so short,
        # high-value pages get embedded before the 400-page guideline books.
        doc_size = Counter(c.doc for c in chunks)
        missing.sort(key=lambda i: (doc_size[chunks[i].doc], i))
        if not embed:
            missing = []
        print(f"embedding {len(missing)} new passages ({sum(k in cache for k in keys)} cached)")
        def save_cache():
            cache_keys = list(cache)
            np.save(cache_vecs_path, np.stack([cache[k] for k in cache_keys]))
            cache_keys_path.write_text(json.dumps(cache_keys))

        sent: list[tuple[float, int]] = []  # (time, tokens) in the last minute
        try:
            for start in range(0, len(missing), embeddings.BATCH_SIZE):
                batch = missing[start:start + embeddings.BATCH_SIZE]
                texts = [chunks[i].embed_text() for i in batch]

                # Stay under the per-minute token quota.
                tokens = sum(embeddings.estimate_tokens(t) for t in texts)
                while True:
                    now = time.time()
                    sent = [(t, n) for t, n in sent if now - t < 60]
                    if not sent or sum(n for _, n in sent) + tokens <= embeddings.TOKENS_PER_MIN:
                        break
                    time.sleep(max(0.5, 60 - (now - sent[0][0])))
                sent.append((time.time(), tokens))

                vecs = embeddings.embed_document_batch(texts)
                for i, vec in zip(batch, vecs):
                    cache[keys[i]] = np.asarray(vec, dtype=np.float32)
                save_cache()  # keep progress if a later batch fails
                print(f"  embedded {min(start + len(batch), len(missing))}/{len(missing)}")
        except Exception as exc:  # noqa: BLE001
            print(f"Embedding stopped: {exc}\nRe-run to continue; finished passages are cached.", file=sys.stderr)

        mask = np.array([key in cache for key in keys], dtype=bool)
        if mask.any():
            # Passages without a vector yet get zeros and are left to keyword search.
            dims = len(next(iter(cache.values())))
            vectors = np.stack([cache.get(key, np.zeros(dims, np.float32)) for key in keys]).astype(np.float32)
            vectors /= np.linalg.norm(vectors, axis=1, keepdims=True).clip(min=1e-9)
            if not mask.all():
                print(f"{int((~mask).sum())} passages not embedded yet (keyword search only for those). "
                      "Re-run ingest later to finish.")

    with (INDEX / "chunks.jsonl").open("w", encoding="utf-8") as f:
        for c in chunks:
            f.write(json.dumps({
                "doc": c.doc, "title": c.title, "source_name": c.source_name,
                "source_url": c.source_url, "roles": c.roles, "area": c.area,
                "page": c.page, "heading": c.heading, "text": c.text, "note": c.note,
            }, ensure_ascii=False) + "\n")

    emb_path, mask_path = INDEX / "embeddings.npy", INDEX / "embedded_mask.npy"
    if vectors is not None:
        np.save(emb_path, vectors)
        np.save(mask_path, mask)
    else:
        emb_path.unlink(missing_ok=True)
        mask_path.unlink(missing_ok=True)

    # Written last: the server reloads when this file changes.
    (INDEX / "meta.json").write_text(json.dumps({
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "documents": len(files),
        "passages": len(chunks),
        "embedding_model": embeddings.EMBED_MODEL if vectors is not None else None,
        "embedding_dims": embeddings.EMBED_DIMS if vectors is not None else None,
        "embedded_passages": int(mask.sum()) if vectors is not None else 0,
    }, indent=2))
    print("index written to knowledge/.index/" + ("" if vectors is not None else " (keyword search only)"))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--no-embed", action="store_true", help="no embedding API calls (uses cached vectors only)")
    parser.add_argument("--force", action="store_true", help="re-convert all uploads, including OCR")
    args = parser.parse_args()

    if UPLOADS.exists():
        convert_uploads(args.force)
    build_index(embed=not args.no_embed)


if __name__ == "__main__":
    main()
