"""
Hybrid retrieval over the knowledge index: BM25 keyword search + Gemini
embedding search, fused with Reciprocal Rank Fusion (optionally filtered by role;
the app searches everything).
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import threading
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

logger = logging.getLogger("uvicorn.error")

# Embedding votes count more than keyword votes in the fusion: they match meaning
# (paraphrases, Hindi/Telugu), while BM25 can be swayed by common words like "blood".
DENSE_WEIGHT = float(os.getenv("RAG_DENSE_WEIGHT", "2.0"))
# The best embedding matches are always kept, even if keyword search missed them.
DENSE_PINNED = int(os.getenv("RAG_DENSE_PINNED", "2"))
RRF_K = 60
# Passages less similar than this to the question are not used. Measured on this index:
# unrelated questions ("capital of France") top out around 0.54, real ones start near 0.67.
MIN_SIMILARITY = float(os.getenv("RAG_MIN_SIMILARITY", "0.58"))

# The question's embedding comes from Gemini over the network; it is fetched on one of
# these threads while the keyword search runs, instead of one after the other.
_embed_pool = ThreadPoolExecutor(max_workers=int(os.getenv("RAG_EMBED_THREADS", "8")),
                                 thread_name_prefix="rag-embed")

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

    @property
    def version(self) -> float | None:
        """Changes whenever the index is rebuilt (so cached answers can be told apart)."""
        self._maybe_reload()
        return self._stamp

    # -- search ------------------------------------------------------------

    def search(self, query: str, role: str | None = None, k: int = 6,
               per_doc: int = 2, candidates: int = 50,
               dense_weight: float | None = None, pinned: int | None = None,
               min_similarity: float | None = None, info: dict | None = None) -> list[Passage]:
        """info, when given, gets info["vector"] = whether the embedding search ran."""
        dense_weight = DENSE_WEIGHT if dense_weight is None else dense_weight
        pinned = DENSE_PINNED if pinned is None else pinned
        self._maybe_reload()
        if info is not None:
            info["vector"] = False
        if not self.chunks or not query.strip():
            return []

        allowed = np.array(
            [role is None or role in c["roles"] for c in self.chunks], dtype=bool
        )
        if not allowed.any():
            return []

        # Start the embedding request first; the keyword search runs meanwhile.
        pending_vector = (_embed_pool.submit(self.embed_query, query)
                          if self.embeddings is not None else None)

        # (ranking, weight) pairs for the fusion
        rankings: list[tuple[np.ndarray, float]] = []

        sparse = self.bm25.scores(tokenize(query))
        sparse[~allowed] = -1
        top_sparse = np.argsort(-sparse)[:candidates]
        top_sparse = top_sparse[sparse[top_sparse] > 0]
        rankings.append((top_sparse, 1.0))

        similarity = np.zeros(len(self.chunks), dtype=np.float32)
        top_dense = np.array([], dtype=int)
        have_vector = False  # embedding search ran (an all-zero similarity still counts)
        if pending_vector is not None:
            try:
                vector = pending_vector.result()
            except Exception:  # noqa: BLE001 — keyword search still answers
                logger.warning("Query embedding failed; using keyword search only")
                vector = None
            if vector is not None:
                have_vector = True
                q = np.asarray(vector, dtype=np.float32)
                q /= np.linalg.norm(q) or 1.0
                similarity = self.embeddings @ q
                dense = similarity.copy()
                dense[~(allowed & self.embedded)] = -2
                top_dense = np.argsort(-dense)[:candidates]
                top_dense = top_dense[dense[top_dense] > -2]
                rankings.append((top_dense, dense_weight))
                # While some passages are not embedded yet, let their keyword rank
                # stand in for the missing embedding vote so they aren't outranked
                # just for lacking a vector.
                if not self.embedded.all():
                    rankings.append((np.array(
                        [i for i in top_sparse if not self.embedded[i]], dtype=int
                    ), dense_weight))

        if info is not None:
            info["vector"] = have_vector

        # Weighted Reciprocal Rank Fusion.
        fused: dict[int, float] = defaultdict(float)
        for ranking, weight in rankings:
            for rank, idx in enumerate(ranking):
                fused[int(idx)] += weight / (RRF_K + rank)

        # Pick the passages: the top embedding matches first (so keyword search can't
        # push them out), then the best fused scores, at most `per_doc` per document.
        chosen: list[int] = []
        per_doc_count: Counter = Counter()
        # With embeddings, nothing below the similarity floor is used, so an unrelated
        # question gets no passages ("the platform has no information on this").
        # Keyword-only search (no embeddings) has no comparable score, so no floor.
        floor = MIN_SIMILARITY if (min_similarity is None) else min_similarity
        use_floor = have_vector

        def take(idx: int) -> None:
            doc = self.chunks[idx]["doc"]
            if idx in chosen or per_doc_count[doc] >= per_doc or len(chosen) >= k:
                return
            if use_floor and similarity[idx] < floor:
                return
            per_doc_count[doc] += 1
            chosen.append(idx)

        for idx in top_dense[:pinned]:
            take(int(idx))
        for idx, _ in sorted(fused.items(), key=lambda kv: -kv[1]):
            take(idx)
        # The candidate lists can run out when a few big documents fill them (the
        # per-document limit then skips most); keep going down the full rankings.
        if len(chosen) < k:
            backfill = similarity if have_vector else sparse
            for idx in np.argsort(-backfill):
                if len(chosen) >= k:
                    break
                if allowed[idx] and backfill[idx] > 0:
                    take(int(idx))
                    fused.setdefault(int(idx), 0.0)

        # Number the final six best-first, by fused score.
        chosen.sort(key=lambda i: -fused[i])
        results: list[Passage] = []
        for idx in chosen:
            chunk = self.chunks[idx]
            results.append(Passage(
                id=idx, doc=chunk["doc"], title=chunk["title"],
                source_name=chunk["source_name"], source_url=chunk["source_url"],
                page=chunk.get("page"), heading=chunk.get("heading", ""),
                text=chunk["text"], note=chunk.get("note", ""),
                score=fused[idx], similarity=float(similarity[idx]),
            ))
        return results
