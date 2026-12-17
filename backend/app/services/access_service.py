"""Who may read which document. This is the ONE place that decides, so every path (chat, search, compare,
document library, saved conversations) applies the same rule.

* **Admin**: every document in the company library.
* **Employee**: a document is readable only if it is ``ready`` AND
    - its visibility is ``company`` (whole company), or
    - a ``document_permissions`` row names the employee, or
    - a ``document_permissions`` row names the employee's department (compared case-insensitively).

The decision is made BEFORE retrieval: the resulting document ids are what the vector search (Qdrant payload
filter) and the keyword search are restricted to, so chunks of a document the user cannot read are never
fetched, ranked, reranked, shown to the model or returned. A document that exists but is not readable is
reported exactly like one that does not exist (404), so ids cannot be probed.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import Select, and_, func, or_, select
from sqlalchemy.orm import Session

from app.core.workspace import WORKSPACE_ID
from app.models.document import Document, DocumentPermission, DocumentStatus, Visibility
from app.models.user import User
from app.services.document_service import DocumentNotFound

__all__ = ["DocumentNotFound"]


def department_key(department: str | None) -> str | None:
    """Canonical form used to compare departments."""
    if not department:
        return None
    key = " ".join(department.split()).lower()
    return key or None


def _granted_ids(user: User):
    clauses = [DocumentPermission.user_id == user.id]
    dept = department_key(user.department)
    if dept is not None:
        clauses.append(and_(DocumentPermission.user_id.is_(None), DocumentPermission.department == dept))
    return select(DocumentPermission.document_id).where(or_(*clauses))


def readable_documents(user: User, *, ready_only: bool = True) -> Select[tuple[Document]]:
    """A query for the documents ``user`` may read. Add further filters, ordering and paging to it."""
    query = select(Document).where(Document.owner_id == WORKSPACE_ID)
    if ready_only:
        query = query.where(Document.status == DocumentStatus.READY.value)
    if user.is_admin:
        return query
    return query.where(
        or_(Document.visibility == Visibility.COMPANY.value, Document.id.in_(_granted_ids(user)))
    )


def readable_document_ids(db: Session, user: User) -> list[uuid.UUID]:
    """Ids of every READY document the user may read (what retrieval is restricted to)."""
    query = readable_documents(user).with_only_columns(Document.id).order_by(Document.id)
    return list(db.scalars(query).all())


def readable_id_strings(db: Session, user: User) -> set[str]:
    """Ids (as strings) the user may read regardless of processing state; used to hide revoked history excerpts."""
    query = readable_documents(user, ready_only=False).with_only_columns(Document.id)
    return {str(i) for i in db.scalars(query).all()}


def get_readable_document(db: Session, user: User, document_id: uuid.UUID) -> Document:
    document = db.scalar(readable_documents(user, ready_only=False).where(Document.id == document_id))
    if document is None:
        raise DocumentNotFound
    return document


def resolve_scope(db: Session, user: User, requested: Sequence[uuid.UUID] | None) -> list[uuid.UUID]:
    """The document ids a question may search.

    ``None`` means "everything I may read". Otherwise every requested id must be readable: ONE unreadable (or
    unknown) id rejects the whole request instead of being silently dropped, so a filter can never be used to
    test which documents exist. The returned list is never ``None``: retrieval is always restricted to explicit
    ids, and an empty list means "search nothing".
    """
    allowed = readable_document_ids(db, user)
    if requested is None:
        return allowed
    unique = list(dict.fromkeys(requested))
    permitted = set(allowed)
    if any(doc_id not in permitted for doc_id in unique):
        raise DocumentNotFound
    return unique


def count_readable(db: Session, user: User) -> int:
    query = readable_documents(user).with_only_columns(func.count(Document.id))
    return db.scalar(query) or 0
