"""Employee area: personal dashboard, the documents they may read, and AI chat.

The chat endpoints run the same RAG pipeline as every other caller (``rag_service``); what differs is only the
set of documents a question may search, which is computed from this employee's permissions BEFORE retrieval
(``rag_service.resolve_documents``). Conversation handling is shared with ``/api/conversations``.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import require_employee
from app.api.limits import limit_llm
from app.api.routes import conversations
from app.api.routes.chat import provide_rag_context
from app.database.postgres import get_db
from app.models.audit import AuditEvent
from app.models.document import Document
from app.models.user import User
from app.schemas.chat import ChatRequest
from app.schemas.conversation import ConversationDetail, ConversationListOut, ConversationOut, ConversationReply
from app.schemas.employee import EmployeeChatRequest, EmployeeDashboardOut, EmployeeDocumentListOut, EmployeeDocumentOut
from app.services import access_service, audit_service, conversation_service, rag_service

router = APIRouter(prefix="/employee", tags=["employee"], dependencies=[Depends(require_employee)])

_NOT_FOUND = HTTPException(status.HTTP_404_NOT_FOUND, "Document not found.")


def _document_out(document: Document) -> EmployeeDocumentOut:
    return EmployeeDocumentOut(
        id=document.id,
        filename=document.filename,
        file_type=document.file_type,
        size_bytes=document.size_bytes,
        page_count=document.page_count,
        version=document.version,
        updated_at=document.processed_at or document.created_at,
        shared_with_you=document.visibility != "company",
    )


@router.get("/dashboard", response_model=EmployeeDashboardOut)
def dashboard(user: User = Depends(require_employee), db: Session = Depends(get_db)) -> EmployeeDashboardOut:
    items, total = conversation_service.list_conversations(db, user.id, 5, 0)
    counts = conversation_service.message_counts(db, user.id, [c.id for c in items])
    asked = db.scalar(
        select(func.count()).select_from(AuditEvent).where(
            AuditEvent.actor_id == user.id, AuditEvent.action == audit_service.QUESTION
        )
    ) or 0
    return EmployeeDashboardOut(
        name=user.name,
        department=user.department,
        accessible_documents=access_service.count_readable(db, user),
        questions_asked=asked,
        conversations_total=total,
        recent_conversations=[
            ConversationOut(
                id=c.id, title=c.title, created_at=c.created_at, updated_at=c.updated_at,
                message_count=counts.get(c.id, 0),
            )
            for c in items
        ],
    )


@router.get("/documents", response_model=EmployeeDocumentListOut)
def list_documents(
    q: str | None = Query(None, max_length=100, description="Search by file name."),
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user: User = Depends(require_employee),
    db: Session = Depends(get_db),
) -> EmployeeDocumentListOut:
    """The documents you are allowed to read, and nothing else."""
    query = access_service.readable_documents(user)
    if q:
        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        query = query.where(Document.filename.ilike(f"%{escaped}%", escape="\\"))
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    items = db.scalars(query.order_by(Document.filename).limit(limit).offset(offset)).all()
    return EmployeeDocumentListOut(items=[_document_out(d) for d in items], total=total)


@router.get("/documents/{document_id}", response_model=EmployeeDocumentOut)
def get_document(document_id: uuid.UUID, user: User = Depends(require_employee), db: Session = Depends(get_db)) -> EmployeeDocumentOut:
    try:
        return _document_out(access_service.get_readable_document(db, user, document_id))
    except access_service.DocumentNotFound:
        raise _NOT_FOUND from None  # unreadable and non-existent look the same


# --------------------------------------------------------------------------- chat
@router.post("/chat", response_model=ConversationReply, dependencies=[Depends(limit_llm)])
def chat(
    body: EmployeeChatRequest,
    user: User = Depends(require_employee),
    db: Session = Depends(get_db),
    ctx: rag_service.RagContext = Depends(provide_rag_context),
) -> ConversationReply:
    """Ask a question. Starts a new conversation unless ``conversation_id`` is given (then it is a follow-up and
    earlier turns are used to understand it). Answers come only from documents you may read, with citations."""
    if body.conversation_id is None:
        conversation = conversation_service.create(db, user.id, None, ctx.settings.max_conversation_title_chars)
    else:
        conversation = conversations._owned_or_404(db, user, body.conversation_id)
    request = ChatRequest(question=body.question, document_ids=body.document_ids, top_k=body.top_k)
    return conversations.send_message(conversation.id, request, user, db, ctx)


@router.get("/conversations", response_model=ConversationListOut)
def list_conversations(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user: User = Depends(require_employee),
    db: Session = Depends(get_db),
) -> ConversationListOut:
    return conversations.list_conversations(limit, offset, user, db)


@router.get("/conversations/{conversation_id}", response_model=ConversationDetail)
def get_conversation(
    conversation_id: uuid.UUID, user: User = Depends(require_employee), db: Session = Depends(get_db)
) -> ConversationDetail:
    return conversations.get_conversation(conversation_id, user, db)


@router.delete("/conversations/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_conversation(
    conversation_id: uuid.UUID, user: User = Depends(require_employee), db: Session = Depends(get_db)
) -> Response:
    return conversations.delete_conversation(conversation_id, user, db)
