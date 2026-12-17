"""Retrieval-quality metrics, as small pure functions.

Everything here works on one input shape: for a ranked list of chunks, ``coverage[i]`` is the set of
evidence items (by index) that the chunk at rank ``i + 1`` contains. A chunk is *relevant* when that set
is non-empty. Keeping the metrics separate from "how relevance was decided" makes them trivial to
unit-test against hand-computed numbers (see ``tests/test_evaluation_metrics.py``).

Definitions (a question has ``n`` labelled evidence items; ``K`` is the cut-off):

* **Precision@K**: of the K slots, how many hold a relevant chunk. Divided by K even if fewer than K
  chunks came back (an empty slot is a miss).
* **Recall@K**: how many of the ``n`` evidence items appear anywhere in the top K, divided by ``n``.
  One chunk containing two evidence items counts for both.
* **MRR** (per question: reciprocal rank): ``1 / rank`` of the first relevant chunk, 0 if none. The
  mean over questions is the MRR.
* **Context precision**: average precision over the context the model is given: at every rank holding a
  relevant chunk take precision-so-far, then average. It rewards putting relevant chunks *first*, which
  matters because models pay most attention to early context.
* **Context recall**: the share of evidence items present anywhere in the supplied context.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass

Coverage = Sequence[frozenset[int]]

_DASHES = dict.fromkeys(map(ord, "\u2010\u2011\u2012\u2013\u2014\u2212"), "-")
_QUOTES = {ord("\u2018"): "'", ord("\u2019"): "'", ord("\u201c"): '"', ord("\u201d"): '"'}


def normalize(text: str) -> str:
    """Case-fold, unify dashes/quotes/accents and collapse whitespace, so a phrase still matches when a
    chunk boundary or the PDF extractor changed the line breaks or punctuation."""
    text = unicodedata.normalize("NFKC", text).translate(_DASHES).translate(_QUOTES)
    return re.sub(r"\s+", " ", text).strip().casefold()


@dataclass(frozen=True)
class Evidence:
    """One fact the answer must be based on: a phrase that must appear in a chunk of a given document."""

    document: str  # substring of the document file name (case-insensitive); "" matches any document
    phrase: str  # substring of the chunk text (whitespace/case-insensitive)

    def matched_by(self, document_name: str, chunk_text: str) -> bool:
        return normalize(self.document) in normalize(document_name) and normalize(self.phrase) in normalize(chunk_text)


def coverage_of(chunks: Sequence[tuple[str, str]], evidence: Sequence[Evidence]) -> list[frozenset[int]]:
    """``chunks`` is a ranked list of ``(document_name, text)``."""
    return [
        frozenset(i for i, item in enumerate(evidence) if item.matched_by(name, text)) for name, text in chunks
    ]


def precision_at_k(coverage: Coverage, k: int) -> float:
    if k <= 0:
        raise ValueError("k must be positive")
    return sum(1 for c in coverage[:k] if c) / k


def recall_at_k(coverage: Coverage, n_evidence: int, k: int) -> float:
    if n_evidence <= 0:
        raise ValueError("recall is undefined without evidence items")
    found: set[int] = set()
    for c in coverage[:k]:
        found |= c
    return len(found) / n_evidence


def reciprocal_rank(coverage: Coverage) -> float:
    for rank, c in enumerate(coverage, start=1):
        if c:
            return 1.0 / rank
    return 0.0


def context_precision(coverage: Coverage) -> float:
    """Average precision of the supplied context (0 when nothing relevant was supplied)."""
    relevant_seen = 0
    total = 0.0
    for rank, c in enumerate(coverage, start=1):
        if c:
            relevant_seen += 1
            total += relevant_seen / rank
    return total / relevant_seen if relevant_seen else 0.0


def context_recall(coverage: Coverage, n_evidence: int) -> float:
    return recall_at_k(coverage, n_evidence, len(coverage)) if coverage else 0.0


def mean(values: Sequence[float]) -> float | None:
    """``None`` (not 0) for an empty list: "not measured" must never look like "scored zero"."""
    return sum(values) / len(values) if values else None


# --------------------------------------------------------------------------- the evidence gate
@dataclass(frozen=True)
class GateOutcome:
    """Confusion counts for the "refuse when the evidence is weak" decision.

    *Positive* = the system should refuse (the question is unanswerable from the documents).
    """

    true_refusals: int  # unanswerable and refused  (correct)
    missed_refusals: int  # unanswerable but answered (the model would be asked to answer from irrelevant text)
    false_refusals: int  # answerable but refused    (a useful answer was withheld)
    true_answers: int  # answerable and answered   (correct)

    @property
    def refusal_precision(self) -> float | None:
        refused = self.true_refusals + self.false_refusals
        return self.true_refusals / refused if refused else None

    @property
    def refusal_recall(self) -> float | None:
        unanswerable = self.true_refusals + self.missed_refusals
        return self.true_refusals / unanswerable if unanswerable else None

    @property
    def false_refusal_rate(self) -> float | None:
        answerable = self.false_refusals + self.true_answers
        return self.false_refusals / answerable if answerable else None


def gate_outcome(decisions: Sequence[tuple[bool, bool]]) -> GateOutcome:
    """``decisions`` is a list of ``(answerable, refused)``."""
    tr = sum(1 for a, r in decisions if not a and r)
    mr = sum(1 for a, r in decisions if not a and not r)
    fr = sum(1 for a, r in decisions if a and r)
    ta = sum(1 for a, r in decisions if a and not r)
    return GateOutcome(tr, mr, fr, ta)


def threshold_sweep(
    scored: Sequence[tuple[bool, float | None]], thresholds: Sequence[float]
) -> list[dict[str, float | None]]:
    """For each candidate threshold, what the gate *would* have done on these questions.

    ``scored`` is ``(answerable, best_rerank_score)``; a missing score (no chunk at all) always refuses.
    Shows how much room there is around the configured threshold, which is the honest way to talk about
    a threshold calibrated on a small corpus.
    """
    rows: list[dict[str, float | None]] = []
    for t in thresholds:
        outcome = gate_outcome([(a, s is None or s < t) for a, s in scored])
        rows.append(
            {
                "threshold": t,
                "refusal_precision": outcome.refusal_precision,
                "refusal_recall": outcome.refusal_recall,
                "false_refusal_rate": outcome.false_refusal_rate,
            }
        )
    return rows
