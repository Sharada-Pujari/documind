"""Document lifecycle: validate and store uploads, list, fetch and delete.

These functions manage the company library and are called only from admin endpoints. ``owner_id`` is the
workspace key (``app.core.workspace.WORKSPACE_ID``) and every lookup is scoped by it. What an *employee* may
read is decided in ``access_service``; a document they may not read is reported as *not found*, never
"forbidden", so the API does not reveal which IDs exist.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path

from fastapi import UploadFile
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.workspace import WORKSPACE_ID
from app.models.conversation import Message
from app.models.document import Chunk, Document, DocumentPermission, DocumentStatus, Visibility
from app.models.user import User
from app.services.vector_store_service import VectorStore

_READ_BLOCK = 1024 * 1024
_MAX_DOCX_UNCOMPRESSED = 500 * 1024 * 1024  # zip-bomb guard


class UploadRejected(Exception):
    """The file failed validation; the message is shown to the user."""


class DocumentNotFound(Exception):
    pass


@dataclass(frozen=True)
class UploadOutcome:
    document: Document
    duplicate: bool


def sanitize_filename(name: str | None) -> str:
    """Keep only a safe display name. The file is never stored under this name (we use the
    document UUID), so this is about clean UI output, not path-traversal defence."""
    base = (name or "").replace("\\", "/").split("/")[-1]
    base = re.sub(r"[\x00-\x1f\x7f]", "", base).strip()
    if not base.strip("."):
        return "document"
    if len(base) > 255:
        stem, ext = os.path.splitext(base)
        base = stem[: 255 - len(ext)] + ext
    return base


def _stream_to_temp(upload: UploadFile, settings: Settings) -> tuple[Path, str, int]:
    """Copy the upload to a temp file in blocks, hashing as we go and enforcing the size
    limit without ever holding the whole file in memory."""
    tmp_dir = settings.upload_dir.resolve() / "_tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp_path = tmp_dir / f"{uuid.uuid4().hex}.part"
    digest = hashlib.sha256()
    size = 0
    try:
        with tmp_path.open("wb") as out:
            while block := upload.file.read(_READ_BLOCK):
                size += len(block)
                if size > settings.max_upload_bytes:
                    raise UploadRejected(f"File is larger than the {settings.max_upload_mb} MB limit.")
                digest.update(block)
                out.write(block)
        if size == 0:
            raise UploadRejected("File is empty.")
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return tmp_path, digest.hexdigest(), size


def _validate_content(path: Path, ext: str) -> None:
    """Check the bytes really look like the claimed type. The extension and the
    client-supplied MIME type are attacker-controlled; the content is what we trust."""
    if ext == "pdf":
        with path.open("rb") as f:
            if b"%PDF-" not in f.read(1024):
                raise UploadRejected("File content is not a valid PDF.")
    elif ext == "docx":
        try:
            with zipfile.ZipFile(path) as zf:
                if "word/document.xml" not in zf.namelist():
                    raise UploadRejected("File content is not a valid DOCX document.")
                if sum(i.file_size for i in zf.infolist()) > _MAX_DOCX_UNCOMPRESSED:
                    raise UploadRejected("DOCX file expands to an unreasonable size.")
        except zipfile.BadZipFile as exc:
            raise UploadRejected("File content is not a valid DOCX document.") from exc
    elif ext == "txt":
        with path.open("rb") as f:
            if b"\x00" in f.read(64 * 1024):
                raise UploadRejected("File looks binary, not plain text.")


def _find_by_hash(db: Session, owner_id: uuid.UUID, content_hash: str) -> Document | None:
    return db.scalar(
        select(Document).where(Document.owner_id == owner_id, Document.content_hash == content_hash)
    )


def register_upload(
    db: Session,
    uploader: User,
    upload: UploadFile,
    settings: Settings,
    visibility: Visibility = Visibility.RESTRICTED,
) -> UploadOutcome:
    """Validate, deduplicate and store one upload. Processing happens later in the background."""
    filename = sanitize_filename(upload.filename)
    ext = Path(filename).suffix.lower().lstrip(".")
    if ext not in settings.allowed_extensions:
        allowed = ", ".join(f".{e}" for e in settings.allowed_extensions)
        raise UploadRejected(f"File type '.{ext}' is not supported. Allowed: {allowed}.")

    tmp_path, content_hash, size = _stream_to_temp(upload, settings)
    try:
        _validate_content(tmp_path, ext)
        existing = _find_by_hash(db, WORKSPACE_ID, content_hash)
        if existing is not None:
            tmp_path.unlink(missing_ok=True)
            return UploadOutcome(existing, duplicate=True)

        document_id = uuid.uuid4()
        relative_path = f"{WORKSPACE_ID}/{document_id}.{ext}"
        final_path = settings.upload_dir.resolve() / relative_path
        final_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(tmp_path), final_path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise

    document = Document(
        id=document_id,
        owner_id=WORKSPACE_ID,
        uploaded_by=uploader.id,
        visibility=visibility.value,
        filename=filename,
        file_type=ext,
        content_hash=content_hash,
        size_bytes=size,
        storage_path=relative_path,
        status=DocumentStatus.PENDING.value,
    )
    db.add(document)
    try:
        db.commit()
    except IntegrityError:
        # Two identical uploads raced past the check above; the unique constraint caught it.
        db.rollback()
        final_path.unlink(missing_ok=True)
        existing = _find_by_hash(db, WORKSPACE_ID, content_hash)
        if existing is None:
            raise
        return UploadOutcome(existing, duplicate=True)
    db.refresh(document)
    return UploadOutcome(document, duplicate=False)


def _like_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def list_documents(
    db: Session,
    owner_id: uuid.UUID,
    limit: int,
    offset: int,
    *,
    search: str | None = None,
    status: str | None = None,
) -> tuple[list[Document], int]:
    where = [Document.owner_id == owner_id]
    if search:
        where.append(Document.filename.ilike(f"%{_like_escape(search)}%", escape="\\"))
    if status:
        where.append(Document.status == status)
    total = db.scalar(select(func.count()).select_from(Document).where(*where)) or 0
    items = db.scalars(
        select(Document).where(*where).order_by(Document.created_at.desc()).limit(limit).offset(offset)
    ).all()
    return list(items), total


def get_owned_document(db: Session, owner_id: uuid.UUID, document_id: uuid.UUID) -> Document:
    document = db.scalar(select(Document).where(Document.id == document_id, Document.owner_id == owner_id))
    if document is None:
        raise DocumentNotFound
    return document


def list_chunks(
    db: Session, owner_id: uuid.UUID, document_id: uuid.UUID, limit: int, offset: int
) -> tuple[list[Chunk], int]:
    get_owned_document(db, owner_id, document_id)  # authorisation check
    where = (Chunk.document_id == document_id, Chunk.owner_id == owner_id)
    total = db.scalar(select(func.count()).select_from(Chunk).where(*where)) or 0
    items = db.scalars(select(Chunk).where(*where).order_by(Chunk.chunk_index).limit(limit).offset(offset)).all()
    return list(items), total


def scrub_history(db: Session, document_id: uuid.UUID) -> int:
    """Remove a deleted document's excerpts from EVERY user's saved answers (called when it is deleted).

    Deleting a document is meant to remove its text. Saved answers keep the source's name, pages and
    ``cited`` flag so the history still reads sensibly, but the stored excerpt is blanked. The answer
    sentences the model wrote cannot be scrubbed. Returns how many messages changed."""
    target = str(document_id)
    changed = 0
    rows = db.scalars(select(Message).where(Message.role == "assistant")).all()
    for message in rows:
        payload = message.payload
        sources = (payload or {}).get("sources") or []
        if not any(s.get("document_id") == target for s in sources):
            continue
        new_sources = [
            {**s, "excerpt": "", "document_deleted": True} if s.get("document_id") == target else s for s in sources
        ]
        message.payload = {**payload, "sources": new_sources}  # reassign: in-place JSON edits are not tracked
        changed += 1
    return changed


def delete_document(
    db: Session,
    owner_id: uuid.UUID,
    document_id: uuid.UUID,
    settings: Settings,
    vector_store: VectorStore,
) -> None:
    document = get_owned_document(db, owner_id, document_id)
    file_path = settings.upload_dir.resolve() / document.storage_path
    # Vectors first: if Qdrant is unavailable this raises, nothing else has changed and the
    # user can retry. The reverse order could leave orphaned vectors that stay searchable
    # after the user believes the document is gone.
    vector_store.delete_document(owner_id, document.id)
    scrub_history(db, document.id)  # same transaction as the delete below
    db.execute(delete(Chunk).where(Chunk.document_id == document.id))
    db.execute(delete(DocumentPermission).where(DocumentPermission.document_id == document.id))  # SQLite: no cascade
    db.delete(document)
    db.commit()
    file_path.unlink(missing_ok=True)
