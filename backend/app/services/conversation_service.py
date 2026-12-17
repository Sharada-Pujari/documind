"""Conversations and their messages. Every lookup is scoped by ``owner_id``; someone else's
conversation is reported as not found, exactly like documents."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.conversation import Conversation, Message
from app.schemas.chat import ChatResponse
from app.schemas.conversation import MessageOut
from app.services.rag_service import HistoryTurn
from app.utils.time import utcnow

DEFAULT_TITLE = "New conversation"


class ConversationNotFound(Exception):
    pass


def _title_from(text: str, limit: int) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


def create(db: Session, owner_id: uuid.UUID, title: str | None, limit: int) -> Conversation:
    conversation = Conversation(owner_id=owner_id, title=_title_from(title, limit) if title else DEFAULT_TITLE)
    db.add(conversation)
    db.commit()
    db.refresh(conversation)
    return conversation


def get_owned(db: Session, owner_id: uuid.UUID, conversation_id: uuid.UUID) -> Conversation:
    conversation = db.scalar(
        select(Conversation).where(Conversation.id == conversation_id, Conversation.owner_id == owner_id)
    )
    if conversation is None:
        raise ConversationNotFound
    return conversation


def message_counts(db: Session, owner_id: uuid.UUID, ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    if not ids:
        return {}
    rows = db.execute(
        select(Message.conversation_id, func.count())
        .where(Message.owner_id == owner_id, Message.conversation_id.in_(ids))
        .group_by(Message.conversation_id)
    ).all()
    return {cid: count for cid, count in rows}


def list_conversations(db: Session, owner_id: uuid.UUID, limit: int, offset: int) -> tuple[list[Conversation], int]:
    total = db.scalar(select(func.count()).select_from(Conversation).where(Conversation.owner_id == owner_id)) or 0
    items = db.scalars(
        select(Conversation)
        .where(Conversation.owner_id == owner_id)
        .order_by(Conversation.updated_at.desc(), Conversation.id)
        .limit(limit)
        .offset(offset)
    ).all()
    return list(items), total


def messages_of(db: Session, owner_id: uuid.UUID, conversation_id: uuid.UUID) -> list[Message]:
    return list(
        db.scalars(
            select(Message)
            .where(Message.conversation_id == conversation_id, Message.owner_id == owner_id)
            .order_by(Message.position)
        ).all()
    )


def recent_history(db: Session, owner_id: uuid.UUID, conversation_id: uuid.UUID, limit: int) -> list[HistoryTurn]:
    if limit <= 0:
        return []
    rows = db.scalars(
        select(Message)
        .where(Message.conversation_id == conversation_id, Message.owner_id == owner_id)
        .order_by(Message.position.desc())
        .limit(limit)
    ).all()
    return [HistoryTurn(m.role, m.content) for m in reversed(rows)]


def rename(db: Session, conversation: Conversation, title: str, limit: int) -> Conversation:
    conversation.title = _title_from(title, limit)
    db.commit()
    return conversation


def delete(db: Session, conversation: Conversation) -> None:
    db.query(Message).filter(Message.conversation_id == conversation.id).delete()  # explicit: SQLite has no FK cascade
    db.delete(conversation)
    db.commit()


def append_turn(
    db: Session, conversation: Conversation, question: str, response: ChatResponse, title_limit: int
) -> tuple[Message, Message]:
    """Save a question and its answer together (both or neither)."""
    last = db.scalar(
        select(func.max(Message.position)).where(Message.conversation_id == conversation.id)
    ) or 0
    payload = response.model_dump(mode="json", exclude={"question", "answer", "cached"})
    user_message = Message(
        conversation_id=conversation.id, owner_id=conversation.owner_id, position=last + 1, role="user", content=question
    )
    assistant_message = Message(
        conversation_id=conversation.id, owner_id=conversation.owner_id, position=last + 2,
        role="assistant", content=response.answer, payload=payload,
    )
    db.add_all([user_message, assistant_message])
    if last == 0 and conversation.title == DEFAULT_TITLE:
        conversation.title = _title_from(question, title_limit)
    conversation.updated_at = utcnow()
    db.commit()
    return user_message, assistant_message


def to_message_out(message: Message, readable: set[str] | None = None) -> MessageOut:
    """``readable`` is the set of document ids the viewer may read *now*. A saved answer was authorised when it was
    written, but permissions can be withdrawn later: the excerpts of documents no longer readable are hidden
    (the document name and pages stay, so the history still reads sensibly). ``None`` skips the check."""
    payload: dict[str, Any] = message.payload or {}
    sources = payload.get("sources") or []
    if readable is not None:
        sources = [
            s
            if s.get("document_id") in readable or s.get("document_deleted")
            else {**s, "excerpt": "", "access_revoked": True}
            for s in sources
        ]
    return MessageOut(
        id=message.id,
        position=message.position,
        role=message.role,
        content=message.content,
        created_at=message.created_at,
        sufficient_evidence=payload.get("sufficient_evidence"),
        insufficient_reason=payload.get("insufficient_reason"),
        sources=sources,
        retrieval=payload.get("retrieval"),
        generation=payload.get("generation"),
    )
