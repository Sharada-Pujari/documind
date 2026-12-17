"""The metrics are checked against numbers worked out by hand (the arithmetic is in each test)."""

from __future__ import annotations

import pytest

from app.evaluation import metrics as m
from app.evaluation.dataset import DatasetError, load_dataset, parse_dataset

F = frozenset


class TestNormalize:
    def test_case_whitespace_dashes_quotes_and_accents(self):
        assert m.normalize("  Paid\n\nANNUAL   Leave ") == "paid annual leave"
        assert m.normalize("30\u2013day \u201cnotice\u201d") == '30-day "notice"'
        assert m.normalize("caf\u00e9") == m.normalize("cafe\u0301")

    def test_evidence_matches_across_a_line_break(self):
        e = m.Evidence("2023", "18 days of paid annual leave")
        assert e.matched_by("hr_leave_policy_2023.pdf", "entitled to 18 days of\npaid  annual leave per year")

    def test_evidence_needs_both_document_and_phrase(self):
        e = m.Evidence("2023", "18 days")
        assert not e.matched_by("hr_leave_policy_2024.pdf", "18 days")  # right text, wrong document
        assert not e.matched_by("hr_leave_policy_2023.pdf", "24 days")  # right document, wrong text
        assert m.Evidence("", "18 days").matched_by("anything.txt", "18 days")  # "" = any document


class TestRankingMetrics:
    # rank:      1      2      3      4
    cov = [F({0}), F(), F({1}), F()]  # relevant chunks at ranks 1 and 3; two evidence items in total

    def test_precision_divides_by_k(self):
        assert m.precision_at_k(self.cov, 1) == 1.0  # 1 relevant / 1
        assert m.precision_at_k(self.cov, 2) == 0.5  # 1 / 2
        assert m.precision_at_k(self.cov, 3) == pytest.approx(2 / 3)
        assert m.precision_at_k(self.cov, 4) == 0.5  # 2 / 4
        assert m.precision_at_k(self.cov, 10) == pytest.approx(0.2)  # only 4 returned: empty slots are misses

    def test_recall_counts_distinct_evidence_items(self):
        assert m.recall_at_k(self.cov, 2, 1) == 0.5
        assert m.recall_at_k(self.cov, 2, 2) == 0.5
        assert m.recall_at_k(self.cov, 2, 3) == 1.0

    def test_one_chunk_can_cover_two_evidence_items(self):
        assert m.recall_at_k([F({0, 1})], 2, 1) == 1.0
        assert m.precision_at_k([F({0, 1})], 1) == 1.0  # still one relevant chunk, not two

    def test_the_same_evidence_twice_counts_once(self):
        assert m.recall_at_k([F({0}), F({0})], 2, 2) == 0.5

    def test_reciprocal_rank(self):
        assert m.reciprocal_rank(self.cov) == 1.0
        assert m.reciprocal_rank([F(), F(), F({0})]) == pytest.approx(1 / 3)
        assert m.reciprocal_rank([F(), F()]) == 0.0
        assert m.reciprocal_rank([]) == 0.0

    def test_recall_is_undefined_without_evidence(self):
        with pytest.raises(ValueError):
            m.recall_at_k([F()], 0, 1)

    def test_k_must_be_positive(self):
        with pytest.raises(ValueError):
            m.precision_at_k(self.cov, 0)


class TestContextMetrics:
    def test_context_precision_is_average_precision(self):
        # relevant at ranks 1 and 3: precision-so-far 1/1 and 2/3, averaged
        assert m.context_precision([F({0}), F(), F({1})]) == pytest.approx((1 + 2 / 3) / 2)

    def test_order_matters_relevant_first_scores_higher(self):
        first = m.context_precision([F({0}), F({1}), F()])  # (1/1 + 2/2) / 2 = 1.0
        last = m.context_precision([F(), F({0}), F({1})])  # (1/2 + 2/3) / 2
        assert first == 1.0
        assert last == pytest.approx((1 / 2 + 2 / 3) / 2)
        assert first > last

    def test_context_precision_zero_when_nothing_relevant(self):
        assert m.context_precision([F(), F()]) == 0.0
        assert m.context_precision([]) == 0.0

    def test_context_recall(self):
        assert m.context_recall([F({0}), F(), F({1})], 2) == 1.0
        assert m.context_recall([F({0}), F()], 2) == 0.5
        assert m.context_recall([], 2) == 0.0


def test_mean_of_nothing_is_none_not_zero():
    assert m.mean([]) is None
    assert m.mean([1.0, 0.0]) == 0.5


class TestGate:
    # (answerable, refused)
    decisions = [(False, True), (False, True), (False, False), (True, False), (True, False), (True, True)]

    def test_confusion_counts_and_rates(self):
        g = m.gate_outcome(self.decisions)
        assert (g.true_refusals, g.missed_refusals, g.false_refusals, g.true_answers) == (2, 1, 1, 2)
        assert g.refusal_precision == pytest.approx(2 / 3)  # 2 of the 3 refusals were deserved
        assert g.refusal_recall == pytest.approx(2 / 3)  # 2 of the 3 unanswerable were refused
        assert g.false_refusal_rate == pytest.approx(1 / 3)  # 1 of the 3 answerable was refused

    def test_rates_are_none_when_their_denominator_is_empty(self):
        g = m.gate_outcome([(True, False)])
        assert g.refusal_precision is None and g.refusal_recall is None
        assert g.false_refusal_rate == 0.0

    def test_sweep_moves_with_the_threshold(self):
        scored = [(True, 5.0), (True, -3.0), (False, -9.0), (False, -4.0), (False, None)]
        rows = {r["threshold"]: r for r in m.threshold_sweep(scored, [-10.0, -5.0, -2.0, 6.0])}
        assert rows[-10.0]["refusal_recall"] == pytest.approx(1 / 3)  # only the chunk-less question is refused
        assert rows[-5.0]["refusal_recall"] == pytest.approx(2 / 3)  # -9 and no-chunks refused, -4 slips through
        assert rows[-5.0]["false_refusal_rate"] == 0.0
        assert rows[-2.0]["refusal_recall"] == 1.0
        assert rows[-2.0]["false_refusal_rate"] == 0.5  # -3 is now (wrongly) refused
        assert rows[6.0]["false_refusal_rate"] == 1.0  # a threshold above every score refuses everything


class TestDataset:
    def test_bundled_dataset_is_valid_and_has_both_kinds_of_question(self):
        ds = load_dataset()
        assert any(q.answerable for q in ds.questions) and any(not q.answerable for q in ds.questions)
        assert len({q.id for q in ds.questions}) == len(ds.questions)

    def test_only_known_dataset_names(self):
        for bad in ("../../etc/passwd", "nope", "a/b", ""):
            with pytest.raises(DatasetError):
                load_dataset(bad)

    def test_rejects_malformed_data(self):
        with pytest.raises(DatasetError):
            parse_dataset({"name": "x", "questions": []})
        with pytest.raises(DatasetError):
            parse_dataset({"name": "x", "questions": [{"id": "a", "question": "q", "evidence": [{"document": "d", "phrase": " "}]}]})
        q = {"id": "a", "question": "q", "evidence": []}
        with pytest.raises(DatasetError):
            parse_dataset({"name": "x", "questions": [q, q]})
        with pytest.raises(DatasetError):
            parse_dataset({"questions": [q]})
