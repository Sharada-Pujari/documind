from __future__ import annotations

import logging
import time
from collections.abc import Callable

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import (
    get_current_user,
    provide_embedder,
    provide_keyword_searcher,
    provide_llm_factory,
    provide_reranker,
    provide_vector_store,
)
from app.core.config import Settings, get_settings
from app.database.postgres import get_db
from app.models.user import User
from app.schemas.chat import AnswerSourceOut, ChatRequest, ChatResponse, ChatRetrievalInfo, GenerationInfo
from app.services import document_service
from app.services.answer_service import excerpt_of, generate_answer
from app.services.bm25_service import KeywordSearcher
from app.services.embedding_service import Embedder
from app.services.hybrid_service import HybridRetriever
from app.services.llm_service import LLMClient, LLMError, LLMNotConfigured
from app.services.reranker_service import Reranker
from app.services.retrieval_service import KeywordRetriever, SemanticRetriever
from app.services.vector_store_service import VectorStore, VectorStoreError

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/chat", tags=["chat"])


@router.post("", response_model=ChatResponse)
def ask(
    body: ChatRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    embedder: Embedder = Depends(provide_embedder),
    vector_store: VectorStore = Depends(provide_vector_store),
    keyword_searcher: KeywordSearcher = Depends(provide_keyword_searcher),
    reranker: Reranker = Depends(provide_reranker),
    llm_factory: Callable[[], LLMClient] = Depends(provide_llm_factory),
) -> ChatResponse:
    """Answer a question from *your* documents, with citations, or say there is not enough evidence.

    Pipeline: hybrid retrieval (semantic + BM25, fused, reranked) -> evidence gate -> grounded prompt ->
    language model -> citation validation. The model is not called when the evidence is too weak.
    """
    if len(body.question) > settings.max_query_chars:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"The question must be at most {settings.max_query_chars} characters."
        )
    top_k = body.top_k if body.top_k is not None else settings.retrieval_top_k
    if top_k > settings.max_search_top_k:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"top_k must be at most {settings.max_search_top_k}.")

    document_ids = None
    if body.document_ids is not None:
        try:
            document_ids = document_service.ensure_owned(db, user.id, body.document_ids)
        except document_service.DocumentNotFound:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found.") from None

    started = time.perf_counter()
    hybrid = HybridRetriever(
        SemanticRetriever(embedder, vector_store),
        KeywordRetriever(keyword_searcher),
        reranker,
        dense_candidates=settings.dense_candidates,
        keyword_candidates=settings.bm25_candidates,
        rerank_candidates=settings.rerank_candidates,
        rrf_k=settings.rrf_k,
    )
    try:
        outcome = hybrid.retrieve_detailed(db, user.id, body.question, top_k, document_ids)
    except VectorStoreError:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The vector store is unavailable.") from None
    reranked = bool(outcome.stats.get("reranked"))

    try:
        generated = generate_answer(
            body.question,
            outcome.chunks,
            reranked=reranked,
            llm_factory=llm_factory,
            max_context_chars=settings.max_context_chars,
            min_rerank_score=settings.min_rerank_score,
        )
    except LLMNotConfigured as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from None
    except LLMError as exc:
        logger.warning("LLM call failed: %s", exc)  # safe message only
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from None
    took_ms = round((time.perf_counter() - started) * 1000, 1)

    sources = [
        AnswerSourceOut(
            id=item.id,
            cited=item.id in generated.cited_ids,
            document_id=item.chunk.document_id,
            document_name=item.chunk.document_name,
            chunk_id=item.chunk.chunk_id,
            page_start=item.chunk.page_start,
            page_end=item.chunk.page_end,
            page_basis=item.chunk.page_basis,
            section=item.chunk.section,
            excerpt=excerpt_of(item.chunk.text),
            rerank_score=item.chunk.rerank_score,
            dense_rank=item.chunk.dense_rank,
            keyword_rank=item.chunk.keyword_rank,
        )
        for item in generated.context
    ]
    scores = [c.rerank_score for c in outcome.chunks if c.rerank_score is not None]
    generation = None
    if generated.llm is not None:
        generation = GenerationInfo(
            provider=generated.llm.provider,
            model=generated.llm.model,
            llm_ms=generated.llm_ms or 0.0,
            input_tokens=generated.llm.input_tokens,
            output_tokens=generated.llm.output_tokens,
            finish_reason=generated.llm.finish_reason,
            context_chunks=len(generated.context),
            context_chars=generated.context_chars,
        )

    # Log shape, never content: no question, no answer, no document text.
    logger.info(
        "chat user=%s question_chars=%d retrieved=%d reranked=%s sufficient=%s reason=%s cited=%d "
        "llm_called=%s tokens_in=%s tokens_out=%s took_ms=%.1f",
        user.id, len(body.question), len(outcome.chunks), reranked, generated.sufficient_evidence, generated.reason,
        len(generated.cited_ids), generated.llm is not None,
        generated.llm.input_tokens if generated.llm else None,
        generated.llm.output_tokens if generated.llm else None, took_ms,
    )
    return ChatResponse(
        question=body.question,
        answer=generated.answer,
        sufficient_evidence=generated.sufficient_evidence,
        insufficient_reason=generated.reason,
        sources=sources,
        retrieval=ChatRetrievalInfo(
            mode="hybrid",
            top_k=top_k,
            reranked=reranked,
            top_rerank_score=max(scores) if scores else None,
            min_rerank_score=settings.min_rerank_score,
            candidates=outcome.stats,
            timings=outcome.timings,
            took_ms=took_ms,
        ),
        generation=generation,
    )
