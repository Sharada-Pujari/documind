"""Creating, running and reading evaluation runs.

A run takes seconds (retrieval only) to minutes (with a model judging every answer), so it executes in the
background like document ingestion: ``POST`` returns the run immediately (``pending``) and the dashboard polls
until it is ``completed`` or ``failed``.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.workspace import WORKSPACE_ID
from app.evaluation.dataset import DatasetError, load_dataset
from app.evaluation.runner import EvaluationError, run_evaluation
from app.models.evaluation import EvaluationRun
from app.services import rag_service
from app.utils.time import utcnow

logger = logging.getLogger(__name__)

# A run that has been "running" for longer than this is assumed dead (server restarted mid-run) and no
# longer blocks a new one.
STALE_AFTER = timedelta(minutes=30)
KEEP_RUNS = 50  # per user; older ones are deleted when a new run is created


class RunNotFound(Exception):
    pass


class RunInProgress(Exception):
    pass


def create_run(
    db: Session, owner_id: uuid.UUID, ctx: rag_service.RagContext, *, dataset: str, top_k: int, include_generation: bool
) -> EvaluationRun:
    try:
        load_dataset(dataset)  # fail on the request, not later in the background
    except DatasetError as exc:
        raise EvaluationError(str(exc)) from exc
    cutoff = utcnow() - STALE_AFTER
    active = db.scalar(
        select(EvaluationRun.id).where(
            EvaluationRun.owner_id == owner_id,
            EvaluationRun.status.in_(("pending", "running")),
            EvaluationRun.created_at > cutoff,
        )
    )
    if active is not None:
        raise RunInProgress()
    s = ctx.settings
    run = EvaluationRun(
        owner_id=owner_id,
        dataset=dataset,
        config={
            "top_k": top_k,
            "include_generation": include_generation,
            "min_rerank_score": s.min_rerank_score,
            "embedding_model": s.embedding_model,
            "reranker_model": s.reranker_model,
            "rrf_k": s.rrf_k,
            "dense_candidates": s.dense_candidates,
            "bm25_candidates": s.bm25_candidates,
            "rerank_candidates": s.rerank_candidates,
            "llm_provider": s.llm_provider if include_generation else None,
            "llm_model": s.llm_model if include_generation else None,
        },
    )
    db.add(run)
    db.flush()
    _prune(db, owner_id)
    db.commit()
    db.refresh(run)
    return run


def _prune(db: Session, owner_id: uuid.UUID) -> None:
    ids = db.scalars(
        select(EvaluationRun.id).where(EvaluationRun.owner_id == owner_id).order_by(EvaluationRun.created_at.desc())
    ).all()
    for old in ids[KEEP_RUNS:]:
        row = db.get(EvaluationRun, old)
        if row is not None:
            db.delete(row)


def execute_run(session_factory: Callable[[], Session], ctx: rag_service.RagContext, run_id: uuid.UUID) -> None:
    """Background task. Opens its own session (the request's is closed by the time this runs)."""
    with session_factory() as db:
        run = db.get(EvaluationRun, run_id)
        if run is None:
            return
        run.status = "running"
        db.commit()
        try:
            result = run_evaluation(
                # Retrieval runs over the whole company library (admin-only feature), so it uses the workspace
                # key; ``run.owner_id`` is the admin who started the run.
                db, ctx, WORKSPACE_ID, load_dataset(run.dataset),
                top_k=run.config["top_k"],
                include_generation=run.config["include_generation"],
                on_progress=lambda done, total: _progress(db, run, done, total),
            )
        except EvaluationError as exc:
            _fail(db, run, str(exc))
        except Exception as exc:  # noqa: BLE001 - a background task must never die silently
            # Log the type only: exception text could carry document or question content.
            logger.error("evaluation run %s failed: %s", run_id, type(exc).__name__)
            _fail(db, run, "The evaluation failed unexpectedly. See the server log.")
        else:
            run.summary = result["summary"]
            run.metrics = result["metrics"]
            run.per_question = result["per_question"]
            run.notes = result["notes"]
            run.status = "completed"
            run.completed_at = utcnow()
            db.commit()
            logger.info("evaluation run %s completed questions=%d", run_id, result["summary"]["questions_scored"])


def _progress(db: Session, run: EvaluationRun, done: int, total: int) -> None:
    run.progress_done, run.progress_total = done, total
    db.commit()


def _fail(db: Session, run: EvaluationRun, message: str) -> None:
    db.rollback()
    run.status = "failed"
    run.error_message = message
    run.completed_at = utcnow()
    db.commit()


def get_owned(db: Session, owner_id: uuid.UUID, run_id: uuid.UUID) -> EvaluationRun:
    run = db.scalar(select(EvaluationRun).where(EvaluationRun.id == run_id, EvaluationRun.owner_id == owner_id))
    if run is None:
        raise RunNotFound()  # same answer for "does not exist" and "belongs to someone else"
    return run


def list_runs(db: Session, owner_id: uuid.UUID, limit: int = 20) -> list[EvaluationRun]:
    return list(
        db.scalars(
            select(EvaluationRun)
            .where(EvaluationRun.owner_id == owner_id)
            .order_by(EvaluationRun.created_at.desc())
            .limit(limit)
        )
    )
