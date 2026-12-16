"""Hybrid retrieval: semantic + keyword candidates -> RRF fusion -> cross-encoder rerank.

    question
       |-- SemanticRetriever (Qdrant)  -> top DENSE_CANDIDATES      (good at meaning)
       |-- KeywordRetriever  (BM25)    -> top BM25_CANDIDATES       (good at exact words)
                         |
              Reciprocal Rank Fusion   -> top RERANK_CANDIDATES     (rewards agreement)
                         |
              cross-encoder reranker   -> top_k                     (reads query + chunk together)

Each stage narrows the list while becoming more accurate and more expensive per chunk. Both
first-stage retrievers are owner-scoped, so the reranker only ever sees the caller's own chunks.

Failure handling: if the reranker cannot run (model missing, offline, out of memory), the request
still succeeds with the fused order and the outcome says ``reranked=False`` so the caller (and
later the evaluation module) never mistakes an unreranked list for a reranked one.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field, replace

from sqlalchemy.orm import Session

from app.services.fusion_service import reciprocal_rank_fusion
from app.services.reranker_service import Reranker, RerankerError
from app.services.retrieval_service import KeywordRetriever, RetrievedChunk, SemanticRetriever

logger = logging.getLogger(__name__)


@dataclass
class HybridOutcome:
    chunks: list[RetrievedChunk] = field(default_factory=list)
    timings: dict[str, float] = field(default_factory=dict)
    # Candidate counts at every stage, so a poor result can be traced to the stage that lost it.
    stats: dict[str, int | bool] = field(default_factory=dict)


class HybridRetriever:
    name = "hybrid"

    def __init__(
        self,
        semantic: SemanticRetriever,
        keyword: KeywordRetriever,
        reranker: Reranker | None,
        *,
        dense_candidates: int,
        keyword_candidates: int,
        rerank_candidates: int,
        rrf_k: int,
    ) -> None:
        self._semantic = semantic
        self._keyword = keyword
        self._reranker = reranker
        self._dense_n = dense_candidates
        self._keyword_n = keyword_candidates
        self._pool_n = rerank_candidates
        self._rrf_k = rrf_k

    def retrieve(
        self,
        db: Session,
        owner_id: uuid.UUID,
        query: str,
        limit: int,
        document_ids: Sequence[uuid.UUID] | None = None,
        timings: dict[str, float] | None = None,
    ) -> list[RetrievedChunk]:
        """``Retriever``-compatible entry point (always reranks when a reranker is configured)."""
        outcome = self.retrieve_detailed(db, owner_id, query, limit, document_ids)
        if timings is not None:
            timings.update(outcome.timings)
        return outcome.chunks

    def retrieve_detailed(
        self,
        db: Session,
        owner_id: uuid.UUID,
        query: str,
        limit: int,
        document_ids: Sequence[uuid.UUID] | None = None,
        rerank: bool = True,
    ) -> HybridOutcome:
        outcome = HybridOutcome()
        if document_ids is not None and len(document_ids) == 0:
            outcome.stats = {"dense_candidates": 0, "keyword_candidates": 0, "fused_candidates": 0, "reranked": False}
            return outcome

        # Candidate lists are never shorter than what the caller asked for.
        dense = self._semantic.retrieve(
            db, owner_id, query, max(self._dense_n, limit), document_ids, outcome.timings
        )
        keyword = self._keyword.retrieve(
            db, owner_id, query, max(self._keyword_n, limit), document_ids, outcome.timings
        )

        started = time.perf_counter()
        pool_size = max(self._pool_n, limit)
        fused = reciprocal_rank_fusion([dense, keyword], k=self._rrf_k, limit=pool_size)
        outcome.timings["fusion_ms"] = round((time.perf_counter() - started) * 1000, 2)

        overlap = len({c.chunk_id for c in dense} & {c.chunk_id for c in keyword})
        outcome.stats = {
            "dense_candidates": len(dense),
            "keyword_candidates": len(keyword),
            "in_both_lists": overlap,
            "fused_candidates": len(fused),
            "reranked": False,
        }

        if rerank and self._reranker is not None and fused:
            started = time.perf_counter()
            try:
                scores = self._reranker.score(query, [c.text for c in fused])
            except RerankerError:
                logger.warning("Reranker unavailable; returning fused order")  # no query or text in the log
                outcome.stats["rerank_failed"] = True
            else:
                outcome.timings["rerank_ms"] = round((time.perf_counter() - started) * 1000, 2)
                # Sort by relevance; ties keep the fused (RRF) order because sorted() is stable.
                paired = sorted(zip(fused, scores, strict=True), key=lambda pair: -pair[1])
                fused = [replace(c, rerank_score=s, score=s) for c, s in paired]
                outcome.stats["reranked"] = True

        outcome.chunks = [replace(c, rank=i) for i, c in enumerate(fused[:limit], start=1)]
        return outcome
