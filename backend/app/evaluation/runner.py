"""Runs the labelled dataset through the real pipeline and measures it.

What is measured, and with what:

==============================  =====================================  =============================
Question                        Metrics                                Needs a language model?
==============================  =====================================  =============================
Which retrieval mode is best?   Precision@K, Recall@K, MRR             No
Is the context good?            Context precision, context recall      No
Does the gate refuse correctly? Refusal precision/recall, false rate   No
Are answers grounded?           Faithfulness                           Yes (a real one)
Do answers address the question? Answer relevancy                      Yes (a real one)
==============================  =====================================  =============================

The no-model metrics are always computed. The model metrics are computed only when generation is requested
*and* a real model is configured; otherwise the report says "not computed" and why. They are refused for
the development stub model (``stub-*``), whose output is not a language-model answer.

What is evaluated is the production code path: ``rag_service`` for answers and ``HybridRetriever`` for
retrieval, on the caller's own documents, so the numbers describe what users actually get.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.evaluation import judge, metrics
from app.evaluation.dataset import EvalDataset, EvalQuestion
from app.models.document import Chunk
from app.services import rag_service
from app.services.answer_service import check_evidence
from app.services.llm_service import LLMError, LLMNotConfigured
from app.services.retrieval_service import KeywordRetriever, RetrievedChunk, SemanticRetriever

logger = logging.getLogger(__name__)

MODES = ("semantic", "keyword", "hybrid", "hybrid_rerank")
MODE_LABELS = {
    "semantic": "Semantic only (embeddings)",
    "keyword": "Keyword only (BM25)",
    "hybrid": "Hybrid (RRF fusion, no rerank)",
    "hybrid_rerank": "Hybrid + cross-encoder rerank (production)",
}
K_VALUES = (1, 3, 5)
GATE_SWEEP = tuple(float(t) for t in range(-12, 3))


class EvaluationError(Exception):
    """The run cannot start (for example the dataset's documents are not uploaded). Message is safe to show."""


@dataclass
class _Retrieval:
    chunks: list[RetrievedChunk]
    reranked: bool | None  # None for modes that never rerank
    ms: float


def _retrieve(mode: str, db: Session, ctx: rag_service.RagContext, owner_id: uuid.UUID, query: str, limit: int) -> _Retrieval:
    started = time.perf_counter()
    reranked: bool | None = None
    if mode == "semantic":
        chunks = SemanticRetriever(ctx.embedder, ctx.vector_store).retrieve(db, owner_id, query, limit)
    elif mode == "keyword":
        chunks = KeywordRetriever(ctx.keyword_searcher).retrieve(db, owner_id, query, limit)
    else:
        outcome = ctx.hybrid().retrieve_detailed(db, owner_id, query, limit, None, rerank=(mode == "hybrid_rerank"))
        chunks = outcome.chunks
        reranked = bool(outcome.stats.get("reranked"))
    return _Retrieval(chunks, reranked, round((time.perf_counter() - started) * 1000, 1))


def _library(db: Session, owner_id: uuid.UUID) -> list[tuple[str, str]]:
    rows = db.execute(select(Chunk.document_name, Chunk.text).where(Chunk.owner_id == owner_id)).all()
    return [(name, text) for name, text in rows]


def _scoreable(dataset: EvalDataset, library: list[tuple[str, str]]) -> tuple[list[EvalQuestion], list[dict]]:
    """Keep the questions whose evidence really exists in this user's chunks. If a labelled phrase is not in
    any stored chunk, no retriever could ever find it: scoring it would measure the dataset, not retrieval."""
    kept: list[EvalQuestion] = []
    skipped: list[dict] = []
    for q in dataset.questions:
        missing = [
            i for i, e in enumerate(q.evidence)
            if not any(e.matched_by(name, text) for name, text in library)
        ]
        if missing:
            skipped.append({"id": q.id, "reason": "evidence_not_in_library", "missing_evidence": missing})
        else:
            kept.append(q)
    return kept, skipped


def generation_unavailable_reason(ctx: rag_service.RagContext) -> str | None:
    """Why model-based metrics cannot be computed, or ``None`` when they can."""
    model = ctx.settings.llm_model.lower()
    if model.startswith("stub"):
        return (
            f"The configured model ({ctx.settings.llm_model}) is the development stub, not a language model: "
            "faithfulness and answer relevancy would be meaningless, so they are not computed."
        )
    try:
        ctx.llm_factory()
    except LLMNotConfigured:
        return "No language model is configured (set LLM_API_KEY), so faithfulness and answer relevancy are not computed."
    except LLMError:
        return "The language model client could not be created, so faithfulness and answer relevancy are not computed."
    return None


def _retrieval_row(chunks: list[RetrievedChunk], coverage: list[frozenset[int]], n_evidence: int) -> dict:
    row: dict = {
        "reciprocal_rank": metrics.reciprocal_rank(coverage),
        "retrieved": [
            {
                "document": c.document_name,
                "chunk_index": c.chunk_index,
                "pages": [c.page_start, c.page_end],
                "relevant": bool(cov),
                "rerank_score": c.rerank_score,
            }
            for c, cov in zip(chunks, coverage, strict=True)
        ],
    }
    for k in K_VALUES:
        row[f"precision@{k}"] = metrics.precision_at_k(coverage, k)
        row[f"recall@{k}"] = metrics.recall_at_k(coverage, n_evidence, k)
    return row


def run_evaluation(
    db: Session,
    ctx: rag_service.RagContext,
    owner_id: uuid.UUID,
    dataset: EvalDataset,
    *,
    top_k: int,
    include_generation: bool,
    on_progress: Callable[[int, int], None] | None = None,
) -> dict:
    """Return ``{"summary": ..., "metrics": ..., "per_question": ..., "notes": [...]}`` (all JSON-serialisable)."""
    library = _library(db, owner_id)
    if not library:
        raise EvaluationError("You have no processed documents. Upload the sample documents first (sample_docs/).")
    questions, skipped = _scoreable(dataset, library)
    answerable = [q for q in questions if q.answerable]
    if not answerable:
        raise EvaluationError(
            "None of this dataset's evidence is in your documents, so retrieval cannot be scored. "
            "This dataset is written for the files in sample_docs/; upload them and run again."
        )

    gen_reason = generation_unavailable_reason(ctx) if include_generation else "Not requested for this run."
    gen_enabled = include_generation and gen_reason is None
    limit = max(top_k, max(K_VALUES))
    total = len(questions)
    notes: list[str] = []
    per_question: list[dict] = []
    # per-mode accumulators, answerable questions only
    acc: dict[str, dict[str, list[float]]] = {m: {} for m in MODES}
    latency: dict[str, list[float]] = {m: [] for m in MODES}
    rerank_missing = 0
    context_p: list[float] = []
    context_r: list[float] = []
    gate_decisions: list[tuple[bool, bool]] = []
    gate_scored: list[tuple[bool, float | None]] = []
    gen_rows: list[dict] = []

    for done, q in enumerate(questions):
        n_evidence = len(q.evidence)
        entry: dict = {"id": q.id, "question": q.question, "answerable": q.answerable, "evidence_count": n_evidence}
        modes_out: dict[str, dict] = {}
        production: _Retrieval | None = None
        for mode in MODES:
            r = _retrieve(mode, db, ctx, owner_id, q.question, limit)
            if mode == "hybrid_rerank":
                production = r
            if not q.answerable:
                continue
            if mode == "hybrid_rerank" and not r.reranked:
                rerank_missing += 1  # reranker failed: this is NOT a reranked result, do not report it as one
                modes_out[mode] = {"not_computed": "reranker unavailable"}
                continue
            coverage = metrics.coverage_of([(c.document_name, c.text) for c in r.chunks], q.evidence)
            row = _retrieval_row(r.chunks, coverage, n_evidence)
            modes_out[mode] = row
            latency[mode].append(r.ms)
            for key, value in row.items():
                if isinstance(value, float):
                    acc[mode].setdefault(key, []).append(value)
        entry["modes"] = modes_out

        assert production is not None
        top = production.chunks[:top_k]
        if q.answerable and production.reranked:
            cov_ctx = metrics.coverage_of([(c.document_name, c.text) for c in top], q.evidence)
            context_p.append(metrics.context_precision(cov_ctx))
            context_r.append(metrics.context_recall(cov_ctx, n_evidence))
        reason = check_evidence(top, bool(production.reranked), ctx.settings.min_rerank_score)
        scores = [c.rerank_score for c in top if c.rerank_score is not None]
        best = max(scores) if scores else None
        entry["gate"] = {"best_rerank_score": best, "refused": reason is not None, "reason": reason}
        if production.reranked:
            gate_decisions.append((q.answerable, reason is not None))
            gate_scored.append((q.answerable, best))

        if gen_enabled:
            g = _evaluate_generation(db, ctx, owner_id, q, top_k)
            entry["generation"] = g
            gen_rows.append(g)
        per_question.append(entry)
        if on_progress:
            on_progress(done + 1, total)

    retrieval_summary = {}
    for mode in MODES:
        if mode == "hybrid_rerank" and rerank_missing == len(answerable):
            retrieval_summary[mode] = {"label": MODE_LABELS[mode], "not_computed": "The reranker was unavailable."}
            continue
        summary: dict = {"label": MODE_LABELS[mode], "n_questions": len(acc[mode].get("reciprocal_rank", []))}
        for k in K_VALUES:
            summary[f"precision@{k}"] = metrics.mean(acc[mode].get(f"precision@{k}", []))
            summary[f"recall@{k}"] = metrics.mean(acc[mode].get(f"recall@{k}", []))
        summary["mrr"] = metrics.mean(acc[mode].get("reciprocal_rank", []))
        summary["mean_latency_ms"] = metrics.mean(latency[mode])
        retrieval_summary[mode] = summary
    if rerank_missing:
        notes.append(f"The reranker failed for {rerank_missing} question(s); those are excluded from the reranked row.")

    gate = metrics.gate_outcome(gate_decisions)
    thresholds = sorted({*GATE_SWEEP, ctx.settings.min_rerank_score})
    answerable_scores = [s for a, s in gate_scored if a and s is not None]
    unanswerable_scores = [s for a, s in gate_scored if not a and s is not None]
    gate_summary = {
        "threshold": ctx.settings.min_rerank_score,
        "n_answerable": gate.true_answers + gate.false_refusals,
        "n_unanswerable": gate.true_refusals + gate.missed_refusals,
        "true_refusals": gate.true_refusals,
        "missed_refusals": gate.missed_refusals,
        "false_refusals": gate.false_refusals,
        "true_answers": gate.true_answers,
        "refusal_precision": gate.refusal_precision,
        "refusal_recall": gate.refusal_recall,
        "false_refusal_rate": gate.false_refusal_rate,
        "lowest_answerable_score": min(answerable_scores) if answerable_scores else None,
        "highest_unanswerable_score": max(unanswerable_scores) if unanswerable_scores else None,
        "sweep": metrics.threshold_sweep(gate_scored, thresholds),
    }
    if answerable_scores and unanswerable_scores:
        margin = min(answerable_scores) - max(unanswerable_scores)
        gate_summary["margin"] = margin
        if margin <= 0:
            notes.append(
                "The best unanswerable score is not below the lowest answerable score: no threshold separates "
                "these questions perfectly (see the sweep)."
            )

    generation_summary = _summarise_generation(gen_rows, ctx, gen_enabled, gen_reason)
    return {
        "summary": {
            "dataset": dataset.name,
            "questions_total": len(dataset.questions),
            "questions_scored": len(questions),
            "answerable": len(answerable),
            "unanswerable": len(questions) - len(answerable),
            "skipped": skipped,
            "documents": sorted({name for name, _ in library}),
            "chunks": len(library),
        },
        "metrics": {
            "retrieval": retrieval_summary,
            "context": {
                "top_k": top_k,
                "n_questions": len(context_p),
                "precision": metrics.mean(context_p),
                "recall": metrics.mean(context_r),
            },
            "gate": gate_summary,
            "generation": generation_summary,
        },
        "per_question": per_question,
        "notes": notes,
    }


def _evaluate_generation(db: Session, ctx: rag_service.RagContext, owner_id: uuid.UUID, q: EvalQuestion, top_k: int) -> dict:
    row: dict = {"answered": False, "answerable": q.answerable}
    try:
        result = rag_service.answer_question(db, ctx, owner_id, q.question, document_ids=None, top_k=top_k)
    except LLMError:
        row["error"] = "model_call_failed"
        return row
    gen = result.generated
    row["answered"] = gen.sufficient_evidence
    row["answer"] = gen.answer
    row["reason"] = gen.reason
    if not gen.sufficient_evidence:
        return row
    llm = ctx.llm_factory()
    context = [item.chunk.text for item in gen.context]
    try:
        f = judge.faithfulness(llm, gen.answer, context)
        row["faithfulness"], row["claims"], row["claims_supported"] = f.score, f.claims, f.supported
    except judge.JudgeError as exc:
        row["faithfulness_error"] = str(exc)
    try:
        row["answer_relevancy"] = judge.answer_relevancy(llm, ctx.embedder, q.question, gen.answer)
    except judge.JudgeError as exc:
        row["answer_relevancy_error"] = str(exc)
    return row


def _summarise_generation(rows: list[dict], ctx: rag_service.RagContext, enabled: bool, reason: str | None) -> dict:
    if not enabled:
        return {"status": "not_computed", "reason": reason}
    faith = [r["faithfulness"] for r in rows if "faithfulness" in r]
    rel = [r["answer_relevancy"] for r in rows if "answer_relevancy" in r]
    ok = [r for r in rows if "error" not in r]  # a failed model call says nothing about refusal behaviour
    answerable = [r for r in ok if r["answerable"]]
    unanswerable = [r for r in ok if not r["answerable"]]
    return {
        "status": "computed",
        "provider": ctx.settings.llm_provider,
        "model": ctx.settings.llm_model,
        "judge": "same model as the answerer (biased towards agreement; use a different judge model for rigour)",
        "answerable_answered": sum(1 for r in answerable if r["answered"]),
        "answerable_total": len(answerable),
        "unanswerable_refused": sum(1 for r in unanswerable if not r["answered"]),
        "unanswerable_total": len(unanswerable),
        "model_errors": sum(1 for r in rows if r.get("error")),
        "faithfulness": metrics.mean(faith),
        "faithfulness_n": len(faith),
        "faithfulness_judge_failures": sum(1 for r in rows if "faithfulness_error" in r),
        "answer_relevancy": metrics.mean(rel),
        "answer_relevancy_n": len(rel),
        "answer_relevancy_judge_failures": sum(1 for r in rows if "answer_relevancy_error" in r),
    }
