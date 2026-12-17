"""Administrator: the company document library (upload, inspect, reprocess, delete, share).

Every endpoint depends on ``require_admin``, which reads the caller's role from the database.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, Response, UploadFile, status
from sqlalchemy.orm import Session

from app.api.deps import provide_answer_cache, provide_embedder, provide_vector_store, require_admin
from app.core.config import Settings, get_settings
from app.core.workspace import WORKSPACE_ID
from app.database.postgres import get_db, get_session_factory
from app.models.document import Document, DocumentStatus, Visibility
from app.models.user import User
from app.schemas.admin import (
    AdminDocumentDetail,
    AdminDocumentListOut,
    AdminDocumentOut,
    AdminUploadResponse,
    AdminUploadResult,
    PermissionsOut,
    PermissionsRequest,
)
from app.schemas.document import ChunkListOut, ChunkOut, DocumentStatusOut
from app.services import admin_service, audit_service, document_service
from app.services.answer_cache import AnswerCache
from app.services.embedding_service import Embedder
from app.services.ingestion_service import process_document
from app.services.vector_store_service import VectorStore, VectorStoreError

router = APIRouter(prefix="/admin/documents", tags=["admin: documents"], dependencies=[Depends(require_admin)])

_NOT_FOUND = HTTPException(status.HTTP_404_NOT_FOUND, "Document not found.")


def _document_or_404(db: Session, document_id: uuid.UUID) -> Document:
    try:
        return document_service.get_owned_document(db, WORKSPACE_ID, document_id)
    except document_service.DocumentNotFound:
        raise _NOT_FOUND from None


def _out(db: Session, documents: list[Document]) -> list[AdminDocumentOut]:
    counts = admin_service.permission_counts(db, [d.id for d in documents])
    names = admin_service.uploader_names(db, documents)
    result = []
    for d in documents:
        users, departments = counts.get(d.id, (0, 0))
        result.append(
            AdminDocumentOut.model_validate(
                {
                    **{c: getattr(d, c) for c in AdminDocumentOut.model_fields if hasattr(d, c)},
                    "uploaded_by_name": names.get(d.uploaded_by) if d.uploaded_by else None,
                    "granted_users": users,
                    "granted_departments": departments,
                }
            )
        )
    return result


@router.post("/upload", response_model=AdminUploadResponse, status_code=status.HTTP_202_ACCEPTED)
def upload_documents(
    background: BackgroundTasks,
    files: list[UploadFile] = File(..., description="One or more PDF, DOCX or TXT files."),
    visibility: Literal["company", "restricted"] = Form(
        "restricted",
        description="`company`: every employee can read it. `restricted` (default): admins only until you grant access.",
    ),
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    session_factory: Callable[[], Session] = Depends(get_session_factory),
    embedder: Embedder = Depends(provide_embedder),
    vector_store: VectorStore = Depends(provide_vector_store),
) -> AdminUploadResponse:
    """Validate and store each file, then run the shared ingestion pipeline in the background
    (extract -> clean -> chunk -> embed -> index in Qdrant). Poll ``/status``. One bad file does not fail the batch."""
    if len(files) > settings.max_files_per_upload:
        raise HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE, f"At most {settings.max_files_per_upload} files per upload."
        )
    results: list[AdminUploadResult] = []
    for upload in files:
        name = document_service.sanitize_filename(upload.filename)
        try:
            outcome = document_service.register_upload(db, admin, upload, settings, Visibility(visibility))
        except document_service.UploadRejected as exc:
            results.append(AdminUploadResult(filename=name, outcome="rejected", error=str(exc)))
            continue
        document = _out(db, [outcome.document])[0]
        if outcome.duplicate:
            results.append(
                AdminUploadResult(
                    filename=name, outcome="duplicate", document=document, error="This file was already uploaded."
                )
            )
            continue
        audit_service.record(
            db, audit_service.DOCUMENT_UPLOADED, admin,
            target_type="document", target_id=outcome.document.id, target_label=outcome.document.filename,
            detail={"visibility": visibility},
        )
        background.add_task(process_document, outcome.document.id, session_factory, settings, embedder, vector_store)
        results.append(AdminUploadResult(filename=name, outcome="accepted", document=document))
    return AdminUploadResponse(results=results)


@router.get("", response_model=AdminDocumentListOut)
def list_documents(
    q: str | None = Query(None, max_length=100, description="Filter by file name."),
    status_filter: Literal["pending", "processing", "ready", "failed"] | None = Query(None, alias="status"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
) -> AdminDocumentListOut:
    items, total = document_service.list_documents(db, WORKSPACE_ID, limit, offset, search=q, status=status_filter)
    return AdminDocumentListOut(items=_out(db, items), total=total)


@router.get("/{document_id}", response_model=AdminDocumentDetail)
def get_document(document_id: uuid.UUID, db: Session = Depends(get_db)) -> AdminDocumentDetail:
    document = _document_or_404(db, document_id)
    permissions = admin_service.permissions_of(db, document)
    cited = admin_service.citation_counts(db).get(str(document.id), 0)
    return AdminDocumentDetail(
        **_out(db, [document])[0].model_dump(),
        times_cited=cited,
        users=permissions.users,
        departments=permissions.departments,
    )


@router.get("/{document_id}/status", response_model=DocumentStatusOut)
def get_document_status(document_id: uuid.UUID, db: Session = Depends(get_db)) -> Document:
    return _document_or_404(db, document_id)


@router.get("/{document_id}/chunks", response_model=ChunkListOut)
def get_document_chunks(
    document_id: uuid.UUID,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
) -> ChunkListOut:
    """Inspect how a document was split (useful for checking extraction and tuning chunking)."""
    try:
        items, total = document_service.list_chunks(db, WORKSPACE_ID, document_id, limit, offset)
    except document_service.DocumentNotFound:
        raise _NOT_FOUND from None
    return ChunkListOut(items=[ChunkOut.model_validate(c) for c in items], total=total)


@router.post("/{document_id}/reprocess", response_model=DocumentStatusOut, status_code=status.HTTP_202_ACCEPTED)
def reprocess_document(
    document_id: uuid.UUID,
    background: BackgroundTasks,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    session_factory: Callable[[], Session] = Depends(get_session_factory),
    embedder: Embedder = Depends(provide_embedder),
    vector_store: VectorStore = Depends(provide_vector_store),
    cache: AnswerCache = Depends(provide_answer_cache),
) -> Document:
    """Run extraction, chunking and indexing again (for example after a failure, or after the embedding model
    changed). The document's version is bumped so no cached answer built from the old text is served."""
    document = _document_or_404(db, document_id)
    if document.status in (DocumentStatus.PENDING.value, DocumentStatus.PROCESSING.value):
        raise HTTPException(status.HTTP_409_CONFLICT, "This document is already being processed.")
    document.status = DocumentStatus.PENDING.value
    document.error_message = None
    db.commit()
    db.refresh(document)
    cache.clear()
    audit_service.record(
        db, audit_service.DOCUMENT_REPROCESSED, admin,
        target_type="document", target_id=document.id, target_label=document.filename,
    )
    background.add_task(
        process_document, document.id, session_factory, settings, embedder, vector_store, True
    )
    return document


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(
    document_id: uuid.UUID,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    vector_store: VectorStore = Depends(provide_vector_store),
    cache: AnswerCache = Depends(provide_answer_cache),
) -> Response:
    """Delete the file, its chunks, its vectors and its permissions, and blank its excerpts in everyone's saved
    answers."""
    document = _document_or_404(db, document_id)
    filename = document.filename
    try:
        document_service.delete_document(db, WORKSPACE_ID, document_id, settings, vector_store)
    except document_service.DocumentNotFound:
        raise _NOT_FOUND from None
    except VectorStoreError:
        # Nothing was deleted, so the client can simply retry.
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "The vector store is unavailable. The document was not deleted; try again."
        ) from None
    cache.clear()  # cached answers may contain text from the deleted document
    audit_service.record(
        db, audit_service.DOCUMENT_DELETED, admin, target_type="document", target_id=document_id, target_label=filename
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{document_id}/permissions", response_model=PermissionsOut)
def get_permissions(document_id: uuid.UUID, db: Session = Depends(get_db)) -> PermissionsOut:
    return admin_service.permissions_of(db, _document_or_404(db, document_id))


@router.post("/{document_id}/permissions", response_model=PermissionsOut)
def set_permissions(
    document_id: uuid.UUID,
    body: PermissionsRequest,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> PermissionsOut:
    """Set who may read this document (replaces the previous access list).

    ``company``: every employee. ``restricted``: only the listed employees and departments (admins always can).
    Takes effect immediately for new questions: retrieval is filtered by it before any search runs."""
    document = _document_or_404(db, document_id)
    try:
        return admin_service.set_permissions(db, document, body, admin)
    except admin_service.UnknownEmployees:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "One or more selected people are not employees.") from None
