"""Reciprocal Rank Fusion, checked against numbers worked out by hand."""

from __future__ import annotations

import pytest

from app.services.fusion_service import reciprocal_rank_fusion
from app.services.retrieval_service import RetrievedChunk


def chunk(cid: str, rank: int, retriever: str = "semantic") -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=cid, document_id="d", document_name="doc.txt", chunk_index=0, page_start=1, page_end=1,
        section=None, page_basis="native", text=f"text of {cid}", score=123.0, rank=rank, retriever=retriever,
        dense_rank=rank if retriever == "semantic" else None,
        keyword_rank=rank if retriever == "keyword" else None,
    )


def lst(retriever: str, *ids: str) -> list[RetrievedChunk]:
    return [chunk(cid, i, retriever) for i, cid in enumerate(ids, start=1)]


def by_id(result):
    return {c.chunk_id: c for c in result}


def test_scores_match_the_formula_by_hand():
    dense = lst("semantic", "c1", "c2", "c3")  # c1 rank 1, c2 rank 2, c3 rank 3
    keyword = lst("keyword", "c3", "c1")  # c3 rank 1, c1 rank 2
    fused = by_id(reciprocal_rank_fusion([dense, keyword], k=60))
    assert fused["c1"].fused_score == pytest.approx(1 / 61 + 1 / 62)  # 0.032795
    assert fused["c3"].fused_score == pytest.approx(1 / 63 + 1 / 61)  # 0.032266
    assert fused["c2"].fused_score == pytest.approx(1 / 62)  # only in one list: 0.016129


def test_order_rewards_agreement_between_retrievers():
    dense = lst("semantic", "c1", "c2", "c3")
    keyword = lst("keyword", "c3", "c1")
    result = reciprocal_rank_fusion([dense, keyword], k=60)
    assert [c.chunk_id for c in result] == ["c1", "c3", "c2"]
    assert [c.rank for c in result] == [1, 2, 3]


def test_a_chunk_good_in_both_lists_beats_one_that_is_first_in_only_one():
    dense = lst("semantic", "solo", "both")  # solo is #1 here only
    keyword = lst("keyword", "other", "both")  # both is #2 in each list
    assert reciprocal_rank_fusion([dense, keyword], k=60)[0].chunk_id == "both"


def test_raw_scores_are_ignored_only_ranks_matter():
    a = lst("semantic", "x", "y")
    b = lst("keyword", "y", "x")
    huge_scores = [chunk("x", 1), chunk("y", 2)]
    huge_scores = [c.__class__(**{**c.__dict__, "score": 9999.0}) for c in huge_scores]
    assert [c.chunk_id for c in reciprocal_rank_fusion([a, b])] == [c.chunk_id for c in reciprocal_rank_fusion([huge_scores, b])]


def test_provenance_is_merged_from_both_lists():
    fused = by_id(reciprocal_rank_fusion([lst("semantic", "c1", "c2"), lst("keyword", "c2", "c1")]))
    assert (fused["c1"].dense_rank, fused["c1"].keyword_rank) == (1, 2)
    assert (fused["c2"].dense_rank, fused["c2"].keyword_rank) == (2, 1)
    only_keyword = by_id(reciprocal_rank_fusion([lst("semantic", "a"), lst("keyword", "b")]))["b"]
    assert only_keyword.dense_rank is None and only_keyword.keyword_rank == 1


def test_results_are_marked_hybrid_with_score_equal_to_fused_score():
    for c in reciprocal_rank_fusion([lst("semantic", "a", "b")]):
        assert c.retriever == "hybrid" and c.score == c.fused_score


def test_each_chunk_appears_once_and_limit_is_applied():
    result = reciprocal_rank_fusion([lst("semantic", "a", "b", "c"), lst("keyword", "c", "b", "a")], limit=2)
    assert len(result) == 2 and len({c.chunk_id for c in result}) == 2


def test_k_controls_how_much_top_ranks_dominate():
    # "solo" is #1 in one list only; "mid" is #5 in both. solo = 1/(k+1), mid = 2/(k+5),
    # so solo wins exactly when k < 3: a small k trusts top ranks, the usual k=60 trusts agreement.
    dense = lst("semantic", "solo", "f1", "f2", "f3", "mid")
    keyword = lst("keyword", "g1", "g2", "g3", "g4", "mid")

    def order(k):
        return [c.chunk_id for c in reciprocal_rank_fusion([dense, keyword], k=k)]

    assert order(1).index("solo") < order(1).index("mid")
    assert order(60).index("mid") < order(60).index("solo")


def test_ties_are_broken_deterministically():
    a = reciprocal_rank_fusion([lst("semantic", "p", "q"), lst("keyword", "q", "p")])
    b = reciprocal_rank_fusion([lst("semantic", "p", "q"), lst("keyword", "q", "p")])
    assert [c.chunk_id for c in a] == [c.chunk_id for c in b] == ["p", "q"]  # equal score: alphabetical id


def test_empty_inputs_and_invalid_k():
    assert reciprocal_rank_fusion([]) == []
    assert reciprocal_rank_fusion([[], []]) == []
    assert reciprocal_rank_fusion([lst("semantic", "a")], limit=0) == []
    with pytest.raises(ValueError):
        reciprocal_rank_fusion([lst("semantic", "a")], k=0)
