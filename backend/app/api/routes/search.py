from __future__ import annotations

import logging
import time

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import (
    get_current_user,
    provide_embedder,
    provide_keyword_searcher,
    provide_reranker,
    provide_vector_store,
)
from app.core.config import Settings, get_settings
from app.database.postgres import get_db
from app.models.user import User
from app.schemas.search import RetrievalInfo, SearchRequest, SearchResponse, SearchResultOut
from app.core.workspace import WORKSPACE_ID
from app.services import access_service
from app.services.bm25_service import KeywordSearcher
from app.services.embedding_service import Embedder
from app.services.hybrid_service import HybridRetriever
from app.services.reranker_service import Reranker
from app.services.retrieval_service import KeywordRetriever, RetrievedChunk, SemanticRetriever
from app.services.vector_store_service import VectorStore, VectorStoreError

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/search", tags=["search"])


@router.post("", response_model=SearchResponse)
def search(
    body: SearchRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    embedder: Embedder = Depends(provide_embedder),
    vector_store: VectorStore = Depends(provide_vector_store),
    keyword_searcher: KeywordSearcher = Depends(provide_keyword_searcher),
    reranker: Reranker = Depends(provide_reranker),
) -> SearchResponse:
    """Retrieve the chunks of *your* documents most relevant to a query (no LLM involved).

    This is the retrieval layer on its own, so you can see exactly what the answer step will be
    given.

    * ``semantic``: rank by meaning (embeddings, cosine similarity).
    * ``keyword``: rank by exact words (BM25).
    * ``hybrid``: both, fused with Reciprocal Rank Fusion, then reordered by a cross-encoder
      (set ``rerank: false`` to stop after fusion).

    Scores are comparable only within one mode.
    """
    if len(body.query) > settings.max_query_chars:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"The query must be at most {settings.max_query_chars} characters."
        )
    top_k = body.top_k if body.top_k is not None else settings.retrieval_top_k
    if top_k > settings.max_search_top_k:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"top_k must be at most {settings.max_search_top_k}."
        )

    # Permissions are applied BEFORE retrieval: the search only ever sees documents this user may read.
    try:
        document_ids = access_service.resolve_scope(db, user, body.document_ids)
    except access_service.DocumentNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found.") from None

    semantic = SemanticRetriever(embedder, vector_store)
    keyword = KeywordRetriever(keyword_searcher)
    timings: dict[str, float] = {}
    stats: dict[str, int | bool] | None = None
    reranked: bool | None = None
    score_type = {"semantic": "cosine_similarity", "keyword": "bm25"}.get(body.mode, "rrf")

    started = time.perf_counter()
    try:
        if body.mode == "hybrid":
            hybrid = HybridRetriever(
                semantic,
                keyword,
                reranker if body.rerank else None,
                dense_candidates=settings.dense_candidates,
                keyword_candidates=settings.bm25_candidates,
                rerank_candidates=settings.rerank_candidates,
                rrf_k=settings.rrf_k,
            )
            outcome = hybrid.retrieve_detailed(db, WORKSPACE_ID, body.query, top_k, document_ids, rerank=body.rerank)
            chunks: list[RetrievedChunk] = outcome.chunks
            timings, stats = outcome.timings, outcome.stats
            reranked = bool(stats.get("reranked"))
            if reranked:
                score_type = "cross_encoder"
        else:
            retriever = semantic if body.mode == "semantic" else keyword
            chunks = retriever.retrieve(db, WORKSPACE_ID, body.query, top_k, document_ids, timings)
    except VectorStoreError:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The vector store is unavailable.") from None
    took_ms = (time.perf_counter() - started) * 1000

    # Log shape, never content: no query text, no chunk text.
    logger.info(
        "search mode=%s user=%s query_chars=%d documents=%s top_k=%d returned=%d reranked=%s took_ms=%.1f",
        body.mode, user.id, len(body.query), len(document_ids),
        top_k, len(chunks), reranked, took_ms,
    )
    return SearchResponse(
        query=body.query,
        results=[SearchResultOut(**c.__dict__) for c in chunks],
        retrieval=RetrievalInfo(
            mode=body.mode,
            top_k=top_k,
            returned=len(chunks),
            took_ms=round(took_ms, 2),
            timings=timings,
            score_type=score_type,
            searched_documents=len(document_ids),
            reranked=reranked,
            candidates=stats,
        ),
    )
