from __future__ import annotations

import uuid

from pydantic import BaseModel, Field, field_validator


class ChatRequest(BaseModel):
    question: str = Field(..., description="Your question about your documents.")
    document_ids: list[uuid.UUID] | None = Field(
        None,
        max_length=200,
        description="Restrict the answer to these documents (all must be readable by you). Omit to search every "
        "document you may read; an empty list means none.",
    )
    top_k: int | None = Field(None, ge=1, description="Chunks given to the model (default RETRIEVAL_TOP_K).")

    @field_validator("question")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("The question must not be empty.")
        return value


class AnswerSourceOut(BaseModel):
    id: int  # the number used in the answer text, e.g. [1]
    cited: bool  # True if the answer cites this source (after server-side validation)
    document_id: str
    document_name: str
    chunk_id: str
    page_start: int
    page_end: int
    page_basis: str | None  # "native" (real PDF pages) or "estimated" (DOCX/TXT)
    section: str | None
    excerpt: str
    rerank_score: float | None = None
    dense_rank: int | None = None
    keyword_rank: int | None = None
    # Set on saved history when the document was deleted afterwards: its excerpt is removed.
    document_deleted: bool = False
    # Set on saved history when the user may no longer read the document: its excerpt is hidden.
    access_revoked: bool = False


class ChatRetrievalInfo(BaseModel):
    mode: str
    top_k: int
    reranked: bool
    top_rerank_score: float | None  # best cross-encoder score among the retrieved chunks
    min_rerank_score: float  # evidence gate: below this no model call is made
    candidates: dict[str, int | bool] | None = None
    timings: dict[str, float] = {}
    took_ms: float
    # Follow-ups: the question as rewritten for retrieval (None when it was used as asked).
    standalone_question: str | None = None
    rewrite_failed: bool = False


class GenerationInfo(BaseModel):
    provider: str
    model: str
    llm_ms: float
    input_tokens: int | None
    output_tokens: int | None
    finish_reason: str | None
    context_chunks: int
    context_chars: int


class ChatResponse(BaseModel):
    question: str
    answer: str
    sufficient_evidence: bool
    # Why no answer was given: no_evidence | low_relevance | model_declined | uncited_answer
    insufficient_reason: str | None = None
    sources: list[AnswerSourceOut]
    retrieval: ChatRetrievalInfo
    generation: GenerationInfo | None = None  # None when the model was not called
    cached: bool = False  # served from the answer cache (same user, question and document versions)
