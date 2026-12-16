"""BM25 is checked against numbers worked out by hand, not against itself."""

from __future__ import annotations

import math

import pytest

from app.services.bm25_service import BM25Index

# Three tiny documents, already tokenised.
D0 = ["apple", "banana"]
D1 = ["apple", "cherry"]
D2 = ["banana", "banana", "date"]
CORPUS = [D0, D1, D2]  # N = 3, lengths 2/2/3, average length 7/3


def expected(idf: float, tf: int, length: int, avg: float, k1=1.5, b=0.75) -> float:
    return idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * length / avg))


def test_idf_matches_the_formula_by_hand():
    index = BM25Index(CORPUS)
    # "cherry" is in 1 of 3 documents: ln(1 + (3 - 1 + 0.5) / (1 + 0.5)) = ln(1 + 2.5/1.5)
    assert index.idf("cherry") == pytest.approx(math.log(1 + 2.5 / 1.5))
    assert index.idf("cherry") == pytest.approx(0.98083, abs=1e-4)
    # "apple" is in 2 of 3: ln(1 + (3 - 2 + 0.5) / (2 + 0.5)) = ln(1.6)
    assert index.idf("apple") == pytest.approx(math.log(1.6))


def test_single_term_score_matches_hand_computation():
    index = BM25Index(CORPUS)
    ((doc, score),) = index.score(["cherry"], limit=5)
    assert doc == 1
    # idf 0.98083, tf 1, |d| 2, avgdl 7/3  ->  0.98083 * 2.5 / (1 + 1.5 * (0.25 + 0.75 * 2 / (7/3)))
    assert score == pytest.approx(expected(math.log(1 + 2.5 / 1.5), 1, 2, 7 / 3))
    assert score == pytest.approx(1.0482, abs=1e-3)


def test_only_documents_containing_a_query_term_are_returned():
    index = BM25Index(CORPUS)
    assert {d for d, _ in index.score(["banana"], 10)} == {0, 2}
    assert index.score(["zebra"], 10) == []
    assert index.score([], 10) == []


def test_rare_terms_outweigh_common_terms():
    index = BM25Index(CORPUS)
    # D1 matches the rare "cherry"; D0 matches the more common "apple" only.
    ranking = [d for d, _ in index.score(["apple", "cherry"], 10)]
    assert ranking[0] == 1


def test_term_frequency_saturates():
    # tf 1 -> 2 helps a lot; tf 10 -> 20 barely moves the score (bounded by idf * (k1 + 1)).
    filler = ["x"] * 3
    low = BM25Index([["w"] * 1 + filler, filler, filler, filler])
    mid = BM25Index([["w"] * 2 + filler, filler, filler, filler])
    high = BM25Index([["w"] * 20 + filler, filler, filler, filler])
    s1, s2, s20 = (i.score(["w"], 1)[0][1] for i in (low, mid, high))
    assert s2 > s1
    assert s20 < low.idf("w") * (1.5 + 1) * 1.0001  # the asymptote
    assert (s20 - s2) < (s2 - s1) * 3


def test_longer_documents_are_penalised_when_b_is_positive():
    short = ["leave"] + ["pad"] * 2
    long = ["leave"] + ["pad"] * 40
    with_b = BM25Index([short, long], b=0.75).score(["leave"], 2)
    assert [d for d, _ in with_b] == [0, 1]
    no_b = BM25Index([short, long], b=0.0).score(["leave"], 2)
    assert no_b[0][1] == pytest.approx(no_b[1][1])  # length ignored when b = 0


def test_idf_never_goes_negative_even_for_a_term_in_every_document():
    index = BM25Index([["common", "a"], ["common", "b"], ["common", "c"]])
    assert index.idf("common") > 0
    assert all(score > 0 for _, score in index.score(["common"], 5))


def test_repeating_a_query_word_does_not_inflate_the_score():
    index = BM25Index(CORPUS)
    assert index.score(["cherry", "cherry", "cherry"], 3) == index.score(["cherry"], 3)


def test_allowed_restricts_before_ranking_so_the_limit_is_not_wasted():
    docs = [["leave"], ["leave", "leave"], ["leave", "pad", "pad"]]
    index = BM25Index(docs)
    only_last = index.score(["leave"], limit=1, allowed={2})
    assert [d for d, _ in only_last] == [2]
    assert index.score(["leave"], 5, allowed=set()) == []


def test_ties_are_broken_by_document_order_for_deterministic_results():
    index = BM25Index([["same", "text"], ["same", "text"], ["same", "text"]])
    assert [d for d, _ in index.score(["same"], 3)] == [0, 1, 2]


def test_empty_index_and_zero_limit():
    assert BM25Index([]).score(["a"], 5) == []
    assert BM25Index(CORPUS).score(["apple"], 0) == []
