"""Background ingestion: extract -> clean -> chunk -> embed -> index -> mark ready.

Runs outside the HTTP request (FastAPI ``BackgroundTasks``) so uploads return immediately.
It opens its *own* database session because the request's session is closed by then.

Consistency between the two stores (PostgreSQL rows, Qdrant vectors):
  1. chunk rows are *flushed* (not committed) to PostgreSQL,
  2. vectors are written to Qdrant,
  3. only then does PostgreSQL commit and the document become ``ready``.
If any step fails, the transaction rolls back and any vectors already written are deleted,
so "ready" always means "chunks in Postgres AND vectors in Qdrant".

Privacy: log lines contain IDs, counts and exception *types* only, never document text.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable

from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.document import Chunk, Document, DocumentStatus
from app.services.embedding_service import Embedder
from app.services.extraction_service import ExtractionError, extract
from app.services.vector_store_service import VectorPoint, VectorStore, VectorStoreError, chunk_payload
from app.utils.chunking import chunk_pages
from app.utils.text_cleaner import clean_pages
from app.utils.time import utcnow

logger = logging.getLogger(__name__)


class IngestionError(Exception):
    """User-safe processing failure."""


def process_document(
    document_id: uuid.UUID,
    session_factory: Callable[[], Session],
    settings: Settings,
    embedder: Embedder,
    vector_store: VectorStore,
    bump_version: bool = False,
) -> None:
    """Process (or re-process) one document. ``bump_version`` is used when re-indexing so
    that anything cached against the old content/vectors is invalidated."""
    with session_factory() as db:
        document = db.get(Document, document_id)
        if document is None:  # deleted between upload and processing
            return
        owner_id = document.owner_id

        document.status = DocumentStatus.PROCESSING.value
        document.error_message = None
        if bump_version:
            document.version += 1
        db.commit()

        try:
            _run_pipeline(db, document, settings, embedder, vector_store)
        except (ExtractionError, IngestionError, VectorStoreError) as exc:
            logger.warning("Document %s failed: %s", document_id, exc)
            _fail(db, vector_store, owner_id, document_id, str(exc))
        except Exception as exc:  # noqa: BLE001 - background job must never crash silently
            logger.error(
                "Document %s failed unexpectedly (%s)",
                document_id,
                type(exc).__name__,
                exc_info=settings.app_env == "development",
            )
            _fail(db, vector_store, owner_id, document_id, "Unexpected error while processing the document.")


def _run_pipeline(
    db: Session, document: Document, settings: Settings, embedder: Embedder, vector_store: VectorStore
) -> None:
    path = settings.upload_dir.resolve() / document.storage_path
    if not path.exists():
        raise IngestionError("The stored file is missing.")

    extraction = extract(path, document.file_type, settings.pseudo_page_chars)
    pages = clean_pages(extraction.pages)
    text_chunks = chunk_pages(pages, settings.chunk_size, settings.chunk_overlap)
    if not text_chunks:
        raise IngestionError("The document contained no usable text after cleaning.")

    # Re-processing replaces earlier state in *both* stores instead of duplicating it.
    vector_store.delete_document(document.owner_id, document.id)
    db.execute(delete(Chunk).where(Chunk.document_id == document.id))

    rows = [
        Chunk(
            id=uuid.uuid4(),
            document_id=document.id,
            owner_id=document.owner_id,
            document_name=document.filename,
            chunk_index=c.index,
            text=c.text,
            page_start=c.page_start,
            page_end=c.page_end,
            embedding_model=embedder.model_name,
            extra={
                "page_basis": extraction.page_basis,
                "section": c.section,
                "char_count": len(c.text),
                "document_version": document.version,
            },
        )
        for c in text_chunks
    ]
    db.add_all(rows)
    db.flush()  # step 1: rows are in the transaction but not yet committed

    try:
        vectors = embedder.embed_documents([r.text for r in rows])
    except Exception as exc:  # noqa: BLE001 - model load/run failures vary widely
        logger.error("Embedding failed for document %s (%s)", document.id, type(exc).__name__)
        raise IngestionError("The embedding model could not be run.") from exc

    points = [
        VectorPoint(
            id=row.id,
            vector=vector,
            payload=chunk_payload(
                chunk_id=row.id,
                document_id=document.id,
                owner_id=document.owner_id,
                document_name=document.filename,
                chunk_index=row.chunk_index,
                page_start=row.page_start,
                page_end=row.page_end,
                text=row.text,
                section=row.extra.get("section"),
                page_basis=extraction.page_basis,
                embedding_model=embedder.model_name,
                document_version=document.version,
            ),
        )
        for row, vector in zip(rows, vectors, strict=True)
    ]
    vector_store.upsert(points)  # step 2

    document.page_count = len(extraction.pages)
    document.page_basis = extraction.page_basis
    document.chunk_count = len(rows)
    document.status = DocumentStatus.READY.value
    document.processed_at = utcnow()
    db.commit()  # step 3
    logger.info("Document %s indexed: %d pages, %d chunks", document.id, len(extraction.pages), len(rows))


def _fail(
    db: Session, vector_store: VectorStore, owner_id: uuid.UUID, document_id: uuid.UUID, message: str
) -> None:
    db.rollback()  # discard half-written chunk rows
    try:
        vector_store.delete_document(owner_id, document_id)  # remove any vectors already written
    except VectorStoreError:
        logger.warning("Could not clean up vectors for failed document %s", document_id)
    document = db.get(Document, document_id)
    if document is None:
        return
    # A failed document owns no chunks and no vectors (also true when re-processing failed
    # after the previous version's vectors were already replaced).
    db.execute(delete(Chunk).where(Chunk.document_id == document_id))
    document.status = DocumentStatus.FAILED.value
    document.error_message = message
    document.chunk_count = 0
    db.commit()
