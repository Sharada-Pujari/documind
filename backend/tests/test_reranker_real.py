"""The REAL cross-encoder and the full hybrid pipeline (BGE embeddings + BM25 + RRF + rerank).

Needs the two models (cached after the first download); skipped with ``-m "not model"``.
"""

from __future__ import annotations

import pytest
from qdrant_client import QdrantClient

from app.services.embedding_service import SentenceTransformerEmbedder
from app.services.reranker_service import CrossEncoderReranker
from app.services.vector_store_service import VectorStore
from tests.helpers import EXPENSE_POLICY_TEXT, LEAVE_POLICY_TEXT, upload_text

pytestmark = pytest.mark.model

EMBED_MODEL = "BAAI/bge-small-en-v1.5"
RERANK_MODEL = "cross-encoder/ms-marco-MiniLM-L-6-v2"
INSTRUCTION = "Represent this sentence for searching relevant passages: "

ANNUAL = "Employees receive 24 days of paid annual leave per calendar year. Leave accrues monthly."
CARRY = "Unused annual leave days may be carried into the next year. Carried-forward days must be used by March."
SICK = "Employees receive 12 days of paid sick leave per year. A medical certificate is required after three days."
EXPENSE = "Hotel stays are reimbursed up to 150 euros per night when booked through the company portal."


@pytest.fixture(scope="module")
def real_reranker() -> CrossEncoderReranker:
    model = CrossEncoderReranker(RERANK_MODEL)
    try:
        model.score("warm-up", ["warm-up"])
    except Exception as exc:  # noqa: BLE001 - offline machine without a cached model
        pytest.skip(f"reranker model unavailable: {type(exc).__name__}")
    return model


@pytest.fixture(scope="module")
def real_embedder() -> SentenceTransformerEmbedder:
    emb = SentenceTransformerEmbedder(EMBED_MODEL, 384, batch_size=8, query_instruction=INSTRUCTION)
    try:
        emb.embed_documents(["warm-up"])
    except OSError as exc:
        pytest.skip(f"embedding model unavailable: {type(exc).__name__}")
    return emb


# Overriding the shared fixtures makes the `client` fixture run the real models.
@pytest.fixture
def embedder(real_embedder):
    return real_embedder


@pytest.fixture
def reranker(real_reranker):
    return real_reranker


@pytest.fixture
def vector_store() -> VectorStore:
    return VectorStore(QdrantClient(":memory:"), "rerank_real_chunks", 384, upsert_batch=16)


# ------------------------------------------------------------- the model itself
def test_cross_encoder_puts_the_answering_passage_first_and_the_unrelated_one_last(real_reranker):
    query = "How many days of annual leave do employees get?"
    scores = real_reranker.score(query, [CARRY, EXPENSE, ANNUAL, SICK])
    by_text = dict(zip(["carry", "expense", "annual", "sick"], scores, strict=True))
    assert max(by_text, key=by_text.get) == "annual"
    assert min(by_text, key=by_text.get) == "expense"


def test_the_near_miss_that_fooled_dense_retrieval_is_ranked_below_the_answer(real_reranker):
    # In Phase 3/4 the bi-encoder scored the carry-forward chunk (0.674) above the answer chunk (0.663).
    query = "How many vacation days do employees get each year?"
    carry, annual = real_reranker.score(query, [CARRY, ANNUAL])
    assert annual > carry


def test_a_passage_scores_the_same_regardless_of_its_neighbours(real_reranker):
    query = "sick leave certificate"
    alone = real_reranker.score(query, [SICK])[0]
    in_batch = real_reranker.score(query, [EXPENSE, SICK, ANNUAL])[1]
    assert alone == pytest.approx(in_batch, abs=1e-3)


def test_no_passages_means_no_scores(real_reranker):
    assert real_reranker.score("anything", []) == []


# --------------------------------------------------------- the whole pipeline
@pytest.fixture
def library(client, alice):
    upload_text(client, alice, "leave.txt", LEAVE_POLICY_TEXT)
    upload_text(client, alice, "expenses.txt", EXPENSE_POLICY_TEXT)


def hybrid(client, headers, query, **extra):
    res = client.post("/api/search", headers=headers, json={"query": query, "mode": "hybrid", "top_k": 3, **extra})
    assert res.status_code == 200, res.text
    return res.json()


def test_hybrid_answers_a_synonym_question_at_rank_one(client, alice, library):
    body = hybrid(client, alice, "How many vacation days do staff get?")
    assert body["retrieval"]["reranked"] is True
    assert "24 days of paid annual leave" in body["results"][0]["text"]


def test_hybrid_keeps_the_sick_leave_text_among_its_top_two_for_a_pure_paraphrase(client, alice, library):
    # No word is shared with the policy ("ill" vs "sick"). The test chunker also splits the sick-leave
    # section across two chunks, and the cross-encoder scores them almost equally (measured -4.71 vs
    # -4.70), so rank 1 is a coin flip here. What must hold is that the evidence is in the top two.
    results = hybrid(client, alice, "How long can I stay home when I am ill?", top_k=2)["results"]
    assert any("sick leave" in r["text"].lower() or "medical certificate" in r["text"].lower() for r in results)


def test_hybrid_keeps_the_exact_code_that_keyword_search_is_good_at(client, alice, library):
    top = hybrid(client, alice, "EXP-4417")["results"][0]
    assert top["document_name"] == "expenses.txt" and "EXP-4417" in top["text"]


def test_hybrid_reports_how_each_retriever_ranked_the_winner(client, alice, library):
    top = hybrid(client, alice, "How many vacation days do staff get?")["results"][0]
    assert top["dense_rank"] is not None  # semantic search found it ("vacation" ~ "annual leave")
    assert top["rerank_score"] is not None and top["fused_score"] > 0
