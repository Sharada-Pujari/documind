from __future__ import annotations

import uuid
from collections.abc import Callable

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Query, Response, UploadFile, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, provide_answer_cache, provide_embedder, provide_vector_store
from app.core.config import Settings, get_settings
from app.database.postgres import get_db, get_session_factory
from app.models.document import Document
from app.models.user import User
from app.schemas.document import (
    ChunkListOut,
    ChunkOut,
    DocumentListOut,
    DocumentOut,
    DocumentStatusOut,
    UploadResponse,
    UploadResult,
)
from app.services import document_service
from app.services.answer_cache import AnswerCache
from app.services.embedding_service import Embedder
from app.services.ingestion_service import process_document
from app.services.vector_store_service import VectorStore, VectorStoreError

router = APIRouter(prefix="/documents", tags=["documents"])

_NOT_FOUND = HTTPException(status.HTTP_404_NOT_FOUND, "Document not found.")


def _owned_or_404(db: Session, user: User, document_id: uuid.UUID) -> Document:
    try:
        return document_service.get_owned_document(db, user.id, document_id)
    except document_service.DocumentNotFound:
        raise _NOT_FOUND from None


@router.post("/upload", response_model=UploadResponse, status_code=status.HTTP_202_ACCEPTED)
def upload_documents(
    background: BackgroundTasks,
    files: list[UploadFile] = File(..., description="One or more PDF, DOCX or TXT files."),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    session_factory: Callable[[], Session] = Depends(get_session_factory),
    embedder: Embedder = Depends(provide_embedder),
    vector_store: VectorStore = Depends(provide_vector_store),
) -> UploadResponse:
    """Validate and store each file, then process it in the background (poll ``/status``).

    One bad file does not fail the batch: every file gets its own result.
    """
    if len(files) > settings.max_files_per_upload:
        raise HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE,
            f"At most {settings.max_files_per_upload} files per upload.",
        )

    results: list[UploadResult] = []
    for upload in files:
        name = document_service.sanitize_filename(upload.filename)
        try:
            outcome = document_service.register_upload(db, user, upload, settings)
        except document_service.UploadRejected as exc:
            results.append(UploadResult(filename=name, outcome="rejected", error=str(exc)))
            continue
        if outcome.duplicate:
            results.append(
                UploadResult(
                    filename=name,
                    outcome="duplicate",
                    document=DocumentOut.model_validate(outcome.document),
                    error="This file was already uploaded.",
                )
            )
        else:
            background.add_task(
                process_document, outcome.document.id, session_factory, settings, embedder, vector_store
            )
            results.append(
                UploadResult(
                    filename=name, outcome="accepted", document=DocumentOut.model_validate(outcome.document)
                )
            )
    return UploadResponse(results=results)


@router.get("", response_model=DocumentListOut)
def list_documents(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DocumentListOut:
    items, total = document_service.list_documents(db, user.id, limit, offset)
    return DocumentListOut(items=[DocumentOut.model_validate(d) for d in items], total=total)


@router.get("/{document_id}", response_model=DocumentOut)
def get_document(
    document_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> Document:
    return _owned_or_404(db, user, document_id)


@router.get("/{document_id}/status", response_model=DocumentStatusOut)
def get_document_status(
    document_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> Document:
    return _owned_or_404(db, user, document_id)


@router.get("/{document_id}/chunks", response_model=ChunkListOut)
def get_document_chunks(
    document_id: uuid.UUID,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ChunkListOut:
    """Inspect how a document was chunked (useful for verifying and tuning ingestion)."""
    try:
        items, total = document_service.list_chunks(db, user.id, document_id, limit, offset)
    except document_service.DocumentNotFound:
        raise _NOT_FOUND from None
    return ChunkListOut(items=[ChunkOut.model_validate(c) for c in items], total=total)


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(
    document_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    vector_store: VectorStore = Depends(provide_vector_store),
    cache: AnswerCache = Depends(provide_answer_cache),
) -> Response:
    try:
        document_service.delete_document(db, user.id, document_id, settings, vector_store)
        # The document's version list no longer matches, so old answers could not be hit anyway; dropping them
        # also removes text from the deleted document from memory right away instead of after the TTL.
        cache.purge_owner(user.id)
    except document_service.DocumentNotFound:
        raise _NOT_FOUND from None
    except VectorStoreError:
        # Nothing was deleted, so the client can simply retry.
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "The vector store is unavailable. The document was not deleted; try again."
        ) from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)
