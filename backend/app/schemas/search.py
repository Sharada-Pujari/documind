from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, Field, field_validator

SearchMode = Literal["semantic", "keyword"]  # Phase 5 adds "hybrid"


class SearchRequest(BaseModel):
    query: str = Field(..., description="The question or search phrase.")
    mode: SearchMode = "semantic"
    top_k: int | None = Field(
        None, ge=1, description="Number of chunks to return (default: RETRIEVAL_TOP_K; capped by MAX_SEARCH_TOP_K)."
    )
    document_ids: list[uuid.UUID] | None = Field(
        None,
        max_length=200,
        description="Restrict the search to these of your documents. Omit for all; an empty list searches nothing.",
    )

    @field_validator("query")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("The query must not be empty.")
        return value


class SearchResultOut(BaseModel):
    rank: int
    score: float
    retriever: str
    chunk_id: str
    document_id: str
    document_name: str
    chunk_index: int
    page_start: int
    page_end: int
    section: str | None
    page_basis: str | None
    text: str


class RetrievalInfo(BaseModel):
    mode: SearchMode
    top_k: int
    returned: int
    took_ms: float
    # Per-stage latency, e.g. {"embed_ms": 12.3, "vector_search_ms": 8.1} for semantic search.
    timings: dict[str, float] = {}
    # Scores are only meaningful within one mode: cosine similarity (semantic) vs BM25 (keyword).
    score_type: Literal["cosine_similarity", "bm25"]
    searched_documents: int | None  # None = all of your documents


class SearchResponse(BaseModel):
    query: str
    results: list[SearchResultOut]
    retrieval: RetrievalInfo
