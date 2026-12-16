"""Rebuild chunks and vectors for existing documents from their stored files.

When to use it:
* after upgrading from a phase that did not embed documents (default mode picks those up),
* after changing EMBEDDING_MODEL, CHUNK_SIZE or CHUNK_OVERLAP (use --all),
* to repair a Qdrant collection that was lost or emptied (PostgreSQL + files are the truth).

Each processed document gets ``version + 1`` so anything cached against the old content is
invalidated.

Usage (from backend/):
    python -m scripts.reindex                # only documents that are not properly indexed
    python -m scripts.reindex --all          # every document
    python -m scripts.reindex --document-id <uuid>
"""

from __future__ import annotations

import argparse
import logging
import sys
import uuid

from sqlalchemy import select

from app.core.config import get_settings
from app.database.postgres import get_session_factory
from app.models.document import Chunk, Document, DocumentStatus
from app.services.embedding_service import get_embedder
from app.services.ingestion_service import process_document
from app.services.vector_store_service import get_vector_store


def needs_indexing(document: Document, unembedded_chunks: int) -> bool:
    return document.status != DocumentStatus.READY.value or unembedded_chunks > 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--all", action="store_true", help="re-index every document")
    parser.add_argument("--document-id", type=uuid.UUID, help="re-index a single document")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.WARNING)
    settings = get_settings()
    factory = get_session_factory()
    embedder = get_embedder(settings)
    store = get_vector_store(settings)

    with factory() as db:
        documents = list(db.scalars(select(Document).order_by(Document.created_at)))
        unembedded = {
            d.id: db.scalar(
                select(Chunk.id).where(Chunk.document_id == d.id, Chunk.embedding_model.is_(None)).limit(1)
            )
            is not None
            for d in documents
        }

    selected = [
        d
        for d in documents
        if (args.document_id is None or d.id == args.document_id)
        and (args.all or args.document_id is not None or needs_indexing(d, int(unembedded[d.id])))
    ]
    print(f"{len(selected)} of {len(documents)} document(s) to index")

    failures = 0
    for document in selected:
        process_document(document.id, factory, settings, embedder, store, bump_version=True)
        with factory() as db:
            current = db.get(Document, document.id)
            print(f"  {current.filename:40} {current.status:7} chunks={current.chunk_count} v{current.version}"
                  + (f"  ERROR: {current.error_message}" if current.error_message else ""))
            failures += current.status != DocumentStatus.READY.value
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
