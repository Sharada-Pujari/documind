from __future__ import annotations

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database.postgres import Base
from app.utils.time import utcnow

# JSONB on PostgreSQL (indexable, binary), plain JSON elsewhere (SQLite in unit tests).
JSONType = JSON().with_variant(JSONB(), "postgresql")


class DocumentStatus(str, enum.Enum):
    PENDING = "pending"  # saved, waiting for the background worker
    PROCESSING = "processing"
    READY = "ready"
    FAILED = "failed"


class Visibility(str, enum.Enum):
    COMPANY = "company"  # every active employee may read it
    RESTRICTED = "restricted"  # only the employees / departments named in ``document_permissions``


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        # The same file uploaded twice is one document in the company library.
        UniqueConstraint("owner_id", "content_hash", name="uq_documents_owner_hash"),
        CheckConstraint("visibility IN ('company', 'restricted')", name="ck_documents_visibility"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    # The workspace key (``app.core.workspace.WORKSPACE_ID``), shared by every document, chunk and vector so the
    # retrieval layer stays scoped. It is NOT the uploader: see ``uploaded_by``.
    owner_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # Secure by default: until an admin says otherwise a document is readable by admins only.
    visibility: Mapped[str] = mapped_column(String(12), default=Visibility.RESTRICTED.value, index=True)
    filename: Mapped[str] = mapped_column(String(255))
    file_type: Mapped[str] = mapped_column(String(10))
    content_hash: Mapped[str] = mapped_column(String(64))  # SHA-256 hex
    size_bytes: Mapped[int] = mapped_column(Integer)
    storage_path: Mapped[str] = mapped_column(String(512))  # relative to UPLOAD_DIR
    status: Mapped[str] = mapped_column(String(20), default=DocumentStatus.PENDING.value, index=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    page_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    page_basis: Mapped[str | None] = mapped_column(String(20), nullable=True)  # native | estimated
    # Bumped when content is re-processed; cache keys include it so stale answers are never served.
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Chunk(Base):
    __tablename__ = "chunks"
    __table_args__ = (
        UniqueConstraint("document_id", "chunk_index", name="uq_chunks_document_index"),
        Index("ix_chunks_owner_document", "owner_id", "document_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("documents.id", ondelete="CASCADE"))
    # Denormalised on purpose: retrieval filters on owner_id without a join, and the chunk
    # carries the document name it will be cited under.
    owner_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    document_name: Mapped[str] = mapped_column(String(255))
    chunk_index: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    page_start: Mapped[int] = mapped_column(Integer)
    page_end: Mapped[int] = mapped_column(Integer)
    # Filled in Phase 3 when the chunk is embedded and stored in Qdrant.
    embedding_model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # `metadata` is reserved by SQLAlchemy's declarative base, hence the attribute name.
    extra: Mapped[dict[str, Any]] = mapped_column("metadata", JSONType, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class DocumentPermission(Base):
    """Grants one employee, or every employee of one department, read access to a restricted document."""

    __tablename__ = "document_permissions"
    __table_args__ = (
        # Exactly one target per row.
        CheckConstraint(
            "(user_id IS NOT NULL AND department IS NULL) OR (user_id IS NULL AND department IS NOT NULL)",
            name="ck_document_permissions_one_target",
        ),
        CheckConstraint("access_level IN ('read')", name="ck_document_permissions_level"),
        UniqueConstraint("document_id", "user_id", name="uq_document_permissions_user"),
        UniqueConstraint("document_id", "department", name="uq_document_permissions_department"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    # Stored lower-cased so matching is case-insensitive and indexable.
    department: Mapped[str | None] = mapped_column(String(60), nullable=True, index=True)
    access_level: Mapped[str] = mapped_column(String(10), default="read")
    granted_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
