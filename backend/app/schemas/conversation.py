from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from app.schemas.chat import AnswerSourceOut, ChatResponse, ChatRetrievalInfo, GenerationInfo


class ConversationCreate(BaseModel):
    title: str | None = Field(None, description="Optional; defaults to the first question.")

    @field_validator("title")
    @classmethod
    def _clean(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = " ".join(value.split())
        return value or None


class ConversationRename(BaseModel):
    title: str = Field(..., min_length=1)

    @field_validator("title")
    @classmethod
    def _clean(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("The title must not be empty.")
        return value


class ConversationOut(BaseModel):
    id: uuid.UUID
    title: str
    created_at: datetime
    updated_at: datetime
    message_count: int = 0


class MessageOut(BaseModel):
    id: uuid.UUID
    position: int
    role: str
    content: str
    created_at: datetime
    # Assistant turns only:
    sufficient_evidence: bool | None = None
    insufficient_reason: str | None = None
    sources: list[AnswerSourceOut] = []
    retrieval: ChatRetrievalInfo | None = None
    generation: GenerationInfo | None = None


class ConversationDetail(ConversationOut):
    messages: list[MessageOut]


class ConversationListOut(BaseModel):
    items: list[ConversationOut]
    total: int


class ConversationReply(ChatResponse):
    """The answer to one message, plus the ids of the two saved turns."""

    conversation_id: uuid.UUID
    conversation_title: str
    user_message_id: uuid.UUID
    message_id: uuid.UUID
