"""
Hybrid retrieval over the knowledge index: BM25 keyword search + Gemini
embedding search, fused with Reciprocal Rank Fusion and filtered by role.
"""

from __future__ import annotations

import json
import logging
import math
import re
import threading
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

logger = logging.getLogger("uvicorn.error")

STOPWORDS = set("""
a an and are as at be been but by can do does for from has have how i if in into is it its
me my no not of on or our so than that the their them then there these they this to was we
were what when where which who why will with you your
""".split())


def tokenize(text: str) -> list[str]:
    tokens = re.findall(r"[^\W_]+", text.lower())
    out = []
    for t in tokens:
        if t in STOPWORDS or len(t) < 2 and not t.isdigit():
            continue
        # Light plural folding so "transfusions" matches "transfusion".
        if len(t) > 4 and t.endswith("s") and not t.endswith("ss"):
            t = t[:-1]
        out.append(t)
    return out


class BM25:
    def __init__(self, docs: list[list[str]], k1: float = 1.4, b: float = 0.75):
        self.k1, self.b = k1, b
        self.n = len(docs)
        self.lengths = np.array([len(d) for d in docs], dtype=np.float32)
        self.avg = float(self.lengths.mean()) if self.n else 0.0
        self.postings: dict[str, list[tuple[int, int]]] = defaultdict(list)
        for i, doc in enumerate(docs):
            for term, tf in Counter(doc).items():
                self.postings[term].append((i, tf))

    def scores(self, query: list[str]) -> np.ndarray:
        scores = np.zeros(self.n, dtype=np.float32)
        for term in set(query):
            posting = self.postings.get(term)
            if not posting:
                continue
            idf = math.log(1 + (self.n - len(posting) + 0.5) / (len(posting) + 0.5))
            for i, tf in posting:
                norm = tf + self.k1 * (1 - self.b + self.b * self.lengths[i] / self.avg)
                scores[i] += idf * tf * (self.k1 + 1) / norm
        return scores


@dataclass
class Passage:
    id: int
    doc: str
    title: str
    source_name: str
    source_url: str
    page: int | None
    heading: str
    text: str
    note: str
    score: float          # fused RRF score
    similarity: float     # cosine similarity to the query (0 if no embeddings)

    def citation(self) -> dict:
        return {
            "title": self.title,
            "source_name": self.source_name,
            "url": self.source_url,
            "page": self.page,
        }


class KnowledgeIndex:
    """Loads knowledge/.index and reloads automatically when it is rebuilt."""

    def __init__(self, index_dir: Path, embed_query: Callable[[str], list[float] | None]):
        self.index_dir = index_dir
        self.embed_query = embed_query
        self._lock = threading.Lock()
        self._stamp: float | None = None
        self.chunks: list[dict] = []
        self.embeddings: np.ndarray | None = None
        self.embedded: np.ndarray | None = None  # which passages have a vector
        self.bm25: BM25 | None = None
        self.meta: dict = {}

    # -- loading -----------------------------------------------------------

    def _meta_path(self) -> Path:
        return self.index_dir / "meta.json"

    def _maybe_reload(self) -> None:
        meta_path = self._meta_path()
        if not meta_path.exists():
            return
        stamp = meta_path.stat().st_mtime
        if stamp == self._stamp:
            return
        with self._lock:
            if stamp == self._stamp:
                return
            meta = json.loads(meta_path.read_text())
            chunks = [json.loads(line) for line in (self.index_dir / "chunks.jsonl").read_text(encoding="utf-8").splitlines() if line]
            emb_path = self.index_dir / "embeddings.npy"
            embeddings = None
            embedded = None
            if emb_path.exists():
                embeddings = np.load(emb_path)
                mask_path = self.index_dir / "embedded_mask.npy"
                embedded = np.load(mask_path) if mask_path.exists() else np.ones(len(chunks), bool)
                if embeddings.shape[0] != len(chunks) or embedded.shape[0] != len(chunks):
                    logger.warning("Embedding count does not match chunks; using keyword search only")
                    embeddings = embedded = None
            bm25 = BM25([tokenize(c["title"] + " " + c["heading"] + " " + c["text"]) for c in chunks])
            self.chunks, self.embeddings, self.bm25, self.meta = chunks, embeddings, bm25, meta
            self.embedded = embedded
            self._stamp = stamp
            logger.info("Knowledge index loaded: %d passages from %d documents%s",
                        len(chunks), meta.get("documents", 0),
                        "" if embeddings is not None else " (keyword search only)")

    @property
    def ready(self) -> bool:
        self._maybe_reload()
        return bool(self.chunks)

    # -- search ------------------------------------------------------------

    def search(self, query: str, role: str | None = None, k: int = 6,
               per_doc: int = 2, candidates: int = 50) -> list[Passage]:
        self._maybe_reload()
        if not self.chunks or not query.strip():
            return []

        allowed = np.array(
            [role is None or role in c["roles"] for c in self.chunks], dtype=bool
        )
        if not allowed.any():
            return []

        rankings: list[np.ndarray] = []

        sparse = self.bm25.scores(tokenize(query))
        sparse[~allowed] = -1
        top_sparse = np.argsort(-sparse)[:candidates]
        rankings.append(top_sparse[sparse[top_sparse] > 0])

        similarity = np.zeros(len(self.chunks), dtype=np.float32)
        if self.embeddings is not None:
            vector = self.embed_query(query)
            if vector is not None:
                q = np.asarray(vector, dtype=np.float32)
                q /= np.linalg.norm(q) or 1.0
                similarity = self.embeddings @ q
                dense = similarity.copy()
                dense[~(allowed & self.embedded)] = -2
                top_dense = np.argsort(-dense)[:candidates]
                rankings.append(top_dense[dense[top_dense] > -2])
                # While some passages are not embedded yet, let their keyword rank
                # stand in for the missing embedding vote so they aren't outranked
                # just for lacking a vector.
                if not self.embedded.all():
                    rankings.append(np.array(
                        [i for i in rankings[0] if not self.embedded[i]], dtype=int
                    ))

        # Reciprocal Rank Fusion.
        fused: dict[int, float] = defaultdict(float)
        for ranking in rankings:
            for rank, idx in enumerate(ranking):
                fused[int(idx)] += 1.0 / (60 + rank)

        results: list[Passage] = []
        per_doc_count: Counter = Counter()
        for idx, score in sorted(fused.items(), key=lambda kv: -kv[1]):
            chunk = self.chunks[idx]
            if per_doc_count[chunk["doc"]] >= per_doc:
                continue
            per_doc_count[chunk["doc"]] += 1
            results.append(Passage(
                id=idx, doc=chunk["doc"], title=chunk["title"],
                source_name=chunk["source_name"], source_url=chunk["source_url"],
                page=chunk.get("page"), heading=chunk.get("heading", ""),
                text=chunk["text"], note=chunk.get("note", ""),
                score=score, similarity=float(similarity[idx]),
            ))
            if len(results) >= k:
                break
        return results
