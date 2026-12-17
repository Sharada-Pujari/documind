"""mode=hybrid through the API: provenance, reranking, degradation and what the reranker may see."""

from __future__ import annotations

import pytest

from app.api.deps import provide_reranker
from tests.fakes import ExplodingReranker
from tests.helpers import EXPENSE_POLICY_TEXT, LEAVE_POLICY_TEXT, grant, upload_text


def hybrid(client, headers, query, **extra):
    res = client.post("/api/search", headers=headers, json={"query": query, "mode": "hybrid", **extra})
    assert res.status_code == 200, res.text
    return res.json()


@pytest.fixture
def library(client, alice):
    return {
        "leave": upload_text(client, alice, "leave.txt", LEAVE_POLICY_TEXT),
        "expense": upload_text(client, alice, "expenses.txt", EXPENSE_POLICY_TEXT),
    }


def test_hybrid_returns_reranked_results_with_full_provenance(client, alice, library):
    body = hybrid(client, alice, "sick leave medical certificate", top_k=3)
    info = body["retrieval"]
    assert info["mode"] == "hybrid" and info["reranked"] is True and info["score_type"] == "cross_encoder"
    assert {"dense_candidates", "keyword_candidates", "in_both_lists", "fused_candidates"} <= set(info["candidates"])
    results = body["results"]
    assert [r["rank"] for r in results] == list(range(1, len(results) + 1))
    assert [r["rerank_score"] for r in results] == sorted((r["rerank_score"] for r in results), reverse=True)
    assert all(r["score"] == r["rerank_score"] and r["fused_score"] is not None for r in results)
    top = results[0]
    assert "sick leave" in top["text"].lower()
    assert top["dense_rank"] is not None and top["keyword_rank"] is not None  # found by both retrievers


def test_provenance_shows_which_retriever_found_a_chunk(client, alice, library):
    # "EXP-4417" shares nothing with most chunks: BM25 pins it, and every hit is explained by its ranks.
    body = hybrid(client, alice, "EXP-4417", top_k=5)
    assert body["results"][0]["document_name"] == "expenses.txt"
    assert body["results"][0]["keyword_rank"] == 1


def test_rerank_false_stops_after_fusion_and_never_calls_the_model(client, alice, library, reranker):
    body = hybrid(client, alice, "annual leave days", rerank=False, top_k=5)
    assert body["retrieval"]["reranked"] is False and body["retrieval"]["score_type"] == "rrf"
    assert reranker.calls == []
    results = body["results"]
    assert all(r["rerank_score"] is None and r["score"] == r["fused_score"] for r in results)
    scores = [r["score"] for r in results]
    assert scores == sorted(scores, reverse=True)


def test_reranker_outage_still_answers_from_the_fused_order(client, alice, library):
    client.app.dependency_overrides[provide_reranker] = lambda: ExplodingReranker()
    body = hybrid(client, alice, "annual leave days", top_k=3)
    assert body["retrieval"]["reranked"] is False and body["retrieval"]["score_type"] == "rrf"
    assert body["retrieval"]["candidates"]["rerank_failed"] is True
    assert body["results"] and all(r["rerank_score"] is None for r in body["results"])


def test_the_reranker_only_sees_chunks_the_caller_may_read(client, alice, bob, library, reranker):
    grant(client, alice, library["leave"], visibility="company")
    upload_text(client, alice, "secret.txt", "Restricted note about annual leave: restricted-marker-text.")
    hybrid(client, bob, "annual leave", top_k=5)
    _, passages = reranker.calls[-1]
    assert passages and not any("restricted-marker-text" in p for p in passages)  # never reached the reranker model
    hybrid(client, alice, "annual leave", top_k=5)
    _, passages = reranker.calls[-1]
    assert passages and any("restricted-marker-text" in p for p in passages)


def test_a_user_with_no_documents_gets_nothing_and_the_model_is_not_run(client, bob, reranker):
    body = hybrid(client, bob, "annual leave")
    assert body["results"] == [] and reranker.calls == []


def test_empty_selection_skips_the_model(client, alice, library, reranker):
    assert hybrid(client, alice, "annual leave", document_ids=[])["results"] == []
    assert reranker.calls == []


def test_timings_cover_every_stage(client, alice, library):
    timings = hybrid(client, alice, "annual leave")["retrieval"]["timings"]
    assert {"embed_ms", "vector_search_ms", "keyword_search_ms", "fusion_ms", "rerank_ms"} <= set(timings)


def test_the_query_text_is_what_the_reranker_scores(client, alice, library, reranker):
    hybrid(client, alice, "  maternity leave notice  ")
    assert reranker.calls[-1][0] == "maternity leave notice"  # trimmed by validation, otherwise untouched
