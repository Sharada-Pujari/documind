# DocuMind AI - Architecture and Implementation Plan

## 1. System overview

```mermaid
flowchart LR
    UI[React + Vite + Tailwind] -->|REST / SSE| API[FastAPI]
    API --> AUTH[Auth - JWT]
    API --> ING[Ingestion service]
    API --> RAG[RAG service]
    ING -->|extract, clean, chunk| EMB[Embedding service<br/>bge-small-en-v1.5]
    EMB --> QD[(Qdrant<br/>vectors + payload)]
    ING --> PG[(PostgreSQL<br/>users, documents, chunks,<br/>conversations, eval runs)]
    RAG --> RET[Hybrid retrieval]
    RET --> QD
    RET --> BM[BM25 index<br/>built from Postgres chunks]
    RET --> RR[Cross-encoder reranker]
    RAG --> LLM[LLM provider<br/>Gemini or OpenAI]
    RAG --> PG
```

### Why each piece exists

| Component | Responsibility | Why this choice |
|---|---|---|
| FastAPI | HTTP API, background tasks, OpenAPI docs | Async, typed, Pydantic validation, auto docs |
| PostgreSQL | Users, documents, chunk text, chat history, eval results | Relational integrity for ownership and history; source of truth for chunk text |
| Qdrant | Dense vectors + payload filtering | Payload filters (`owner_id`, `document_id`) apply *during* ANN search, which is what makes document-level access control safe |
| BM25 (`rank_bm25`) | Keyword retrieval | Catches exact terms (policy names, numbers, IDs) that embeddings blur |
| Reciprocal Rank Fusion | Merge dense + BM25 rankings | Needs no score normalisation; dense cosine and BM25 scores are not comparable |
| Cross-encoder | Rerank fused candidates | Scores query and chunk jointly, much more precise than bi-encoder similarity; run only on a small candidate set for cost |
| RAGAS + IR metrics | Evaluation | Precision@K / Recall@K / MRR measure retrieval; RAGAS measures generation quality |

## 2. Data model (PostgreSQL)

- `users` (id UUID, email unique, password_hash, created_at)
- `documents` (id UUID, owner_id FK, filename, file_type, content_hash, size_bytes, status, error_message, page_count, chunk_count, version, created_at). Unique `(owner_id, content_hash)` for duplicate detection per workspace.
- `chunks` (id UUID, document_id FK cascade, owner_id, chunk_index, text, page_start, page_end, embedding_model, metadata JSONB)
- `conversations` (id, owner_id, title, created_at) and `messages` (id, conversation_id, role, content, sources JSONB, retrieval_info JSONB, created_at)
- `evaluation_runs` (id, owner_id, config JSONB, metrics JSONB, per_question JSONB, created_at)

**Ownership model:** every document, chunk, vector and conversation carries `owner_id`. The MVP exposes one workspace per user; sharing later means adding a `document_access (document_id, user_id, role)` table without changing retrieval, because retrieval already filters on an *allowed document id set* computed server-side.

## 3. Ingestion pipeline

1. `POST /api/documents/upload` validates extension, MIME sniff, size, then stores the file under `UPLOAD_DIR/<owner>/<uuid>`.
2. SHA-256 content hash; a duplicate in the same workspace returns the existing document.
3. A `documents` row is created with status `pending`; a background task starts and the request returns immediately (HTTP 202).
4. Extract: PyMuPDF (per page), python-docx (paragraphs/tables, pseudo-pages), plain text.
5. Clean: normalise unicode and whitespace, de-hyphenate line breaks, strip repeated headers/footers.
6. Chunk: structure-aware recursive splitter with configurable size/overlap, tracking page ranges per chunk.
7. Embed: `bge-small-en-v1.5` (384-d, normalised) in batches.
8. Upsert vectors + payload into Qdrant, insert chunk rows into Postgres.
9. Status moves `pending -> processing -> ready` or `failed` (with a stored error message; no document content in logs).

## 4. Retrieval and answering pipeline

1. Preprocess query (normalise, optional LLM rewrite using conversation history for follow-ups).
2. Compute the **allowed document set** for the user (+ optional UI filter). This is applied first.
3. Dense search in Qdrant with `owner_id` / `document_id` payload filter.
4. BM25 search restricted to the same allowed chunks.
5. RRF fusion: `score(d) = sum 1 / (k + rank_i(d))`.
6. Cross-encoder reranks the fused candidates; keep top-K.
7. Evidence check: if the best rerank score is below a threshold, return `sufficient_evidence=false` without calling the LLM to answer.
8. Build the context (chunks wrapped in delimited `<source>` blocks with doc name and pages).
9. LLM generates a structured, grounded answer; citations are validated against the retrieved chunks.
10. Persist the message and return answer, sources, excerpts, retrieval info and the sufficiency flag.

**Prompt-injection stance:** retrieved text is wrapped as data, the system prompt states it must never be followed as instructions, and citations are verified server-side so the model cannot cite documents it was not given.

## 5. Security

JWT auth (bcrypt/argon2 hashes), per-request ownership checks, filters applied in the vector query rather than after it, upload validation, secrets only from the environment, logs carry IDs and metrics but never document text, response caching keyed on `(user, query, document versions)`.

## 6. Repository layout

```
backend/    FastAPI app (app/core, api/routes, services, models, schemas, database, prompts, utils), tests, Dockerfile
frontend/   React + Vite + TypeScript + Tailwind
docs/       plan and design notes
docker-compose.yml, .env.example
```

## 7. Phased roadmap

| Phase | Scope |
|---|---|
| 1 | Project structure, config, FastAPI skeleton, Postgres + Qdrant clients, health checks, frontend scaffold, Docker Compose |
| 2 | Auth, upload, validation, extraction, cleaning, chunking, background ingestion |
| 3 | Embeddings and Qdrant storage and deletion |
| 4 | Semantic retrieval and BM25 |
| 5 | Hybrid fusion (RRF), metadata filters, cross-encoder reranking |
| 6 | LLM provider integration and grounded generation |
| 7 | Citations, conversations, follow-ups, comparison |
| 8 | React frontend pages |
| 9 | Evaluation module and security hardening |
| 10 | Docker polish, full tests, README |
