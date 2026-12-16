from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict


class DocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    filename: str
    file_type: str
    size_bytes: int
    status: str
    error_message: str | None
    page_count: int | None
    chunk_count: int
    page_basis: str | None
    version: int
    created_at: datetime
    processed_at: datetime | None


class DocumentStatusOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    status: str
    error_message: str | None
    page_count: int | None
    chunk_count: int


class DocumentListOut(BaseModel):
    items: list[DocumentOut]
    total: int


class UploadResult(BaseModel):
    filename: str
    outcome: Literal["accepted", "duplicate", "rejected"]
    document: DocumentOut | None = None
    error: str | None = None


class UploadResponse(BaseModel):
    results: list[UploadResult]


class ChunkOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    chunk_index: int
    document_id: uuid.UUID
    document_name: str
    text: str
    page_start: int
    page_end: int
    embedding_model: str | None
    extra: dict[str, Any]


class ChunkListOut(BaseModel):
    items: list[ChunkOut]
    total: int
