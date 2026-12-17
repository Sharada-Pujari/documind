from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class EvaluationRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset: str = Field(default="leave_policy", max_length=100)
    top_k: int | None = Field(default=None, ge=1, le=10, description="Chunks given to the model; default RETRIEVAL_TOP_K")
    include_generation: bool = Field(
        default=False,
        description="Also generate answers and judge faithfulness / answer relevancy. Costs model calls and "
        "needs a real model; refused for the development stub.",
    )


class EvaluationRunSummaryOut(BaseModel):
    """List view: everything except the per-question detail."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    status: str
    dataset: str
    config: dict[str, Any]
    summary: dict[str, Any] | None
    metrics: dict[str, Any] | None
    notes: list[Any] | None
    error_message: str | None
    progress_done: int
    progress_total: int
    created_at: datetime
    completed_at: datetime | None


class EvaluationRunOut(EvaluationRunSummaryOut):
    per_question: list[Any] | None


class EvaluationRunListOut(BaseModel):
    items: list[EvaluationRunSummaryOut]
