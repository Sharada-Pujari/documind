from __future__ import annotations

import logging

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.api.limits import limit_llm
from app.api.errors import translate_errors
from app.api.routes.chat import provide_rag_context
from app.database.postgres import get_db
from app.models.user import User
from app.schemas.compare import CompareRequest, CompareResponse
from app.services import rag_service
from app.services.compare_service import compare_documents

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/compare", tags=["compare"])


@router.post("", response_model=CompareResponse, dependencies=[Depends(limit_llm)])
def compare(
    body: CompareRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: rag_service.RagContext = Depends(provide_rag_context),
) -> CompareResponse:
    """Compare two or more of your documents on a topic (for example the 2023 and 2024 policy).

    Every document is searched and evidence-gated on its own. A document with nothing relevant is
    reported (``documents[].included = false``) rather than guessed about; with fewer than two usable
    documents no comparison is attempted and the model is not called.
    """
    with translate_errors():
        result = compare_documents(db, ctx, user.id, body.document_ids, body.topic)
    # Shape only, never the topic, the answer or any document text.
    logger.info(
        "compare user=%s documents=%d included=%d topic_chars=%d sufficient=%s reason=%s documents_cited=%d",
        user.id, len(result.documents), sum(d.included for d in result.documents), len(body.topic),
        result.sufficient_evidence, result.insufficient_reason, result.documents_cited,
    )
    return result
