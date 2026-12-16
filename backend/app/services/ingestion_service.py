"""Background ingestion: extract -> clean -> chunk -> persist, with status tracking.

Runs outside the HTTP request (FastAPI ``BackgroundTasks``) so uploads return immediately.
It opens its *own* database session because the request's session is closed by then.

Phase 3 will insert the embedding + Qdrant upsert step between chunking and the final
``READY`` transition, so "ready" will mean "searchable".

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
from app.services.extraction_service import ExtractionError, extract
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
) -> None:
    with session_factory() as db:
        document = db.get(Document, document_id)
        if document is None:  # deleted between upload and processing
            return

        document.status = DocumentStatus.PROCESSING.value
        document.error_message = None
        db.commit()

        try:
            _run_pipeline(db, document, settings)
        except (ExtractionError, IngestionError) as exc:
            logger.warning("Document %s failed: %s", document_id, exc)
            _mark_failed(db, document_id, str(exc))
        except Exception as exc:  # noqa: BLE001 - background job must never crash silently
            logger.error(
                "Document %s failed unexpectedly (%s)",
                document_id,
                type(exc).__name__,
                exc_info=settings.app_env == "development",
            )
            _mark_failed(db, document_id, "Unexpected error while processing the document.")


def _run_pipeline(db: Session, document: Document, settings: Settings) -> None:
    path = settings.upload_dir.resolve() / document.storage_path
    if not path.exists():
        raise IngestionError("The stored file is missing.")

    extraction = extract(path, document.file_type, settings.pseudo_page_chars)
    pages = clean_pages(extraction.pages)
    text_chunks = chunk_pages(pages, settings.chunk_size, settings.chunk_overlap)
    if not text_chunks:
        raise IngestionError("The document contained no usable text after cleaning.")

    # Re-processing replaces earlier chunks instead of duplicating them.
    db.execute(delete(Chunk).where(Chunk.document_id == document.id))
    db.add_all(
        Chunk(
            id=uuid.uuid4(),
            document_id=document.id,
            owner_id=document.owner_id,
            document_name=document.filename,
            chunk_index=c.index,
            text=c.text,
            page_start=c.page_start,
            page_end=c.page_end,
            extra={
                "page_basis": extraction.page_basis,
                "section": c.section,
                "char_count": len(c.text),
                "document_version": document.version,
            },
        )
        for c in text_chunks
    )
    document.page_count = len(extraction.pages)
    document.page_basis = extraction.page_basis
    document.chunk_count = len(text_chunks)
    document.status = DocumentStatus.READY.value
    document.processed_at = utcnow()
    db.commit()
    logger.info(
        "Document %s processed: %d pages, %d chunks", document.id, len(extraction.pages), len(text_chunks)
    )


def _mark_failed(db: Session, document_id: uuid.UUID, message: str) -> None:
    db.rollback()  # discard any half-written chunks from the failed attempt
    document = db.get(Document, document_id)
    if document is None:
        return
    document.status = DocumentStatus.FAILED.value
    document.error_message = message
    document.chunk_count = 0
    db.commit()
