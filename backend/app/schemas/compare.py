from __future__ import annotations

import uuid

from pydantic import BaseModel, Field, field_validator

from app.schemas.chat import AnswerSourceOut, GenerationInfo


class CompareRequest(BaseModel):
    document_ids: list[uuid.UUID] = Field(..., min_length=2, max_length=20, description="Two or more of your documents.")
    topic: str = Field(..., description="What to compare, e.g. 'annual leave and carry forward'.")

    @field_validator("topic")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("The topic must not be empty.")
        return value


class CompareDocumentOut(BaseModel):
    document_id: str
    document_name: str
    included: bool  # False: nothing relevant to the topic was found in this document
    reason: str | None = None  # no_evidence | low_relevance when not included
    top_rerank_score: float | None = None
    chunks_retrieved: int = 0


class CompareResponse(BaseModel):
    topic: str
    answer: str
    sufficient_evidence: bool
    # no_evidence | low_relevance | too_few_documents | model_declined | uncited_answer
    insufficient_reason: str | None = None
    documents: list[CompareDocumentOut]
    sources: list[AnswerSourceOut]
    documents_cited: int = 0  # distinct documents the answer actually cites
    generation: GenerationInfo | None = None
    took_ms: float
