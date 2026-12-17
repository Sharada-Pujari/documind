"""Append-only activity log (see ``app.models.audit``). Writing it must never break the action it records."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterable

from sqlalchemy.orm import Session

from app.models.audit import AuditEvent
from app.models.user import User

logger = logging.getLogger(__name__)

# Action names (also what the activity feed shows).
LOGIN = "auth.login"
LOGOUT = "auth.logout"
REGISTER = "auth.register"
PASSWORD_CHANGED = "auth.password_changed"
DOCUMENT_UPLOADED = "document.uploaded"
DOCUMENT_DELETED = "document.deleted"
DOCUMENT_REPROCESSED = "document.reprocessed"
DOCUMENT_PERMISSIONS = "document.permissions_changed"
EMPLOYEE_CREATED = "employee.created"
EMPLOYEE_UPDATED = "employee.updated"
EMPLOYEE_ACTIVATED = "employee.activated"
EMPLOYEE_DEACTIVATED = "employee.deactivated"
QUESTION = "question.asked"


def record(
    db: Session,
    action: str,
    actor: User | uuid.UUID | None = None,
    *,
    target_type: str | None = None,
    target_id: uuid.UUID | str | None = None,
    target_label: str | None = None,
    detail: dict | None = None,
) -> None:
    """Best effort: a failure to write the log is logged and swallowed."""
    try:
        db.add(
            AuditEvent(
                actor_id=actor.id if isinstance(actor, User) else actor,
                action=action,
                target_type=target_type,
                target_id=str(target_id) if target_id is not None else None,
                target_label=(target_label or None) and target_label[:255],
                detail=detail,
            )
        )
        db.commit()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.warning("audit write failed (%s)", type(exc).__name__)


def record_question(
    db: Session, user: User | uuid.UUID, cited_document_ids: Iterable[uuid.UUID | str], answered: bool
) -> None:
    """One event per question. No question or answer text, only which documents the answer cited."""
    record(
        db,
        QUESTION,
        user,
        detail={"cited": sorted({str(d) for d in cited_document_ids}), "answered": answered},
    )
