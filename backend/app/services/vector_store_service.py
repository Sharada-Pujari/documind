"""Qdrant-backed vector index for document chunks.

Role in the architecture: PostgreSQL is the source of truth for chunks; Qdrant is a derived
index that can always be rebuilt from it (see ``scripts/reindex.py``). Each Qdrant *point*
is one chunk: its embedding plus a payload with everything retrieval and citation need.

Security by construction: ``search`` *requires* an ``owner_id`` and always adds it to the
Qdrant filter. The filter is evaluated inside the vector search, so another user's chunks
are never scored, ranked or returned (filtering after retrieval would risk leaking them
through top-K effects, caching or bugs).
"""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from qdrant_client import QdrantClient
from qdrant_client import models as qm

from app.core.config import Settings, get_settings
from app.database.qdrant import get_qdrant_client

logger = logging.getLogger(__name__)

_INDEXED_FIELDS = ("owner_id", "document_id")


class VectorStoreError(Exception):
    """User-safe vector store failure (never carries URLs, keys or document text)."""


@dataclass(frozen=True)
class VectorPoint:
    id: uuid.UUID  # the chunk's primary key, so Postgres and Qdrant share one identifier
    vector: list[float]
    payload: dict[str, Any]


@dataclass(frozen=True)
class SearchHit:
    chunk_id: str
    score: float  # cosine similarity: higher is more similar (max 1.0)
    payload: dict[str, Any]


def _owner_condition(owner_id: uuid.UUID) -> qm.FieldCondition:
    return qm.FieldCondition(key="owner_id", match=qm.MatchValue(value=str(owner_id)))


class VectorStore:
    def __init__(self, client: QdrantClient, collection: str, dimension: int, upsert_batch: int = 128) -> None:
        self._client = client
        self._collection = collection
        self._dimension = dimension
        self._upsert_batch = upsert_batch
        self._ready = False
        self._known_to_exist = False  # remembers a positive answer to save a network round trip
        self._lock = threading.Lock()

    @property
    def collection(self) -> str:
        return self._collection

    # ------------------------------------------------------------ collection
    def _collection_exists(self) -> bool:
        """Does the collection exist? A positive answer is cached for the process lifetime: it
        saves one request per search, and if the collection is dropped behind our back the next
        query fails, which resets the cache (see ``_forget``)."""
        if self._known_to_exist:
            return True
        self._known_to_exist = bool(self._client.collection_exists(self._collection))
        return self._known_to_exist

    def _forget(self) -> None:
        self._known_to_exist = False
        self._ready = False

    def ensure_collection(self) -> None:
        """Create the collection (cosine distance) and payload indexes if missing.

        Safe to call repeatedly. Fails loudly if an existing collection was created for a
        different vector size, e.g. after switching embedding models without re-indexing.
        """
        if self._ready:
            return
        with self._lock:
            if self._ready:
                return
            try:
                if not self._client.collection_exists(self._collection):
                    self._client.create_collection(
                        self._collection,
                        vectors_config=qm.VectorParams(size=self._dimension, distance=qm.Distance.COSINE),
                    )
                    logger.info("Created Qdrant collection %s (dim=%d)", self._collection, self._dimension)
                else:
                    self._check_dimension()
                for field in _INDEXED_FIELDS:  # keyword indexes make the mandatory filters fast
                    self._client.create_payload_index(
                        self._collection, field_name=field, field_schema=qm.PayloadSchemaType.KEYWORD
                    )
            except VectorStoreError:
                raise
            except Exception as exc:  # noqa: BLE001
                raise VectorStoreError("The vector store is unavailable.") from exc
            self._ready = True
            self._known_to_exist = True

    def _check_dimension(self) -> None:
        params = self._client.get_collection(self._collection).config.params.vectors
        size = params.size if isinstance(params, qm.VectorParams) else None
        if size is not None and size != self._dimension:
            raise VectorStoreError(
                f"Collection '{self._collection}' holds {size}-dimensional vectors but the embedding "
                f"model produces {self._dimension}. Use a new QDRANT_COLLECTION and re-index."
            )

    # --------------------------------------------------------------- writes
    def upsert(self, points: Sequence[VectorPoint]) -> None:
        """Insert or overwrite points (idempotent: same chunk id -> same point)."""
        self.ensure_collection()
        try:
            for start in range(0, len(points), self._upsert_batch):
                batch = points[start : start + self._upsert_batch]
                self._client.upsert(
                    self._collection,
                    points=[qm.PointStruct(id=str(p.id), vector=p.vector, payload=p.payload) for p in batch],
                    wait=True,  # return only once the points are searchable
                )
        except Exception as exc:  # noqa: BLE001
            raise VectorStoreError("Could not write vectors to the vector store.") from exc

    def delete_document(self, owner_id: uuid.UUID, document_id: uuid.UUID) -> None:
        """Remove every vector of one document. Filtering on the owner as well means a
        bug can never delete another user's data."""
        try:
            if not self._collection_exists():
                return
            self._client.delete(
                self._collection,
                points_selector=qm.FilterSelector(
                    filter=qm.Filter(
                        must=[
                            _owner_condition(owner_id),
                            qm.FieldCondition(key="document_id", match=qm.MatchValue(value=str(document_id))),
                        ]
                    )
                ),
                wait=True,
            )
        except Exception as exc:  # noqa: BLE001
            self._forget()
            raise VectorStoreError("Could not delete vectors from the vector store.") from exc

    # ---------------------------------------------------------------- reads
    def count(self, owner_id: uuid.UUID, document_id: uuid.UUID | None = None) -> int:
        must = [_owner_condition(owner_id)]
        if document_id is not None:
            must.append(qm.FieldCondition(key="document_id", match=qm.MatchValue(value=str(document_id))))
        try:
            if not self._collection_exists():
                return 0
            return self._client.count(self._collection, count_filter=qm.Filter(must=must), exact=True).count
        except Exception as exc:  # noqa: BLE001
            self._forget()
            raise VectorStoreError("Could not query the vector store.") from exc

    def search(
        self,
        vector: list[float],
        owner_id: uuid.UUID,
        limit: int,
        document_ids: Sequence[uuid.UUID] | None = None,
    ) -> list[SearchHit]:
        """k-nearest-neighbour search restricted to one user's documents.

        ``document_ids=None`` means "all of the owner's documents"; an *empty* sequence
        means "none" (the user filtered everything out) and returns no results.
        """
        if document_ids is not None and len(document_ids) == 0:
            return []
        must = [_owner_condition(owner_id)]
        if document_ids is not None:
            must.append(
                qm.FieldCondition(key="document_id", match=qm.MatchAny(any=[str(d) for d in document_ids]))
            )
        try:
            if not self._collection_exists():
                return []
            response = self._client.query_points(
                self._collection,
                query=vector,
                query_filter=qm.Filter(must=must),
                limit=limit,
                with_payload=True,
            )
        except Exception as exc:  # noqa: BLE001
            self._forget()
            raise VectorStoreError("Could not query the vector store.") from exc
        return [SearchHit(str(p.id), p.score, dict(p.payload or {})) for p in response.points]


def chunk_payload(
    *,
    chunk_id: uuid.UUID,
    document_id: uuid.UUID,
    owner_id: uuid.UUID,
    document_name: str,
    chunk_index: int,
    page_start: int,
    page_end: int,
    text: str,
    section: str | None,
    page_basis: str | None,
    embedding_model: str,
    document_version: int,
) -> dict[str, Any]:
    """Payload stored with each vector. The chunk text is duplicated here so retrieval can
    return citations without a Postgres round trip; Postgres remains the source of truth."""
    return {
        "chunk_id": str(chunk_id),
        "document_id": str(document_id),
        "owner_id": str(owner_id),
        "document_name": document_name,
        "chunk_index": chunk_index,
        "page_start": page_start,
        "page_end": page_end,
        "section": section,
        "page_basis": page_basis,
        "text": text,
        "embedding_model": embedding_model,
        "document_version": document_version,
    }


@lru_cache
def _build_store(collection: str, dimension: int, batch: int) -> VectorStore:
    return VectorStore(get_qdrant_client(), collection, dimension, batch)


def get_vector_store(settings: Settings | None = None) -> VectorStore:
    s = settings or get_settings()
    return _build_store(s.qdrant_collection, s.embedding_dimension, s.qdrant_upsert_batch)
