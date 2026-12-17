"""A cache of finished answers, built so that a stale or foreign answer cannot be served.

Asking the same question twice should not pay for retrieval, reranking and a language-model call twice. But a
cache in front of a *multi-user* RAG system is dangerous if the key is wrong, so the key is the whole point:

    key = hash( user id, normalised question, the user's documents in scope AS (id, version, content hash),
                top_k, model and sampling settings, retrieval settings, evidence-gate threshold, prompt text )

Consequences (each one is a test):
* **User isolation**: the user id is in the key, so a question can never be answered from another user's entry.
* **Document changes invalidate**: uploading, deleting or re-indexing a document changes the (id, version, hash)
  list, so the key changes and the old entry is simply never looked up again.
* **Permission changes invalidate**: the documents in scope are only those the user may read, so granting or
  revoking access changes the key.
* **Deleting a document also clears** the cache (``clear``), so text from a deleted document does not linger in
  memory for the rest of the TTL.
* **Settings changes invalidate**: switching model, threshold, prompt or retrieval parameters changes the key.
* **Only successful model answers are cached.** Errors (model down, store down) raise before ``put``, and gate
  refusals (which cost no model call) are recomputed every time.

It is an in-process LRU with a TTL (see ``ratelimit`` for the same multi-worker caveat). Nothing here logs a
question or an answer.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.document import Document, DocumentStatus
from app.schemas.chat import ChatResponse
from app.services.answer_service import SYSTEM_PROMPT


class AnswerCache:
    def __init__(self, max_entries: int, ttl_seconds: float, clock: Callable[[], float] = time.monotonic) -> None:
        self.max_entries = max_entries
        self.ttl = ttl_seconds
        self._clock = clock
        self._entries: OrderedDict[str, tuple[float, uuid.UUID, ChatResponse]] = OrderedDict()
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0

    @property
    def enabled(self) -> bool:
        return self.max_entries > 0

    def get(self, key: str) -> ChatResponse | None:
        if not self.enabled:
            return None
        now = self._clock()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None or entry[0] <= now:
                if entry is not None:
                    del self._entries[key]
                self.misses += 1
                return None
            self._entries.move_to_end(key)
            self.hits += 1
            return entry[2].model_copy(deep=True)  # a copy: callers may edit it without touching the cache

    def put(self, owner_id: uuid.UUID, key: str, value: ChatResponse) -> None:
        if not self.enabled:
            return
        with self._lock:
            self._entries[key] = (self._clock() + self.ttl, owner_id, value.model_copy(deep=True))
            self._entries.move_to_end(key)
            while len(self._entries) > self.max_entries:
                self._entries.popitem(last=False)

    def clear(self) -> int:
        """Drop everything (a document was deleted: its text must leave memory for every user)."""
        with self._lock:
            count = len(self._entries)
            self._entries.clear()
            return count

    def purge_owner(self, owner_id: uuid.UUID) -> int:
        with self._lock:
            doomed = [k for k, (_, owner, _) in self._entries.items() if owner == owner_id]
            for k in doomed:
                del self._entries[k]
            return len(doomed)

    def __len__(self) -> int:
        return len(self._entries)


def normalise_question(question: str) -> str:
    return re.sub(r"\s+", " ", question).strip().casefold()


def scope_fingerprint(db: Session, document_ids: Sequence[uuid.UUID]) -> list[list[str | int]]:
    """The READY documents the question may search, as ``[id, version, content_hash]`` sorted by id.

    ``document_ids`` is the already-authorised list (``rag_service.resolve_documents``). Because the key includes
    this list, a permission change (a document added to or removed from what the user may read) changes the key
    and a stale answer written under the old permissions can never be served under the new ones."""
    if not document_ids:
        return []
    query = select(Document.id, Document.version, Document.content_hash).where(
        Document.status == DocumentStatus.READY.value, Document.id.in_(list(document_ids))
    )
    rows = db.execute(query).all()
    return sorted([[str(i), v, h] for i, v, h in rows])


def prompt_fingerprint() -> str:
    return hashlib.sha256(SYSTEM_PROMPT.encode()).hexdigest()[:16]


def cache_key(owner_id: uuid.UUID, question: str, scope: list, top_k: int, settings: Settings) -> str:
    material = {
        "owner": str(owner_id),
        "question": normalise_question(question),
        "scope": scope,
        "top_k": top_k,
        "llm": [settings.llm_provider, settings.llm_model, settings.llm_temperature, settings.llm_max_output_tokens],
        "retrieval": [
            settings.embedding_model, settings.reranker_model, settings.rrf_k,
            settings.dense_candidates, settings.bm25_candidates, settings.rerank_candidates,
        ],
        "gate": settings.min_rerank_score,
        "context": settings.max_context_chars,
        "prompt": prompt_fingerprint(),
    }
    return hashlib.sha256(json.dumps(material, sort_keys=True).encode()).hexdigest()
