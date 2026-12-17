from __future__ import annotations

import logging
import time
from collections.abc import Callable

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import (
    get_current_user,
    provide_answer_cache,
    provide_embedder,
    provide_keyword_searcher,
    provide_llm_factory,
    provide_reranker,
    provide_vector_store,
)
from app.api.errors import translate_errors
from app.api.limits import limit_llm
from app.core.config import Settings, get_settings
from app.core.workspace import WORKSPACE_ID
from app.database.postgres import get_db
from app.models.user import User
from app.schemas.chat import ChatRequest, ChatResponse
from app.services import audit_service, rag_service
from app.services.answer_cache import AnswerCache, cache_key, scope_fingerprint
from app.services.bm25_service import KeywordSearcher
from app.services.embedding_service import Embedder
from app.services.llm_service import LLMClient
from app.services.reranker_service import Reranker
from app.services.vector_store_service import VectorStore

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/chat", tags=["chat"])


def _cited_documents(response: ChatResponse) -> list[str]:
    """Ids of the documents the answer actually cited (drives the "most used documents" analytics)."""
    return [s.document_id for s in response.sources if s.cited]


def provide_rag_context(
    settings: Settings = Depends(get_settings),
    embedder: Embedder = Depends(provide_embedder),
    vector_store: VectorStore = Depends(provide_vector_store),
    keyword_searcher: KeywordSearcher = Depends(provide_keyword_searcher),
    reranker: Reranker = Depends(provide_reranker),
    llm_factory: Callable[[], LLMClient] = Depends(provide_llm_factory),
) -> rag_service.RagContext:
    return rag_service.RagContext(settings, embedder, vector_store, keyword_searcher, reranker, llm_factory)


@router.post("", response_model=ChatResponse, dependencies=[Depends(limit_llm)])
def ask(
    body: ChatRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: rag_service.RagContext = Depends(provide_rag_context),
    cache: AnswerCache = Depends(provide_answer_cache),
) -> ChatResponse:
    """Answer a question from *your* documents, with citations, or say there is not enough evidence.

    Pipeline: hybrid retrieval (semantic + BM25, fused, reranked) -> evidence gate -> grounded prompt ->
    language model -> citation validation. The model is not called when the evidence is too weak.
    This endpoint is stateless; use ``/api/conversations`` for follow-up questions.
    """
    started = time.perf_counter()
    with translate_errors():
        top_k = rag_service.validate_question(body.question, body.top_k, ctx.settings)
        document_ids = rag_service.resolve_documents(db, user, body.document_ids)
        key = None
        if cache.enabled:
            # Ownership and the question limits were validated above, so only a valid request reaches the cache.
            scope = scope_fingerprint(db, document_ids)
            key = cache_key(user.id, body.question, scope, top_k, ctx.settings)
            hit = cache.get(key)
            if hit is not None:
                logger.info("chat cache hit user=%s", user.id)  # shape only: never the question or the answer
                # Report what THIS request cost, not the original one (which may have included a cold model load).
                took = round((time.perf_counter() - started) * 1000, 1)
                retrieval = hit.retrieval.model_copy(update={"took_ms": took})
                audit_service.record_question(db, user, _cited_documents(hit), hit.sufficient_evidence)
                return hit.model_copy(update={"cached": True, "retrieval": retrieval})
        result = rag_service.answer_question(
            db, ctx, WORKSPACE_ID, body.question, document_ids=document_ids, top_k=top_k
        )
    rag_service.log_result("chat", user.id, body.question, result)
    response = rag_service.build_response(result, ctx.settings)
    audit_service.record_question(db, user, _cited_documents(response), response.sufficient_evidence)
    # Only a finished model answer is stored: errors raised above, and a gate refusal (no model call) is cheap.
    if key is not None and result.generated.llm is not None:
        cache.put(user.id, key, response)
    return response
