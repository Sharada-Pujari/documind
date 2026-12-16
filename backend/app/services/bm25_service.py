"""BM25 keyword search: an in-memory inverted index plus a per-user, version-aware cache.

Why BM25 next to embeddings?  Embeddings match *meaning* ("vacation" ~ "annual leave") but are
fuzzy on rare exact strings: numbers, names, codes, clause ids. BM25 matches *words* exactly
and rewards rare words, so it is strong precisely where embeddings are weak. Phase 5 fuses the two.

The score of a chunk d for a query q (Okapi BM25, Lucene-style IDF):

    score(d, q) = sum over query terms t in d of
                  idf(t) * tf(t,d) * (k1 + 1) / ( tf(t,d) + k1 * (1 - b + b * |d| / avgdl) )

    idf(t) = ln( 1 + (N - df(t) + 0.5) / (df(t) + 0.5) )

* ``tf``   times t occurs in the chunk; saturates, so the 10th repeat adds little (k1).
* ``idf``  rare terms count more. The ``1 +`` inside the log keeps it positive even for a term
           present in every chunk (the classic formula can go negative).
* ``|d| / avgdl``  longer-than-average chunks are penalised (b = 0 disables, b = 1 is full).

Security: an index is built only from one owner's chunks and cached under that owner's id, so
one user's query can never score another user's text. The cache signature contains every
ready document's id and version, so uploading, deleting or re-processing a document makes the
next search rebuild the index: stale results are impossible.
"""

from __future__ import annotations

import logging
import math
import threading
import uuid
from collections import OrderedDict, defaultdict
from collections.abc import Collection, Sequence
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.models.document import Chunk, Document, DocumentStatus
from app.utils.tokenizer import tokenize

logger = logging.getLogger(__name__)


# --------------------------------------------------------------------------- index
class BM25Index:
    """Okapi BM25 over a fixed list of pre-tokenised documents. Immutable after construction."""

    def __init__(self, tokenized_docs: Sequence[Sequence[str]], k1: float = 1.5, b: float = 0.75) -> None:
        self.k1 = k1
        self.b = b
        self.size = len(tokenized_docs)
        self._lengths = [len(d) for d in tokenized_docs]
        self._avg_len = (sum(self._lengths) / self.size) if self.size else 0.0
        # term -> [(doc_index, term_frequency)]
        postings: dict[str, list[tuple[int, int]]] = defaultdict(list)
        for doc_index, tokens in enumerate(tokenized_docs):
            counts: dict[str, int] = defaultdict(int)
            for token in tokens:
                counts[token] += 1
            for term, tf in counts.items():
                postings[term].append((doc_index, tf))
        self._postings = dict(postings)

    def idf(self, term: str) -> float:
        df = len(self._postings.get(term, ()))
        return math.log(1.0 + (self.size - df + 0.5) / (df + 0.5))

    def score(
        self,
        query_tokens: Sequence[str],
        limit: int,
        allowed: Collection[int] | None = None,
    ) -> list[tuple[int, float]]:
        """Top ``limit`` ``(doc_index, score)`` pairs, best first.

        Only documents containing at least one query term get a score (BM25 is a lexical
        matcher: no shared word means no result). ``allowed`` restricts scoring to a subset
        of documents *before* ranking, so the limit is never wasted on excluded documents.
        Ties are broken by document order, which keeps results deterministic.
        """
        if limit <= 0 or not self.size:
            return []
        allowed_set = None if allowed is None else set(allowed)
        scores: dict[int, float] = defaultdict(float)
        for term in set(query_tokens):  # a repeated query word does not count twice
            postings = self._postings.get(term)
            if not postings:
                continue
            idf = self.idf(term)
            for doc_index, tf in postings:
                if allowed_set is not None and doc_index not in allowed_set:
                    continue
                norm = 1.0 - self.b + self.b * (self._lengths[doc_index] / self._avg_len)
                scores[doc_index] += idf * tf * (self.k1 + 1.0) / (tf + self.k1 * norm)
        ranked = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
        return ranked[:limit]


# ----------------------------------------------------------------- per-user corpus
@dataclass(frozen=True)
class ChunkRecord:
    """What retrieval needs to know about a chunk (mirrors the vector payload)."""

    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_name: str
    chunk_index: int
    page_start: int
    page_end: int
    section: str | None
    page_basis: str | None
    text: str


@dataclass(frozen=True)
class KeywordHit:
    chunk: ChunkRecord
    score: float


@dataclass(frozen=True)
class _Corpus:
    signature: tuple
    records: list[ChunkRecord]
    index: BM25Index
    by_document: dict[uuid.UUID, list[int]]  # document id -> positions in `records`


class KeywordSearcher:
    """Builds, caches and queries one BM25 index per user."""

    def __init__(self, k1: float = 1.5, b: float = 0.75, max_owners: int = 32) -> None:
        self._k1 = k1
        self._b = b
        self._max_owners = max_owners
        self._cache: OrderedDict[uuid.UUID, _Corpus] = OrderedDict()
        self._lock = threading.Lock()
        self.builds = 0  # how many times an index was (re)built; used by tests and diagnostics

    # ------------------------------------------------------------------ public
    def search(
        self,
        db: Session,
        owner_id: uuid.UUID,
        query: str,
        limit: int,
        document_ids: Sequence[uuid.UUID] | None = None,
    ) -> list[KeywordHit]:
        """BM25 search over one user's ready documents.

        ``document_ids=None`` means all of the user's documents; an empty sequence means none.
        IDF statistics come from the user's whole library even when a subset is selected, so a
        word's rarity does not change just because the user ticked fewer documents.
        """
        if document_ids is not None and len(document_ids) == 0:
            return []
        tokens = tokenize(query)
        if not tokens:
            return []
        corpus = self._corpus(db, owner_id)
        allowed: set[int] | None = None
        if document_ids is not None:
            allowed = {pos for doc_id in document_ids for pos in corpus.by_document.get(doc_id, ())}
        ranked = corpus.index.score(tokens, limit, allowed)
        return [KeywordHit(corpus.records[pos], score) for pos, score in ranked]

    def invalidate(self, owner_id: uuid.UUID) -> None:
        with self._lock:
            self._cache.pop(owner_id, None)

    # ----------------------------------------------------------------- internal
    def _signature(self, db: Session, owner_id: uuid.UUID) -> tuple:
        """Cheap fingerprint of "which documents, at which versions" the user has ready."""
        rows = db.execute(
            select(Document.id, Document.version)
            .where(Document.owner_id == owner_id, Document.status == DocumentStatus.READY.value)
            .order_by(Document.id)
        ).all()
        return (self._k1, self._b, tuple((str(doc_id), version) for doc_id, version in rows))

    def _corpus(self, db: Session, owner_id: uuid.UUID) -> _Corpus:
        signature = self._signature(db, owner_id)
        with self._lock:
            cached = self._cache.get(owner_id)
            if cached is not None and cached.signature == signature:
                self._cache.move_to_end(owner_id)
                return cached
        corpus = self._build(db, owner_id, signature)  # built outside the lock: it hits the database
        with self._lock:
            self._cache[owner_id] = corpus
            self._cache.move_to_end(owner_id)
            while len(self._cache) > self._max_owners:
                self._cache.popitem(last=False)
        return corpus

    def _build(self, db: Session, owner_id: uuid.UUID, signature: tuple) -> _Corpus:
        rows = db.execute(
            select(Chunk)
            .join(Document, Document.id == Chunk.document_id)
            # The owner filter is applied on BOTH tables, before anything is tokenised.
            .where(
                Chunk.owner_id == owner_id,
                Document.owner_id == owner_id,
                Document.status == DocumentStatus.READY.value,
            )
            .order_by(Chunk.document_id, Chunk.chunk_index)
        ).scalars()
        records: list[ChunkRecord] = []
        by_document: dict[uuid.UUID, list[int]] = defaultdict(list)
        tokenized: list[list[str]] = []
        for chunk in rows:
            section = (chunk.extra or {}).get("section")
            page_basis = (chunk.extra or {}).get("page_basis")
            by_document[chunk.document_id].append(len(records))
            records.append(
                ChunkRecord(
                    chunk_id=chunk.id,
                    document_id=chunk.document_id,
                    document_name=chunk.document_name,
                    chunk_index=chunk.chunk_index,
                    page_start=chunk.page_start,
                    page_end=chunk.page_end,
                    section=section,
                    page_basis=page_basis,
                    text=chunk.text,
                )
            )
            # The section heading is searchable too: "Sick Leave" should match that section's chunks.
            tokenized.append(tokenize(f"{section or ''} {chunk.text}"))
        self.builds += 1
        logger.info("Built BM25 index: owner=%s chunks=%d", owner_id, len(records))  # counts only
        return _Corpus(signature, records, BM25Index(tokenized, self._k1, self._b), dict(by_document))


_searcher: KeywordSearcher | None = None
_searcher_lock = threading.Lock()


def get_keyword_searcher(settings: Settings | None = None) -> KeywordSearcher:
    """Process-wide searcher (the per-user indexes live in its cache)."""
    global _searcher
    s = settings or get_settings()
    with _searcher_lock:
        if _searcher is None:
            _searcher = KeywordSearcher(s.bm25_k1, s.bm25_b, s.bm25_cache_owners)
        return _searcher
