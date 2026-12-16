"""Cross-encoder reranking: a slower, more accurate second opinion on a short candidate list.

Why rerank?  The first stage (embeddings, BM25) must scan *every* chunk, so it compares the query
and a chunk only indirectly: the embedding of the query against a precomputed embedding of the
chunk ("bi-encoder"). That is fast but lossy. A cross-encoder instead reads the query and the chunk
*together* in one forward pass, so every query word can attend to every chunk word. It is far more
accurate but far too slow to run over the whole library, so it only reorders the ~20 candidates the
first stage produced:  retrieve broadly and cheaply, then judge narrowly and carefully.

Scores are the model's raw logits: higher means more relevant, they are comparable between
chunks *for the same query*, and they are not probabilities (they can be negative). Phase 6 uses
them to decide whether the evidence is strong enough to answer at all.

The chunk text is just data fed to a scoring model, not instructions to a language model, so text
inside a document cannot "talk to" the reranker.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Sequence
from functools import lru_cache
from typing import Protocol

from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)


class RerankerError(Exception):
    """The reranking model could not be loaded or run (message is safe to surface)."""


class Reranker(Protocol):
    model_name: str

    def score(self, query: str, passages: Sequence[str]) -> list[float]:
        """Relevance of each passage to the query, in the same order. Higher = more relevant."""
        ...


class CrossEncoderReranker:
    def __init__(self, model_name: str, batch_size: int = 16, max_length: int = 512) -> None:
        self.model_name = model_name
        self._batch_size = batch_size
        self._max_length = max_length
        self._model = None
        self._lock = threading.Lock()

    def _load(self):
        if self._model is None:
            with self._lock:
                if self._model is None:
                    from sentence_transformers import CrossEncoder  # heavy import, only when needed

                    logger.info("Loading reranker model %s", self.model_name)
                    self._model = CrossEncoder(self.model_name, max_length=self._max_length)
        return self._model

    def score(self, query: str, passages: Sequence[str]) -> list[float]:
        if not passages:
            return []
        try:
            model = self._load()
            scores = model.predict(
                [(query, passage) for passage in passages],
                batch_size=self._batch_size,
                show_progress_bar=False,
            )
        except Exception as exc:  # noqa: BLE001 - model/IO errors vary; never leak details or text
            raise RerankerError("The reranking model could not be run.") from exc
        return [float(s) for s in scores]


@lru_cache
def _build_reranker(model_name: str, batch_size: int, max_length: int) -> Reranker:
    return CrossEncoderReranker(model_name, batch_size, max_length)


def get_reranker(settings: Settings | None = None) -> Reranker:
    """One shared reranker per configuration (the model is loaded once per process)."""
    s = settings or get_settings()
    return _build_reranker(s.reranker_model, s.rerank_batch_size, s.rerank_max_length)
