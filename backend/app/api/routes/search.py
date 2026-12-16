from __future__ import annotations

import logging
import time

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, provide_embedder, provide_keyword_searcher, provide_vector_store
from app.core.config import Settings, get_settings
from app.database.postgres import get_db
from app.models.user import User
from app.schemas.search import RetrievalInfo, SearchRequest, SearchResponse, SearchResultOut
from app.services import document_service
from app.services.bm25_service import KeywordSearcher
from app.services.embedding_service import Embedder
from app.services.retrieval_service import KeywordRetriever, Retriever, SemanticRetriever
from app.services.vector_store_service import VectorStore, VectorStoreError

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/search", tags=["search"])

_SCORE_TYPES = {"semantic": "cosine_similarity", "keyword": "bm25"}


@router.post("", response_model=SearchResponse)
def search(
    body: SearchRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    embedder: Embedder = Depends(provide_embedder),
    vector_store: VectorStore = Depends(provide_vector_store),
    keyword_searcher: KeywordSearcher = Depends(provide_keyword_searcher),
) -> SearchResponse:
    """Retrieve the chunks of *your* documents most relevant to a query (no LLM involved).

    This is the retrieval layer on its own, so you can see exactly what the answer step will be
    given. ``semantic`` ranks by meaning (embeddings, cosine similarity); ``keyword`` ranks by
    exact words (BM25). Scores are comparable only within one mode.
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

    document_ids = None
    if body.document_ids is not None:
        try:
            document_ids = document_service.ensure_owned(db, user.id, body.document_ids)
        except document_service.DocumentNotFound:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found.") from None

    retriever: Retriever = (
        SemanticRetriever(embedder, vector_store) if body.mode == "semantic" else KeywordRetriever(keyword_searcher)
    )
    timings: dict[str, float] = {}
    started = time.perf_counter()
    try:
        chunks = retriever.retrieve(db, user.id, body.query, top_k, document_ids, timings)
    except VectorStoreError:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The vector store is unavailable.") from None
    took_ms = (time.perf_counter() - started) * 1000

    # Log shape, never content: no query text, no chunk text.
    logger.info(
        "search mode=%s user=%s query_chars=%d documents=%s top_k=%d returned=%d took_ms=%.1f",
        body.mode, user.id, len(body.query), "all" if document_ids is None else len(document_ids),
        top_k, len(chunks), took_ms,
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
            score_type=_SCORE_TYPES[body.mode],
            searched_documents=None if document_ids is None else len(document_ids),
        ),
    )
