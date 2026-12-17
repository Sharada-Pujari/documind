"""Compare documents on a topic.

Each document is searched **separately** (so one long document cannot crowd the other out of a shared
top-K) and gated separately (so a document with nothing relevant is reported as such instead of being
papered over by the other). Only documents that pass the evidence gate are shown to the model, and
the excerpts are interleaved by rank so that a tight context budget trims every document equally.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.workspace import WORKSPACE_ID
from app.models.document import Document
from app.models.user import User
from app.schemas.compare import CompareDocumentOut, CompareResponse
from app.services import access_service
from app.services.answer_service import (
    COMPARE_SYSTEM_PROMPT,
    INSUFFICIENT_MESSAGE,
    GeneratedAnswer,
    check_evidence,
    generate_answer,
)
from app.services.rag_service import RagContext, RagRequestError, build_sources, generation_info
from app.services.retrieval_service import RetrievedChunk


@dataclass
class _PerDocument:
    document_id: uuid.UUID
    name: str
    chunks: list[RetrievedChunk]
    reranked: bool
    refusal: str | None


def _interleave(groups: list[list[RetrievedChunk]]) -> list[RetrievedChunk]:
    """Round-robin by rank: doc A's best, doc B's best, doc A's second ..."""
    out: list[RetrievedChunk] = []
    for rank in range(max((len(g) for g in groups), default=0)):
        for group in groups:
            if rank < len(group):
                out.append(group[rank])
    return out


def compare_documents(
    db: Session, ctx: RagContext, user: User, document_ids: list[uuid.UUID], topic: str
) -> CompareResponse:
    settings = ctx.settings
    owner_id = WORKSPACE_ID  # the retrieval key; WHICH documents is decided by the user's permissions below
    try:
        ids = access_service.resolve_scope(db, user, document_ids)
    except access_service.DocumentNotFound:
        raise RagRequestError(404, "Document not found.") from None
    if len(ids) < 2:
        raise RagRequestError(422, "Choose at least two different documents to compare.")
    if len(ids) > settings.compare_max_documents:
        raise RagRequestError(422, f"You can compare at most {settings.compare_max_documents} documents at once.")
    if len(topic) > settings.max_query_chars:
        raise RagRequestError(422, f"The topic must be at most {settings.max_query_chars} characters.")

    started = time.perf_counter()
    names = dict(db.execute(select(Document.id, Document.filename).where(Document.owner_id == owner_id, Document.id.in_(ids))).all())
    hybrid = ctx.hybrid()
    per_doc: list[_PerDocument] = []
    for doc_id in ids:  # in the order the user chose
        outcome = hybrid.retrieve_detailed(db, owner_id, topic, settings.compare_chunks_per_document, [doc_id])
        reranked = bool(outcome.stats.get("reranked"))
        refusal = check_evidence(outcome.chunks, reranked, settings.min_rerank_score)
        per_doc.append(_PerDocument(doc_id, names[doc_id], outcome.chunks, reranked, refusal))

    documents = [
        CompareDocumentOut(
            document_id=str(d.document_id),
            document_name=d.name,
            included=d.refusal is None,
            reason=d.refusal,
            top_rerank_score=max((c.rerank_score for c in d.chunks if c.rerank_score is not None), default=None),
            chunks_retrieved=len(d.chunks),
        )
        for d in per_doc
    ]
    usable = [d for d in per_doc if d.refusal is None]

    def refused(reason: str, generated: GeneratedAnswer | None = None) -> CompareResponse:
        return CompareResponse(
            topic=topic,
            answer=INSUFFICIENT_MESSAGE if generated is None else generated.answer,
            sufficient_evidence=False,
            insufficient_reason=reason,
            documents=documents,
            sources=build_sources(generated) if generated else [],
            generation=None,
            took_ms=round((time.perf_counter() - started) * 1000, 1),
        )

    if len(usable) < 2:
        # Comparing needs evidence on BOTH sides. Say which document had none.
        return refused("too_few_documents")

    chunks = _interleave([d.chunks for d in usable])
    generated = generate_answer(
        f"Compare the documents on: {topic}",
        chunks,
        reranked=all(d.reranked for d in usable),
        llm_factory=ctx.llm_factory,
        max_context_chars=settings.max_context_chars,
        min_rerank_score=settings.min_rerank_score,
        system_prompt=COMPARE_SYSTEM_PROMPT,
    )
    sources = build_sources(generated)
    cited_documents = {s.document_id for s in sources if s.cited}
    return CompareResponse(
        topic=topic,
        answer=generated.answer,
        sufficient_evidence=generated.sufficient_evidence,
        insufficient_reason=generated.reason,
        documents=documents,
        sources=sources,
        documents_cited=len(cited_documents),
        generation=generation_info(generated),
        took_ms=round((time.perf_counter() - started) * 1000, 1),
    )
