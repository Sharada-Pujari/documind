"""Text -> vector embeddings (BAAI/bge-small-en-v1.5 by default).

How it fits RAG: an embedding model maps text to a point in a 384-dimensional space where
texts with similar *meaning* land close together. Chunks are embedded once at ingestion;
a question is embedded at query time with the same model; nearest chunks to the question
are the semantic matches.

Two details that matter:
* Vectors are L2-normalised, so cosine similarity equals the dot product and Qdrant's
  cosine distance is exact.
* BGE is asymmetric: *queries* get an instruction prefix, *documents* do not.
"""

from __future__ import annotations

import logging
import threading
from functools import lru_cache
from typing import Protocol

from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)


class Embedder(Protocol):
    """What the rest of the app needs from an embedding model (tests supply a fake)."""

    model_name: str
    dimension: int

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


class EmbeddingDimensionMismatch(RuntimeError):
    pass


class SentenceTransformerEmbedder:
    """Lazily loads the model on first use (loading takes seconds and is wasted work for
    requests that never embed anything) and is safe to share between threads."""

    def __init__(
        self,
        model_name: str,
        dimension: int,
        batch_size: int = 32,
        query_instruction: str = "",
    ) -> None:
        self.model_name = model_name
        self.dimension = dimension
        self._batch_size = batch_size
        # .env parsers trim trailing spaces, so normalise: instruction + exactly one space + query.
        self._query_instruction = query_instruction.strip() + " " if query_instruction.strip() else ""
        self._model = None
        self._lock = threading.Lock()

    def _get_model(self):
        if self._model is None:
            with self._lock:
                if self._model is None:  # double-checked: another thread may have loaded it
                    from sentence_transformers import SentenceTransformer

                    logger.info("Loading embedding model %s", self.model_name)
                    model = SentenceTransformer(self.model_name)
                    # Renamed in sentence-transformers 5.x; support both spellings.
                    get_dim = getattr(model, "get_embedding_dimension", None) or model.get_sentence_embedding_dimension
                    actual = get_dim()
                    if actual != self.dimension:
                        raise EmbeddingDimensionMismatch(
                            f"{self.model_name} produces {actual}-dimensional vectors but "
                            f"EMBEDDING_DIMENSION is {self.dimension}."
                        )
                    self._model = model
        return self._model

    def _encode(self, texts: list[str]) -> list[list[float]]:
        vectors = self._get_model().encode(
            texts,
            batch_size=self._batch_size,
            normalize_embeddings=True,
            show_progress_bar=False,
            convert_to_numpy=True,
        )
        return vectors.tolist()

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        return self._encode(texts)

    def embed_query(self, text: str) -> list[float]:
        return self._encode([self._query_instruction + text])[0]


@lru_cache
def _build_embedder(model_name: str, dimension: int, batch_size: int, instruction: str) -> Embedder:
    return SentenceTransformerEmbedder(model_name, dimension, batch_size, instruction)


def get_embedder(settings: Settings | None = None) -> Embedder:
    """One shared embedder per configuration: the model is loaded once per process."""
    s = settings or get_settings()
    return _build_embedder(
        s.embedding_model, s.embedding_dimension, s.embedding_batch_size, s.embedding_query_instruction
    )
