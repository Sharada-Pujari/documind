from __future__ import annotations

import logging
import uuid
from collections.abc import Callable

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import require_admin
from app.api.routes.chat import provide_rag_context
from app.database.postgres import get_db, get_session_factory
from app.evaluation.runner import EvaluationError
from app.models.user import User
from app.schemas.evaluation import (
    EvaluationRunListOut,
    EvaluationRunOut,
    EvaluationRunRequest,
    EvaluationRunSummaryOut,
)
from app.services import evaluation_service, rag_service

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/evaluation", tags=["evaluation"])


@router.post("/runs", response_model=EvaluationRunSummaryOut, status_code=status.HTTP_202_ACCEPTED)
def start_run(
    body: EvaluationRunRequest,
    background: BackgroundTasks,
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
    ctx: rag_service.RagContext = Depends(provide_rag_context),
    session_factory: Callable[[], Session] = Depends(get_session_factory),
) -> EvaluationRunSummaryOut:
    """Measure the pipeline on the company library (administrators only) with a labelled question set.

    Returns immediately (202); poll ``GET /runs/{id}``. Retrieval and evidence-gate metrics need no language
    model. ``include_generation`` adds faithfulness and answer relevancy, which need a real model.
    """
    top_k = body.top_k if body.top_k is not None else ctx.settings.retrieval_top_k
    try:
        run = evaluation_service.create_run(
            db, user.id, ctx, dataset=body.dataset, top_k=top_k, include_generation=body.include_generation
        )
    except EvaluationError as exc:
        raise HTTPException(422, str(exc)) from None
    except evaluation_service.RunInProgress:
        raise HTTPException(status.HTTP_409_CONFLICT, "An evaluation is already running. Wait for it to finish.") from None
    background.add_task(evaluation_service.execute_run, session_factory, ctx, run.id)
    logger.info("evaluation queued user=%s run=%s generation=%s", user.id, run.id, body.include_generation)
    return EvaluationRunSummaryOut.model_validate(run)


@router.get("/runs", response_model=EvaluationRunListOut)
def list_runs(user: User = Depends(require_admin), db: Session = Depends(get_db)) -> EvaluationRunListOut:
    runs = evaluation_service.list_runs(db, user.id)
    return EvaluationRunListOut(items=[EvaluationRunSummaryOut.model_validate(r) for r in runs])


@router.get("/runs/{run_id}", response_model=EvaluationRunOut)
def get_run(run_id: uuid.UUID, user: User = Depends(require_admin), db: Session = Depends(get_db)) -> EvaluationRunOut:
    try:
        run = evaluation_service.get_owned(db, user.id, run_id)
    except evaluation_service.RunNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Evaluation run not found.") from None
    return EvaluationRunOut.model_validate(run)
