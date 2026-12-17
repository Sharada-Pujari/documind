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


class FakeReranker:
    """Deterministic stand-in for the cross-encoder: counts distinct query words found in the passage.
    Records every call so tests can see exactly which passages the reranker was shown."""

    model_name = "fake-overlap-reranker"

    def __init__(self) -> None:
        self.calls: list[tuple[str, list[str]]] = []

    def score(self, query: str, passages) -> list[float]:
        self.calls.append((query, list(passages)))
        wanted = set(re.findall(r"[a-z0-9]+", query.lower()))
        return [float(len(wanted & set(re.findall(r"[a-z0-9]+", p.lower())))) for p in passages]


class ExplodingReranker(FakeReranker):
    def score(self, query: str, passages) -> list[float]:
        from app.services.reranker_service import RerankerError

        raise RerankerError("The reranking model could not be run.")


class FakeLLM:
    """Scripted language model. ``reply`` is a string or a function (system, user) -> string.
    Records every call so tests can inspect exactly what the model was shown."""

    provider = "fake"
    model = "fake-llm"

    def __init__(self, reply="INSUFFICIENT_EVIDENCE", finish_reason: str | None = "stop") -> None:
        self.reply = reply
        self.finish_reason = finish_reason
        self.calls: list[tuple[str, str]] = []

    def generate(self, system: str, user: str):
        from app.services.llm_service import LLMResult

        self.calls.append((system, user))
        text = self.reply(system, user) if callable(self.reply) else self.reply
        return LLMResult(
            text=text, provider=self.provider, model=self.model,
            input_tokens=len(user) // 4, output_tokens=len(text) // 4, finish_reason=self.finish_reason,
        )


    def stream(self, system: str, user: str):
        """Deltas of the scripted reply (word by word), then the final result, like the real clients."""
        result = self.generate(system, user)
        words = result.text.split(" ")
        for i, word in enumerate(words):
            yield word if i == len(words) - 1 else word + " "
        yield result


class FailingLLM(FakeLLM):
    def generate(self, system: str, user: str):
        from app.services.llm_service import LLMError

        self.calls.append((system, user))
        raise LLMError("The language model took too long to respond.")

    def stream(self, system: str, user: str):
        return self.generate(system, user)


class MidStreamFailingLLM(FakeLLM):
    """Delivers a few words, then the connection 'drops'."""

    def stream(self, system: str, user: str):
        from app.services.llm_service import LLMError

        self.calls.append((system, user))
        yield "Partial "
        raise LLMError("The language model could not be reached.")
