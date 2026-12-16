"""Fast, deterministic stand-ins used by plumbing tests (the real model is tested separately)."""

from __future__ import annotations

import hashlib
import math
import re

FAKE_DIM = 128


class FakeEmbedder:
    """Hashed bag-of-words: texts sharing words get similar vectors, so ranking is
    predictable without loading a neural network."""

    model_name = "fake-hash-embedder"
    dimension = FAKE_DIM

    def __init__(self) -> None:
        self.document_calls: list[list[str]] = []

    def _vector(self, text: str) -> list[float]:
        vec = [0.0] * self.dimension
        for token in re.findall(r"[a-z0-9]+", text.lower()):
            vec[int(hashlib.md5(token.encode()).hexdigest(), 16) % self.dimension] += 1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        if norm == 1.0 and not any(vec):
            vec[0] = 1.0
        return [v / norm for v in vec]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        self.document_calls.append(list(texts))
        return [self._vector(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vector(text)


class ExplodingEmbedder(FakeEmbedder):
    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        raise RuntimeError("simulated model failure with secret detail")
