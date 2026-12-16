"""HybridRetriever stage by stage, with stub retrievers and a scripted reranker."""

from __future__ import annotations

import uuid

import pytest

from app.services.hybrid_service import HybridRetriever
from app.services.reranker_service import RerankerError
from tests.test_fusion import chunk

OWNER = uuid.uuid4()


class StubRetriever:
    def __init__(self, name: str, ids: list[str]) -> None:
        self.name = name
        self.ids = ids
        self.calls: list[dict] = []

    def retrieve(self, db, owner_id, query, limit, document_ids=None, timings=None):
        self.calls.append({"owner": owner_id, "limit": limit, "document_ids": document_ids})
        if timings is not None:
            timings[f"{self.name}_ms"] = 1.0
        return [chunk(cid, i, self.name) for i, cid in enumerate(self.ids[:limit], start=1)]


class ScriptedReranker:
    model_name = "scripted"

    def __init__(self, scores: dict[str, float] | None = None, fail: bool = False) -> None:
        self.scores = scores or {}
        self.fail = fail
        self.passages: list[str] = []

    def score(self, query, passages):
        self.passages = list(passages)
        if self.fail:
            raise RerankerError("boom")
        return [self.scores.get(p.removeprefix("text of "), 0.0) for p in passages]


def make(dense, keyword, reranker, dense_n=20, keyword_n=20, pool=20):
    return HybridRetriever(
        StubRetriever("semantic", dense), StubRetriever("keyword", keyword), reranker,
        dense_candidates=dense_n, keyword_candidates=keyword_n, rerank_candidates=pool, rrf_k=60,
    )


def run(h, limit=3, document_ids=None, rerank=True):
    return h.retrieve_detailed(None, OWNER, "query", limit, document_ids, rerank=rerank)


def test_reranker_can_overturn_the_fused_order():
    # RRF puts "a" first (best in both lists); the cross-encoder judges "c" most relevant.
    h = make(["a", "b", "c"], ["a", "c"], ScriptedReranker({"a": 0.1, "b": 0.2, "c": 9.0}))
    out = run(h, limit=3)
    assert [c.chunk_id for c in out.chunks] == ["c", "b", "a"]
    assert [c.rank for c in out.chunks] == [1, 2, 3]
    assert out.chunks[0].rerank_score == 9.0 and out.chunks[0].score == 9.0
    assert out.chunks[0].fused_score is not None  # RRF provenance survives reranking
    assert out.stats["reranked"] is True


def test_reranker_ties_keep_the_fused_order():
    h = make(["a", "b", "c"], ["a", "b", "c"], ScriptedReranker({}))  # every score 0
    assert [c.chunk_id for c in run(h).chunks] == ["a", "b", "c"]


def test_only_the_rerank_pool_is_scored_and_limit_is_applied_after():
    ids = [f"c{i}" for i in range(10)]
    reranker = ScriptedReranker()
    h = make(ids, [], reranker, pool=4)
    out = run(h, limit=2)
    assert len(reranker.passages) == 4  # the cross-encoder only sees the fused top-4
    assert len(out.chunks) == 2
    assert out.stats["fused_candidates"] == 4


def test_candidate_lists_are_never_shorter_than_the_requested_limit():
    dense, keyword = StubRetriever("semantic", ["a", "b", "c", "d"]), StubRetriever("keyword", ["a", "b", "c", "d"])
    h = HybridRetriever(dense, keyword, None, dense_candidates=1, keyword_candidates=1, rerank_candidates=1, rrf_k=60)
    out = h.retrieve_detailed(None, OWNER, "q", 3, None, rerank=False)
    assert dense.calls[0]["limit"] == 3 and keyword.calls[0]["limit"] == 3
    assert len(out.chunks) == 3


def test_owner_and_document_filter_reach_both_retrievers_unchanged():
    h = make(["a"], ["a"], None)
    docs = [uuid.uuid4()]
    run(h, document_ids=docs)
    for retriever in (h._semantic, h._keyword):
        assert retriever.calls[0]["owner"] == OWNER and retriever.calls[0]["document_ids"] == docs


def test_empty_document_selection_short_circuits_everything():
    reranker = ScriptedReranker()
    h = make(["a"], ["a"], reranker)
    out = run(h, document_ids=[])
    assert out.chunks == [] and reranker.passages == []
    assert h._semantic.calls == [] and h._keyword.calls == []


def test_rerank_false_returns_plain_rrf_and_does_not_call_the_model():
    reranker = ScriptedReranker({"a": 0})
    h = make(["a", "b"], ["b", "a"], reranker)
    out = run(h, rerank=False)
    assert reranker.passages == [] and out.stats["reranked"] is False
    assert all(c.rerank_score is None and c.score == c.fused_score for c in out.chunks)


def test_reranker_failure_degrades_to_fused_order_and_says_so():
    h = make(["a", "b", "c"], ["a"], ScriptedReranker(fail=True))
    out = run(h)
    assert [c.chunk_id for c in out.chunks] == ["a", "b", "c"]
    assert out.stats["reranked"] is False and out.stats["rerank_failed"] is True
    assert all(c.rerank_score is None for c in out.chunks)


def test_no_reranker_configured_behaves_like_rerank_false():
    out = run(make(["a", "b"], ["a"], None))
    assert out.stats["reranked"] is False and "rerank_failed" not in out.stats


def test_no_candidates_means_no_results_and_no_model_call():
    reranker = ScriptedReranker()
    out = run(make([], [], reranker))
    assert out.chunks == [] and reranker.passages == []


def test_stats_show_agreement_between_retrievers():
    out = run(make(["a", "b", "c"], ["c", "x"], None))
    assert out.stats["dense_candidates"] == 3 and out.stats["keyword_candidates"] == 2
    assert out.stats["in_both_lists"] == 1 and out.stats["fused_candidates"] == 4


def test_timings_cover_every_stage():
    out = run(make(["a"], ["a"], ScriptedReranker()))
    assert {"semantic_ms", "keyword_ms", "fusion_ms", "rerank_ms"} <= set(out.timings)


@pytest.mark.parametrize("only", ["dense", "keyword"])
def test_works_when_only_one_retriever_finds_anything(only):
    dense, keyword = (["a", "b"], []) if only == "dense" else ([], ["a", "b"])
    out = run(make(dense, keyword, None))
    assert [c.chunk_id for c in out.chunks] == ["a", "b"]
