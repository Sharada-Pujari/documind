"""Retrievers: given a question, return the most relevant chunks of the user's documents.

Two first-stage retrievers share one result type so they can be compared, evaluated and (in
Phase 5) fused:

* ``SemanticRetriever``  embeds the question and asks Qdrant for the nearest chunk vectors.
* ``KeywordRetriever``   scores chunks with BM25 over the user's own corpus.

Both take ``owner_id`` as a mandatory argument and apply it *before* ranking (inside the
Qdrant filter / when building the BM25 corpus), never as a post-filter.

Scores are only comparable *within* one retriever: cosine similarity lies in [-1, 1],
BM25 is unbounded. That is why Phase 5 fuses by rank (RRF) instead of by score.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from sqlalchemy.orm import Session

from app.services.bm25_service import KeywordSearcher
from app.services.embedding_service import Embedder
from app.services.vector_store_service import SearchHit, VectorStore


@dataclass(frozen=True)
class RetrievedChunk:
    chunk_id: str
    document_id: str
    document_name: str
    chunk_index: int
    page_start: int
    page_end: int
    section: str | None
    page_basis: str | None
    text: str
    score: float  # meaning depends on `retriever` (cosine, BM25, RRF or cross-encoder logit)
    rank: int  # 1 = best, within the list this chunk was returned in
    retriever: str  # "semantic" | "keyword" | "hybrid"
    # Provenance, filled in by hybrid retrieval ("why is this chunk here?"):
    dense_rank: int | None = None  # position in the semantic candidate list, if present there
    keyword_rank: int | None = None  # position in the BM25 candidate list, if present there
    fused_score: float | None = None  # Reciprocal Rank Fusion score
    rerank_score: float | None = None  # cross-encoder relevance (higher = more relevant)


class Retriever(Protocol):
    name: str

    def retrieve(
        self,
        db: Session,
        owner_id: uuid.UUID,
        query: str,
        limit: int,
        document_ids: Sequence[uuid.UUID] | None = None,
        timings: dict[str, float] | None = None,
    ) -> list[RetrievedChunk]:
        """``timings``, if given, is filled with per-stage milliseconds (e.g. ``embed_ms``)."""
        ...


def _from_hit(hit: SearchHit, rank: int, retriever: str) -> RetrievedChunk:
    p = hit.payload
    return RetrievedChunk(
        chunk_id=p.get("chunk_id", hit.chunk_id),
        document_id=p["document_id"],
        document_name=p["document_name"],
        chunk_index=p["chunk_index"],
        page_start=p["page_start"],
        page_end=p["page_end"],
        section=p.get("section"),
        page_basis=p.get("page_basis"),
        text=p["text"],
        score=hit.score,
        rank=rank,
        retriever=retriever,
        dense_rank=rank,
    )


class SemanticRetriever:
    name = "semantic"

    def __init__(self, embedder: Embedder, vector_store: VectorStore) -> None:
        self._embedder = embedder
        self._store = vector_store

    def retrieve(
        self,
        db: Session,  # unused: vectors and payloads live in Qdrant. Kept for a uniform interface.
        owner_id: uuid.UUID,
        query: str,
        limit: int,
        document_ids: Sequence[uuid.UUID] | None = None,
        timings: dict[str, float] | None = None,
    ) -> list[RetrievedChunk]:
        if document_ids is not None and len(document_ids) == 0:
            return []  # nothing selected: skip the (relatively slow) embedding call too
        t0 = time.perf_counter()
        vector = self._embedder.embed_query(query)
        t1 = time.perf_counter()
        hits = self._store.search(vector, owner_id, limit, document_ids)
        t2 = time.perf_counter()
        if timings is not None:
            timings["embed_ms"] = round((t1 - t0) * 1000, 2)
            timings["vector_search_ms"] = round((t2 - t1) * 1000, 2)
        return [_from_hit(hit, rank, self.name) for rank, hit in enumerate(hits, start=1)]


class KeywordRetriever:
    name = "keyword"

    def __init__(self, searcher: KeywordSearcher) -> None:
        self._searcher = searcher

    def retrieve(
        self,
        db: Session,
        owner_id: uuid.UUID,
        query: str,
        limit: int,
        document_ids: Sequence[uuid.UUID] | None = None,
        timings: dict[str, float] | None = None,
    ) -> list[RetrievedChunk]:
        t0 = time.perf_counter()
        hits = self._searcher.search(db, owner_id, query, limit, document_ids)
        if timings is not None:
            timings["keyword_search_ms"] = round((time.perf_counter() - t0) * 1000, 2)
        return [
            RetrievedChunk(
                chunk_id=str(h.chunk.chunk_id),
                document_id=str(h.chunk.document_id),
                document_name=h.chunk.document_name,
                chunk_index=h.chunk.chunk_index,
                page_start=h.chunk.page_start,
                page_end=h.chunk.page_end,
                section=h.chunk.section,
                page_basis=h.chunk.page_basis,
                text=h.chunk.text,
                score=h.score,
                rank=rank,
                retriever=self.name,
                keyword_rank=rank,
            )
            for rank, h in enumerate(hits, start=1)
        ]
