from __future__ import annotations

from collections.abc import Callable

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import (
    get_current_user,
    provide_embedder,
    provide_keyword_searcher,
    provide_llm_factory,
    provide_reranker,
    provide_vector_store,
)
from app.api.errors import translate_errors
from app.core.config import Settings, get_settings
from app.database.postgres import get_db
from app.models.user import User
from app.schemas.chat import ChatRequest, ChatResponse
from app.services import rag_service
from app.services.bm25_service import KeywordSearcher
from app.services.embedding_service import Embedder
from app.services.llm_service import LLMClient
from app.services.reranker_service import Reranker
from app.services.vector_store_service import VectorStore

router = APIRouter(prefix="/chat", tags=["chat"])


def provide_rag_context(
    settings: Settings = Depends(get_settings),
    embedder: Embedder = Depends(provide_embedder),
    vector_store: VectorStore = Depends(provide_vector_store),
    keyword_searcher: KeywordSearcher = Depends(provide_keyword_searcher),
    reranker: Reranker = Depends(provide_reranker),
    llm_factory: Callable[[], LLMClient] = Depends(provide_llm_factory),
) -> rag_service.RagContext:
    return rag_service.RagContext(settings, embedder, vector_store, keyword_searcher, reranker, llm_factory)


@router.post("", response_model=ChatResponse)
def ask(
    body: ChatRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: rag_service.RagContext = Depends(provide_rag_context),
) -> ChatResponse:
    """Answer a question from *your* documents, with citations, or say there is not enough evidence.

    Pipeline: hybrid retrieval (semantic + BM25, fused, reranked) -> evidence gate -> grounded prompt ->
    language model -> citation validation. The model is not called when the evidence is too weak.
    This endpoint is stateless; use ``/api/conversations`` for follow-up questions.
    """
    with translate_errors():
        top_k = rag_service.validate_question(body.question, body.top_k, ctx.settings)
        document_ids = rag_service.resolve_documents(db, user.id, body.document_ids)
        result = rag_service.answer_question(
            db, ctx, user.id, body.question, document_ids=document_ids, top_k=top_k
        )
    rag_service.log_result("chat", user.id, body.question, result)
    return rag_service.build_response(result, ctx.settings)
