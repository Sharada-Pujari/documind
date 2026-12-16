"""The two retrievers through the real API with the REAL embedding model.

These tests demonstrate *why* both retrievers exist: each is strong exactly where the other is weak.
They need the BGE model (cached after the first download) and are skipped with ``-m "not model"``.
"""

from __future__ import annotations

import pytest
from qdrant_client import QdrantClient

from app.services.embedding_service import SentenceTransformerEmbedder
from app.services.vector_store_service import VectorStore
from tests.helpers import EXPENSE_POLICY_TEXT, LEAVE_POLICY_TEXT, upload_text

pytestmark = pytest.mark.model

MODEL = "BAAI/bge-small-en-v1.5"
INSTRUCTION = "Represent this sentence for searching relevant passages: "


@pytest.fixture(scope="module")
def real_embedder() -> SentenceTransformerEmbedder:
    emb = SentenceTransformerEmbedder(MODEL, 384, batch_size=8, query_instruction=INSTRUCTION)
    try:
        emb.embed_documents(["warm-up"])
    except OSError as exc:
        pytest.skip(f"embedding model unavailable: {type(exc).__name__}")
    return emb


# Overriding the shared fixtures of the same name makes the `client` fixture use the real model.
@pytest.fixture
def embedder(real_embedder):
    return real_embedder


@pytest.fixture
def vector_store() -> VectorStore:
    return VectorStore(QdrantClient(":memory:"), "real_test_chunks", 384, upsert_batch=16)


@pytest.fixture
def library(client, alice):
    upload_text(client, alice, "leave.txt", LEAVE_POLICY_TEXT)
    upload_text(client, alice, "expenses.txt", EXPENSE_POLICY_TEXT)


def run(client, headers, query, mode, top_k=3):
    res = client.post("/api/search", headers=headers, json={"query": query, "mode": mode, "top_k": top_k})
    assert res.status_code == 200, res.text
    return res.json()["results"]


def test_semantic_understands_a_synonym_that_keyword_search_cannot(client, alice, library):
    # The documents say "annual leave" and never "vacation": a word-matcher has nothing to match.
    assert run(client, alice, "vacation", "keyword", top_k=5) == []
    top = run(client, alice, "How many vacation days do staff get?", "semantic", top_k=2)
    assert any("24 days of paid annual leave" in r["text"] for r in top)


def test_semantic_matches_a_paraphrase_with_no_shared_content_words(client, alice, library):
    top = run(client, alice, "What happens to my pay when I am unwell and cannot come in?", "semantic", top_k=2)
    assert any("sick leave" in r["text"].lower() for r in top)


def test_keyword_pins_an_exact_code_to_rank_one(client, alice, library):
    top = run(client, alice, "EXP-4417", "keyword", top_k=3)
    assert top[0]["document_name"] == "expenses.txt" and "EXP-4417" in top[0]["text"]
    assert len(top) == 1  # no other chunk contains the code


def test_keyword_pins_an_exact_number_that_embeddings_treat_loosely(client, alice, library):
    top = run(client, alice, "26 weeks", "keyword", top_k=3)
    assert "26 weeks" in top[0]["text"]
