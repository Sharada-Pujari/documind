from __future__ import annotations

import json
import logging
import time
import uuid
from collections.abc import Callable, Iterator

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.api.errors import http_error, translate_errors
from app.api.limits import limit_llm
from app.api.routes.chat import provide_rag_context
from app.core.workspace import WORKSPACE_ID
from app.database.postgres import get_db, get_session_factory
from app.models.conversation import Conversation
from app.models.user import User
from app.schemas.chat import ChatRequest
from app.schemas.conversation import (
    ConversationCreate,
    ConversationDetail,
    ConversationListOut,
    ConversationOut,
    ConversationRename,
    ConversationReply,
)
from app.services import access_service, audit_service, conversation_service, rag_service
from app.services.answer_service import GeneratedAnswer
from app.services.llm_service import LLMError, LLMResult

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/conversations", tags=["conversations"])

_NOT_FOUND = HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found.")


def _owned_or_404(db: Session, user: User, conversation_id: uuid.UUID) -> Conversation:
    try:
        return conversation_service.get_owned(db, user.id, conversation_id)
    except conversation_service.ConversationNotFound:
        raise _NOT_FOUND from None


def _out(db: Session, user: User, conversation: Conversation) -> ConversationOut:
    counts = conversation_service.message_counts(db, user.id, [conversation.id])
    return ConversationOut(
        id=conversation.id, title=conversation.title, created_at=conversation.created_at,
        updated_at=conversation.updated_at, message_count=counts.get(conversation.id, 0),
    )


@router.post("", response_model=ConversationOut, status_code=status.HTTP_201_CREATED)
def create_conversation(
    body: ConversationCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: rag_service.RagContext = Depends(provide_rag_context),
) -> ConversationOut:
    conversation = conversation_service.create(db, user.id, body.title, ctx.settings.max_conversation_title_chars)
    return _out(db, user, conversation)


@router.get("", response_model=ConversationListOut)
def list_conversations(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ConversationListOut:
    items, total = conversation_service.list_conversations(db, user.id, limit, offset)
    counts = conversation_service.message_counts(db, user.id, [c.id for c in items])
    return ConversationListOut(
        items=[
            ConversationOut(
                id=c.id, title=c.title, created_at=c.created_at, updated_at=c.updated_at,
                message_count=counts.get(c.id, 0),
            )
            for c in items
        ],
        total=total,
    )


@router.get("/{conversation_id}", response_model=ConversationDetail)
def get_conversation(
    conversation_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> ConversationDetail:
    conversation = _owned_or_404(db, user, conversation_id)
    messages = conversation_service.messages_of(db, user.id, conversation.id)
    base = _out(db, user, conversation)
    readable = access_service.readable_id_strings(db, user)  # hide excerpts of documents no longer readable
    return ConversationDetail(
        **base.model_dump(), messages=[conversation_service.to_message_out(m, readable) for m in messages]
    )


@router.patch("/{conversation_id}", response_model=ConversationOut)
def rename_conversation(
    conversation_id: uuid.UUID,
    body: ConversationRename,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: rag_service.RagContext = Depends(provide_rag_context),
) -> ConversationOut:
    conversation = _owned_or_404(db, user, conversation_id)
    conversation_service.rename(db, conversation, body.title, ctx.settings.max_conversation_title_chars)
    return _out(db, user, conversation)


@router.delete("/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_conversation(
    conversation_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> Response:
    conversation_service.delete(db, _owned_or_404(db, user, conversation_id))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _prepare(
    db: Session, user: User, conversation: Conversation, body: ChatRequest, ctx: rag_service.RagContext
) -> rag_service.PreparedRag:
    top_k = rag_service.validate_question(body.question, body.top_k, ctx.settings)
    document_ids = rag_service.resolve_documents(db, user, body.document_ids)
    history = conversation_service.recent_history(db, user.id, conversation.id, ctx.settings.history_messages)
    return rag_service.prepare(
        db, ctx, WORKSPACE_ID, body.question, document_ids=document_ids, top_k=top_k, history=history
    )


def _reply(
    db: Session, user: User, conversation: Conversation, question: str, result: rag_service.RagResult,
    ctx: rag_service.RagContext,
) -> ConversationReply:
    response = rag_service.build_response(result, ctx.settings)
    user_message, assistant_message = conversation_service.append_turn(
        db, conversation, question, response, ctx.settings.max_conversation_title_chars
    )
    audit_service.record_question(
        db, conversation.owner_id, [s.document_id for s in response.sources if s.cited], response.sufficient_evidence
    )
    return ConversationReply(
        **response.model_dump(),
        conversation_id=conversation.id,
        conversation_title=conversation.title,
        user_message_id=user_message.id,
        message_id=assistant_message.id,
    )


@router.post("/{conversation_id}/messages", response_model=ConversationReply, dependencies=[Depends(limit_llm)])
def send_message(
    conversation_id: uuid.UUID,
    body: ChatRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: rag_service.RagContext = Depends(provide_rag_context),
) -> ConversationReply:
    """Ask a question inside a conversation. Follow-ups ("and for 2023?") are rewritten into a
    standalone question using the recent history before retrieval. The question and the answer are
    saved together, and only if the answer succeeded."""
    conversation = _owned_or_404(db, user, conversation_id)
    with translate_errors():
        prep = _prepare(db, user, conversation, body, ctx)
        if isinstance(prep.prepared, GeneratedAnswer):
            result = rag_service.finish(prep)
        else:
            started = time.perf_counter()
            llm_result = ctx.llm_factory().generate(prep.prepared.system, prep.prepared.user)
            result = rag_service.finish(prep, llm_result, round((time.perf_counter() - started) * 1000, 1))
    rag_service.log_result("conversation_message", user.id, body.question, result)
    return _reply(db, user, conversation, body.question, result, ctx)


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.post("/{conversation_id}/messages/stream", dependencies=[Depends(limit_llm)])
def send_message_stream(
    conversation_id: uuid.UUID,
    body: ChatRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: rag_service.RagContext = Depends(provide_rag_context),
    session_factory: Callable[[], Session] = Depends(get_session_factory),
) -> StreamingResponse:
    """Same as ``/messages`` but as server-sent events, so the UI can show the answer as it is written.

    Events: ``meta`` (sources being used), ``token`` (text deltas), ``final`` (the validated answer;
    **replaces** the streamed text: citations are checked only once the model has finished), ``error``.
    Validation errors, a missing key and a failing retrieval are ordinary HTTP errors sent before the
    stream starts."""
    conversation = _owned_or_404(db, user, conversation_id)
    with translate_errors():
        prep = _prepare(db, user, conversation, body, ctx)
        refusal = isinstance(prep.prepared, GeneratedAnswer)
        llm = None if refusal else ctx.llm_factory()  # raises LLMNotConfigured now, not mid-stream
    owner_id, conversation_id_, question = user.id, conversation.id, body.question

    def events() -> Iterator[str]:
        yield _sse(
            "meta",
            {
                "conversation_id": str(conversation_id_),
                "standalone_question": prep.standalone.text if prep.standalone.rewritten else None,
                "sources": [s.model_dump(mode="json") for s in rag_service.preview_sources(prep)],
            },
        )
        try:
            if refusal:
                result = rag_service.finish(prep)
            else:
                started = time.perf_counter()
                final: LLMResult | None = None
                for item in llm.stream(prep.prepared.system, prep.prepared.user):
                    if isinstance(item, str):
                        yield _sse("token", {"text": item})
                    else:
                        final = item
                if final is None:
                    raise LLMError("The language model returned no answer.")
                result = rag_service.finish(prep, final, round((time.perf_counter() - started) * 1000, 1))
            rag_service.log_result("conversation_stream", owner_id, question, result)
            with session_factory() as session:  # the request session may already be closed
                owned = conversation_service.get_owned(session, owner_id, conversation_id_)
                reply = _reply(session, user, owned, question, result, ctx)
            yield _sse("final", reply.model_dump(mode="json"))
        except Exception as exc:  # noqa: BLE001 - a broken stream must end with an event, not a traceback
            translated = http_error(exc)
            if translated is None:
                logger.error("stream failed: %s", type(exc).__name__)  # type only: never content
                yield _sse("error", {"status": 500, "detail": "Something went wrong while answering."})
            else:
                yield _sse("error", {"status": translated.status_code, "detail": translated.detail})

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},  # no proxy buffering
    )
