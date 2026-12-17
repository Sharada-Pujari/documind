from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.conversation import ConversationOut


class EmployeeDocumentOut(BaseModel):
    """What an employee may know about a document. Deliberately no processing details, other people's access
    lists, uploader or storage information."""

    id: uuid.UUID
    filename: str
    file_type: str
    size_bytes: int
    page_count: int | None
    version: int
    updated_at: datetime
    shared_with_you: bool  # True: restricted document that was shared with you or your department


class EmployeeDocumentListOut(BaseModel):
    items: list[EmployeeDocumentOut]
    total: int


class EmployeeDashboardOut(BaseModel):
    name: str
    department: str | None
    accessible_documents: int
    questions_asked: int
    conversations_total: int
    recent_conversations: list[ConversationOut]


class EmployeeChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str
    conversation_id: uuid.UUID | None = None
    document_ids: list[uuid.UUID] | None = Field(None, max_length=200)
    top_k: int | None = Field(None, ge=1)

    @field_validator("question")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("The question must not be empty.")
        return value
