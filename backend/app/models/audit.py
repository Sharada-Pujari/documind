from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.database.postgres import Base
from app.models.document import JSONType
from app.utils.time import utcnow


class AuditEvent(Base):
    """An append-only record of something that happened: the source of "recent activity" and of usage analytics.

    It deliberately never stores question or answer text, document text or passwords: only who did what to
    which object, plus small structured facts (for a question: which documents were cited). Because it is
    separate from conversations, an employee deleting a conversation does not erase the usage statistics.
    """

    __tablename__ = "audit_events"
    __table_args__ = (Index("ix_audit_events_action_created", "action", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    action: Mapped[str] = mapped_column(String(40))
    target_type: Mapped[str | None] = mapped_column(String(20), nullable=True)
    target_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # A readable label captured at the time (a file name, an e-mail): it stays meaningful after the target is deleted.
    target_label: Mapped[str | None] = mapped_column(String(255), nullable=True)
    detail: Mapped[dict[str, Any] | None] = mapped_column(JSONType, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
