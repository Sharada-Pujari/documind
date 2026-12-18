# DocuMind AI

An intelligent, RAG-based document research assistant. Upload PDF, DOCX and TXT files, ask questions in natural language, and get answers grounded in your documents, with source names, page numbers and excerpts. If the documents don't contain the answer, the system says so instead of guessing.

> **Status:** all ten planned phases are implemented and tested. One thing is **not** verified: no real Gemini/OpenAI key has been used, so live model behaviour (answer quality, the model's own refusals, LLM-judged metrics) is untested. Everything else (ingestion, retrieval, reranking, the evidence gate, streaming plumbing, the UI, evaluation of retrieval, security controls, the Docker stack) was run for real. Details: [docs/PLAN.md](docs/PLAN.md) (architecture and roadmap) and [docs/DESIGN_DECISIONS.md](docs/DESIGN_DECISIONS.md) (why each choice, trade-offs, interview Q&A).

## Architecture

```
Browser (React SPA)
   |  one origin: /api/*   (nginx serves the UI and proxies the API; SSE passes through unbuffered)
   v
FastAPI backend ----> PostgreSQL   source of truth: users, documents, chunks, conversations, evaluation runs
        |
        +-----------> Qdrant       rebuildable vector index (every point carries owner_id / document_id)
        |
        +-----------> LLM API      Gemini / OpenAI / OpenAI-compatible; key only from the environment
```

Ingest: validate, hash, extract, clean, chunk, embed, store (background task).
Query: condense follow-up, dense + BM25 retrieval fused with RRF, cross-encoder rerank, evidence gate, grounded prompt, LLM, citation validation.

## Current state

| Phase | Status |
|---|---|
| 1. Foundation: config, FastAPI skeleton, Postgres/Qdrant clients, health checks, frontend scaffold, Docker | done |
| 2. Auth, upload, validation, extraction, cleaning, chunking, background ingestion | done |
| 3. Embeddings + Qdrant storage, deletion and re-indexing | done |
| 4. Semantic search, BM25 keyword search, `POST /api/search` | done |
| 5. Hybrid fusion (RRF) and cross-encoder reranking | done |
| 6. Grounded LLM answers with an "insufficient evidence" gate, `POST /api/chat` | **done** (live model calls unverified: see below) |
| 7. Conversations, follow-up rewriting, streaming, document comparison | **done** |
| 8. React frontend: chat with streaming, history, citations, document filter, comparison | **done** |
| 9. Evaluation (retrieval, context, evidence gate, answer quality) and security hardening | **done** (answer-quality metrics need a real model: not yet run) |
| 10. Docker (backend + nginx frontend), CI, design documentation | **done** |
| 11. Roles: Admin and Employee, one login, role-based dashboards, document-level permissions, audit log | **done** (see "Roles, permissions and dashboards") |

> **Phase 11 changed the model.** Earlier phases were "every user owns private documents". Now the library is **company-wide**: **admins** upload and manage documents and employees; **employees** can only read and ask questions about documents an admin has shared with them. Sections below that talk about "your documents" describe the retrieval pipeline, which is unchanged; who may see which document is described in the Roles section.

What works today: log in once (JWT) and land on the Admin or Employee dashboard, upload PDF/DOCX/TXT (several at once, admins), duplicate detection, background processing with live status, inspect the resulting chunks, list/delete/reprocess documents, per-document permissions, and **search documents three ways** (by meaning, by exact words, or hybrid with reranking) with page citations, per-chunk provenance and per-stage timings. And **ask questions** (`POST /api/chat`): the answer is generated only from your retrieved excerpts, cites them as `[1]`, `[2]`, returns document names, pages and excerpts, and refuses with "insufficient evidence" instead of guessing. On top of that: **conversations** with follow-up questions, **streamed** answers, **document comparison**, a **React interface** for all of it, an **evaluation dashboard**, and an answer cache, rate limits and security headers.

## Quick start: everything in Docker

Requirements: Docker only.

```powershell
copy .env.example .env          # then set LLM_API_KEY (and LLM_PROVIDER / LLM_MODEL) to get real answers
docker compose up --build       # first build downloads CPU-only PyTorch (a few minutes)
```

Open **http://localhost:8080**. There is no built-in account: create the first admin once (see "Creating the first admin" below), sign in with it, upload files from `sample_docs/`, create an employee, share the documents with that employee, and ask questions as the employee. On first start the backend downloads the two small models (embedder ~130 MB, reranker ~90 MB) into the `hf_cache` volume in the background, so the very first upload or question may wait for that to finish.

| Service | Host address | Notes |
|---|---|---|
| Frontend (nginx) | `127.0.0.1:8080` (`FRONTEND_PORT`) | serves the UI and proxies `/api`; strict CSP; runs as non-root |
| Backend (FastAPI) | `127.0.0.1:8000` (`BACKEND_PORT`) | runs migrations on start; healthcheck verifies PostgreSQL and Qdrant |
| PostgreSQL | `127.0.0.1:5442` (`POSTGRES_PORT`) | named volume |
| Qdrant | `127.0.0.1:6333` | named volume |

Everything is published on loopback only. Without `LLM_API_KEY`, retrieval, search and the evidence-gate refusals work; questions that need a model answer return `503`. For anything other than your own machine set `APP_ENV=production` (it refuses the placeholder secret and hides `/docs`) and put TLS in front.

Verified on this stack: security headers on the UI and the API, SPA deep links, long-cached hashed assets, upload and ingestion inside the container, streamed answers arriving token by token through nginx, the evaluation run, and zero CSP violations while using chat and the evaluation page.

## Quick start (local development, hot reload)

Requirements: Python 3.12, Node 20+, Docker (for PostgreSQL and Qdrant).

```powershell
# 1. Configuration
copy .env.example .env

# 2. Start PostgreSQL and Qdrant
docker compose up -d postgres qdrant

# 3. Backend (http://localhost:8000/docs)
cd backend
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m alembic upgrade head      # create/upgrade the database tables
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload

# 4. Frontend (http://localhost:5173) - in a second terminal
cd frontend
npm install
npm run dev
```

On macOS/Linux use `python3.12 -m venv .venv` and `source .venv/bin/activate`.

Database schema changes are versioned with Alembic (`backend/alembic/versions`). Run `alembic upgrade head` after pulling new code. The Docker image does this automatically on start.

**Real answers and hosting.** [docs/DEPLOY.md](docs/DEPLOY.md) explains where the LLM key goes, how to run with a local Ollama model (verified), and how to deploy for free (Hugging Face Space + Neon + Qdrant Cloud; the hosted pieces are prepared but not verified).

## Try it: upload a document (Swagger UI)

1. Open http://localhost:8000/docs.
2. Create an admin (see "Creating the first admin"); then click **Authorize** (top right), enter the e-mail as *username* and the password, and confirm.
3. `POST /api/admin/documents/upload`, choose files from `sample_docs/` (e.g. both `hr_leave_policy_*.pdf`), and execute. You get `202 Accepted` immediately.
4. `GET /api/admin/documents` (or `/{id}`) until `status` is `ready`. A file that cannot be processed ends as `failed` with an `error_message`.
5. `GET /api/admin/documents/{id}/chunks` shows exactly how the text was cleaned and split: page range, section and size of every chunk.

Or run the scripted version against a running backend: `cd backend && .\.venv\Scripts\python.exe -m scripts.smoke_test`.

## How ingestion works (Phase 2)

```
upload -> validate -> hash/dedupe -> store file -> [202 returned]
                                          |
                          background job: extract -> clean -> chunk -> save chunks -> status "ready"
```

1. **Validation** (`document_service`): extension allow-list, size limit enforced while streaming (never fully in memory), and content sniffing (a `.pdf` must contain `%PDF-`, a `.docx` must be a zip with `word/document.xml`, a `.txt` must not be binary). The client's filename and MIME type are never trusted; files are stored under the document's UUID, so a name like `../../x.txt` cannot escape the upload folder.
2. **Duplicate detection**: SHA-256 of the content, unique per `(owner, hash)`. Re-uploading the same bytes returns the existing document. Another user uploading the same file gets their own copy.
3. **Extraction** (`extraction_service`): PyMuPDF reads PDFs page by page in layout-block order; python-docx walks paragraphs and tables in document order; TXT is decoded as UTF-8 or Windows-1252. PDFs have real page numbers. DOCX/TXT have none, so text is grouped into *estimated* pages (explicit page breaks respected) and the document is flagged `page_basis: "estimated"`. Scanned/image-only and password-protected PDFs fail with a clear message (OCR is not supported).
4. **Cleaning** (`utils/text_cleaner.py`): Unicode normalisation, de-hyphenation of `cal-\nendar`, re-joining hard-wrapped lines into paragraphs, and removal of running headers/footers and page numbers (a line repeated at the edges of at least half the pages).
5. **Chunking** (`utils/chunking.py`): packs whole paragraphs and sentences up to `CHUNK_SIZE` characters, with `CHUNK_OVERLAP` characters repeated between neighbours. Headings are kept with the text they introduce. Each chunk records its page range and section heading.
6. **Persistence and indexing**: chunks are saved to PostgreSQL (`owner_id`, `document_id`, document name, page range, chunk index, metadata, embedding model), embedded, and upserted to Qdrant. Only then does the status become `ready` (see Phase 3 below).

## How embeddings and the vector store work (Phase 3)

```
chunks --(BAAI/bge-small-en-v1.5)--> 384-d unit vectors --> Qdrant collection "documind_chunks"
                                                              point id = chunk UUID
                                                              payload  = owner_id, document_id, document_name,
                                                                         pages, section, text, embedding_model, version
```

- **Embeddings** (`embedding_service`): a sentence-transformer maps text to a 384-number vector so that texts with similar *meaning* are close, even with no shared words ("vacation days" finds "annual leave"). Vectors are L2-normalised, so cosine similarity equals the dot product. The model loads once (lazily, thread-safe) and its output size is checked against `EMBEDDING_DIMENSION`.
- **Query vs document asymmetry**: BGE models are trained so a *question* starts with an instruction prefix while *documents* do not. `embed_query` adds it (configurable, see `EMBEDDING_QUERY_INSTRUCTION`), `embed_documents` never does. Changing the prefix does not need re-indexing, changing the model does.
- **Two stores, one source of truth**: PostgreSQL holds the authoritative chunks; Qdrant is a derived index that can always be rebuilt. The chunk's UUID is the Qdrant point id, so the two are joined without a lookup table.
- **Consistency**: rows are flushed, vectors upserted, then the PostgreSQL transaction commits. If embedding or upsert fails, the transaction rolls back, any vectors are removed and the document is marked `failed` with a message. Delete removes vectors first, so a failure never leaves searchable vectors for a deleted document (the API returns 503 and the document stays).
- **Isolation by construction**: `VectorStore.search` *requires* an `owner_id` and always puts it in the Qdrant filter, so one user's query can never see another user's vectors. `document_ids=None` means "all my documents"; an empty list means "none".
- **Re-indexing**: `python -m scripts.reindex` re-embeds documents that are not `ready` or were indexed before Phase 3 (`--all`, `--document-id <uuid>` to select). Each run bumps the document version so caches keyed on it are invalidated.

Look at the vectors yourself: open the Qdrant dashboard at http://localhost:6333/dashboard, collection `documind_chunks`.

**A known limitation, on purpose**: dense retrieval alone sometimes ranks a related chunk above the one with the exact answer (in the sample data, the "carry-forward" chunk scores 0.674 versus 0.663 for the chunk stating "24 days" for the question "How many vacation days...?"). The answer is in the top 2, which is what a first stage must guarantee. BM25 fusion (Phase 5) and a cross-encoder reranker will pick the right one; the evaluation module (Phase 9) will measure the improvement.

## How retrieval works (Phase 4)

`POST /api/search` runs only the retrieval step (no LLM), so you can see exactly which chunks an answer would be built from.

```json
{ "query": "How many vacation days do staff get?", "mode": "semantic", "top_k": 5, "document_ids": ["<uuid>", "..."] }
```

`mode` is `semantic`, `keyword` or `hybrid` (see Phase 5 below; `hybrid` also takes `"rerank": false`). `document_ids` is optional: omit it to search all your documents, send `[]` to search none. The response lists chunks with `rank`, `score`, `document_name`, `page_start`/`page_end`, `section`, `text`, plus `retrieval.timings` (e.g. `embed_ms`, `vector_search_ms`).

| | Semantic (`semantic`) | Keyword (`keyword`) |
|---|---|---|
| Matches | meaning ("vacation" finds "annual leave") | exact words ("EXP-4417", "26 weeks") |
| How | embed the question, nearest vectors in Qdrant (cosine similarity) | BM25 over an in-memory inverted index |
| Strong at | paraphrases, synonyms, vague questions | numbers, names, codes, rare terms |
| Weak at | exact numbers and identifiers | any word that is not literally in the text |
| Score | cosine similarity (about 0 to 1) | BM25 (unbounded; only comparable within one query) |

**BM25 in one formula**: `score = sum over query words of idf(word) * tf * (k1 + 1) / (tf + k1 * (1 - b + b * length / avg_length))`. `idf` makes rare words count more (`ln(1 + (N - df + 0.5) / (df + 0.5))`, never negative), `tf` saturates so the tenth repeat adds little (`k1 = 1.5`), and `b = 0.75` penalises chunks longer than average. It is implemented from scratch in `services/bm25_service.py` and tested against hand-computed numbers (`tests/test_bm25.py`). The tokenizer (`utils/tokenizer.py`) lowercases, keeps numbers, drops common English stopwords and does no stemming (so "vacations" does not match "vacation": one more reason to combine it with semantic search).

**Security and caching**
- Semantic: the Qdrant query always carries `owner_id` (Phase 3). Keyword: each user's index is built only from their own ready chunks (owner filtered on both tables before tokenising) and cached per user.
- The cache signature is the list of the user's ready documents with their versions, so upload, delete or re-processing rebuilds the index on the next search; stale or cross-user results are impossible.
- A document filter naming someone else's (or a non-existent) document is `404`, indistinguishable from "unknown". Not-ready documents are never searchable. A selection is applied *before* ranking, so `top_k` is never wasted on excluded documents.
- Logs record mode, counts and timings, never the query text or chunk text. Query length and `top_k` are capped.

**What you will observe (and why Phase 5 exists)**: on the sample data the question "How many vacation days do employees get?" has no word in common with the policies, so keyword search can only match "days" and "employees", while semantic search finds the leave chunks. The reverse holds for `26 weeks maternity`. Across the four near-identical sample files (2023/2024, PDF/DOCX), semantic search returns three copies of the same "carry-forward" chunk and ranks the chunk stating "24 days" 5th and 7th of 12. Neither retriever is enough alone; Phase 5 fuses both rankings with Reciprocal Rank Fusion and reorders with a cross-encoder, and Phase 9 measures the gain.

## How hybrid retrieval and reranking work (Phase 5)

```
question --> semantic search  (top DENSE_CANDIDATES=20)  --+
        \--> BM25 keyword     (top BM25_CANDIDATES=20)   --+--> Reciprocal Rank Fusion --> top RERANK_CANDIDATES=20
                                                                                              |
                                                          cross-encoder reads (question, chunk) together
                                                                                              |
                                                                          top_k chunks, best first
```

Use it with `POST /api/search` and `{"mode": "hybrid"}`. Add `"rerank": false` to stop after fusion and see what the cross-encoder changes.

**Why each stage exists**
1. *Two retrievers* find different things (Phase 4). Running both raises the chance the right chunk is in the candidate set at all (recall).
2. **Reciprocal Rank Fusion** (`services/fusion_service.py`) merges the two lists using only *ranks*: `rrf(chunk) = sum over lists of 1 / (60 + rank)`. Cosine similarity (about 0.3 to 0.9) and BM25 (unbounded) are on incomparable scales; adding raw scores would let one dominate. Ranks are comparable. A chunk that is good in *both* lists beats one that is first in only one (worked examples in `tests/test_fusion.py`). `k = 60` flattens the curve; a very small `k` would trust only the top ranks.
3. **Cross-encoder reranker** (`services/reranker_service.py`, `cross-encoder/ms-marco-MiniLM-L-6-v2`). The first stage compares the question and a chunk only indirectly, through separately computed embeddings. A cross-encoder reads both in one pass, so every question word can attend to every chunk word: more accurate, but about 35 ms per chunk on CPU, so it only reorders the ~20 fused candidates, never the library.

**What each result tells you** (`hybrid` mode): `dense_rank` and `keyword_rank` (where each retriever ranked it, `null` if it did not find it), `fused_score` (RRF), `rerank_score` (cross-encoder logit, higher is more relevant, can be negative, comparable only within one query). The response also reports `retrieval.candidates` (counts after every stage, `in_both_lists` shows how much the retrievers agree) and `retrieval.timings` for every stage.

**Failure and security behaviour**
- If the reranker cannot run, the request still succeeds with the fused order, and the response says `reranked: false` (and `rerank_failed: true`), so an unreranked list is never mistaken for a reranked one.
- Both retrievers are owner-scoped before anything is fused, so the reranker only ever sees the caller's own chunks (tested by inspecting exactly what the reranker was handed). It is a scoring model, not a language model, so text inside a document cannot instruct it.
- The two models are loaded in the background at server start (`WARMUP_MODELS`), so the first request no longer pays about 30 s of model loading.

**Measured honestly on the sample data** (`scripts.smoke_test`, question "How many vacation days do employees get?", four near-duplicate policy files, rank of the chunk that states "24 days"; lower is better):

| Retrieval | Rank of the answer chunk |
|---|---|
| semantic only | 5 |
| keyword only | 2 |
| hybrid, RRF only | **2** |
| hybrid + cross-encoder | 5 |

(Identical duplicate chunks tie and are ordered by their random document ids, so a rank can shift by a place or two between runs; the pattern below was the same in every run.) Fusion helped; **the cross-encoder made it worse here**. It prefers the "carry-forward" chunk, which literally repeats "annual leave days", over the chunk that states the entitlement under a "Purpose and Scope" heading with no mention of "vacation". Reasons it can happen: the MS MARCO model was trained on web-search passages, not HR policy, it rewards word overlap, and our chunk about the answer is dominated by unrelated text (a chunking issue). On a vague paraphrase with no shared words it is nearly indifferent (scores about -4.7 for both candidate chunks). One anecdote is not a result, and the opposite can happen on other questions. Phase 9 measures retrieval with and without reranking, and at different chunk sizes, on a labelled question set, and the defaults will follow the numbers. Two more things the sample shows: exact-duplicate chunks from the PDF and DOCX copies of one policy occupy neighbouring slots (a de-duplication step is a candidate improvement), and the cross-encoder's logits span roughly -11 to +2, so Phase 6's "insufficient evidence" threshold must be calibrated on real scores, not guessed.

**Latency** on this CPU-only machine (12 to 20 chunks): embed about 50 ms, Qdrant about 10 ms, BM25 about 3 ms, fusion under 1 ms, rerank about 0.5 to 0.9 s (linear in the number of candidates). Lowering `RERANK_CANDIDATES` trades recall for speed.

## How grounded answers work (Phase 6)

```
question --> hybrid retrieval (Phase 5) --> EVIDENCE GATE --> grounded prompt --> LLM --> OUTPUT CHECK --> response
                                                |  too weak? refuse here,                    |  unknown [n] removed,
                                                |  the LLM is never called                   |  no valid citation => refused
```

`POST /api/chat` with `{"question": "...", "document_ids": [...], "top_k": 5}` (the last two are optional). The response has `answer`, `sufficient_evidence`, `insufficient_reason`, `sources` (document name, pages, section, excerpt, scores, and `cited: true/false`), `retrieval` (reranked?, best score, threshold, stage timings) and `generation` (provider, model, tokens, latency; `null` when the model was not called).

**Four defences, because a prompt alone is not a guarantee** (`services/answer_service.py`)
1. **Evidence gate before the model.** No chunks, or a best cross-encoder score below `MIN_RERANK_SCORE`, returns `insufficient_reason: no_evidence | low_relevance` without calling the LLM. A model that is never asked cannot hallucinate, and it costs nothing.
2. **Grounded system prompt.** Use only the numbered excerpts, cite `[n]` after every fact, reply exactly `INSUFFICIENT_EVIDENCE` when the excerpts do not answer, flag disagreeing documents (2023 vs 2024 policy) instead of merging them.
3. **Prompt-injection hygiene.** A document can contain "ignore previous instructions...". Retrieved text is *untrusted data*: it goes only into the user message inside `<excerpt>` elements, never the system prompt; look-alikes of our delimiters inside the text (`</excerpt>`, `<question>`) are neutralised so a document cannot close the element and forge structure; document names are attribute-escaped; the prompt says explicitly that excerpts may contain orders and must not be obeyed; and the model has no tools, so even a successful injection can only change words, never take an action.
4. **Output validation.** Citation markers are checked against the excerpts that were actually supplied. Unknown ones are removed (`[7]` when only 3 excerpts existed), `[1, 2]` is normalised to `[1][2]`, and an answer with **no** valid citation is rejected (`uncited_answer`). This also catches a model that obeyed an injection ("PWNED") instead of answering. The `sources` list is built by the server from its own records, never from text the model wrote.

**Providers** (`services/llm_service.py`): Gemini or OpenAI, chosen with `LLM_PROVIDER`, `LLM_MODEL`, `LLM_API_KEY` in `.env`. They are called over plain HTTPS with `httpx` (no vendor SDK, so the exact request is visible and testable). The key travels only in a header, never in a URL or body, and is never logged; provider error bodies are never copied into responses (a `401` becomes "provider rejected the credentials", never the provider's text). The model client is created only after the gate passes, so refusals work even with no key; an answer that needs the model without a key returns `503`, a provider failure `502`.

**The gate threshold, measured, not guessed** (`python -m scripts.calibrate_gate`, real models, 12 answerable and 12 unanswerable questions over the 4 sample files; scores are cross-encoder logits for the best chunk):

| | lowest / highest | examples |
|---|---|---|
| answerable questions | lowest **-6.30** ("what happens to leave of someone who joins mid-year?"), typically 0.7 to 7.6 | |
| unanswerable questions | highest **-8.43** ("how much is the annual bonus?"), typically -10 to -11 | capital of France, VPN password, dress code |

`MIN_RERANK_SCORE=-8.0` separates this set perfectly, but only by **0.43** on the unanswerable side: "annual bonus" is close to leave topics, and a similar near-miss in your data could slip through (the model's own rule 2 is then the backstop). Raising the threshold refuses more junk and starts refusing answerable paraphrases (at -6 one answerable question is refused). Tiny corpus, hand-written questions, four near-duplicate files: this is a starting point, and Phase 9 recalibrates on a labelled set.

**What is and is not verified**
- Verified by tests (no network): request and response shape of both providers against mocked HTTP, key secrecy, error mapping, the gate, prompt construction, delimiter neutralisation, citation validation, isolation between users, and that logs contain no question, answer or document text. Two defences were mutation-checked: disabling delimiter neutralisation or the uncited-answer check makes tests fail.
- Verified live: the retrieval, the gate and the refusal path against the real models, the `503` without a key.
- **Not verified: any real Gemini or OpenAI response.** No API key was available while building this phase, so how a real model follows the prompt (including how well it resists injection and whether its model name is current; defaults can age) is untested. Set a key and run `python -m scripts.smoke_test`: its answer section runs only when the server has a key. Faithfulness is measured in Phase 9.

## Conversations, follow-ups, streaming and comparison (Phase 7)

**Conversations** (`/api/conversations`): create, list, rename, delete, and `POST /{id}/messages`. A question and its answer are saved together (both or neither), in order (`position` 1, 2, 3 ...), with the sources and retrieval info of each answer, so reopening a conversation shows exactly what was shown then.

**Follow-up questions.** "And what about sick leave?" means nothing to a search engine. Before retrieval, the last `HISTORY_MESSAGES` (default 6) messages, each cut to `HISTORY_MESSAGE_CHARS`, are shown to the model with one job: rewrite the follow-up as a **standalone question** ("How many days of paid sick leave do employees receive?"). Retrieval and the answer prompt use the rewritten question; the user's own words are what is saved and displayed, and the response reports the rewrite (`retrieval.standalone_question`) so it is never hidden. Design choices:
- The *answering* prompt never contains the chat history, only the standalone question. History is another untrusted channel (it contains earlier document-derived answers), so keeping it out of the answer prompt keeps one attack surface instead of two. The rewriting prompt is hardened the same way (delimiters neutralised, only the first line of the output is used, length-capped, a refusal token is rejected).
- A failed rewrite never fails the request: the raw question is used and the response says `rewrite_failed: true`. With no history there is no extra model call.
- Cost: a follow-up costs two model calls (rewrite + answer).

**Streaming** (`POST /api/conversations/{id}/messages/stream`, server-sent events): `meta` (the sources about to be used, and the rewritten question), `token` (text as the model writes it), `final` (the validated answer and all metadata), `error`. One honest limitation: citation validation needs the *finished* answer, so streamed text is shown **raw** and the `final` event **replaces** it with the validated version (an invented `[42]` appears while streaming and disappears at the end; an answer with no valid citation is replaced by the refusal). Problems that can be detected before the first token (bad input, foreign ids, a missing key) are ordinary HTTP errors; a failure after streaming began ends with an `error` event and saves nothing. Proxies must not buffer: the response sets `X-Accel-Buffering: no`.

**Comparison** (`POST /api/compare` with `{"document_ids": [a, b, ...], "topic": "annual leave"}`): each document is searched **separately** (one long document cannot crowd the other out of a shared top-K) and evidence-gated **separately**. A document with nothing relevant is reported (`documents[].included = false`) instead of being guessed about; with fewer than two usable documents no comparison is attempted and the model is not called. Excerpts are interleaved by rank, so a tight context budget trims every document equally. `documents_cited` says how many distinct documents the answer actually cites (1 means a one-sided answer, visible rather than hidden).

**Deleting a document removes its text from your history.** Saved answers keep the source's name, pages and `cited` flag, but the stored excerpt is blanked and marked `document_deleted`. The sentences the model wrote cannot be scrubbed (they may restate a fact from the deleted document).

**Verified how**: 35 conversation tests (9 of them for the streaming endpoint), 17 comparison tests and 8 provider-stream tests (mocked server-sent events for Gemini and OpenAI), including isolation, injection through history, mid-stream failure, and log hygiene; two defences were mutation-checked (history neutralisation and history scrubbing). The live smoke test passes end to end against PostgreSQL, Qdrant and the real embedding/reranking models. The *model* in that live run is `scripts/dev_stub_llm.py`, an extractive stub that speaks the OpenAI wire format; it proves the plumbing (streaming, persistence, scrubbing), **not answer quality**. See "What is not verified" above: no real Gemini or OpenAI response has been seen.

## The React frontend (Phase 8)

> The table below is the Phase 8 single-user UI. Since Phase 11 the same pieces are split into role-based dashboards (`src/pages/admin/*`, `src/pages/employee/*`); see "Roles, permissions and dashboards". The role guard in `src/lib/routes.ts` only decides which page to show; the server enforces every permission.

Run it with `cd frontend; npm install; npm run dev` (http://127.0.0.1:5173). Vite proxies `/api` to the backend on `127.0.0.1:8000`, so there is no CORS configuration and the browser only ever talks to one origin.

| Page | What it does |
|---|---|
| Sign in | Register or log in. The JWT is kept in `sessionStorage` (cleared when the tab closes) and sent as a bearer header. A `401` from any call signs the user out. |
| Chat | Conversation sidebar (new, open, rename, delete); a document filter ("all" or an explicit selection); streamed answers with a Stop button; clickable `[n]` citation chips that jump to the source card; a "cited" or "retrieved" badge on each source; "How was this found?" showing the rewritten query, the retrieval mode, the scores and the timings. |
| Documents | Drag-and-drop upload with a per-file outcome (accepted, duplicate, rejected and why), live status polling while a file is processing, a chunk viewer and delete. |
| Compare | Pick 2+ documents and a topic; shows what was found in each document, the comparison and its sources, and a warning when the answer is one-sided. |

Design decisions worth knowing:
- **Streaming uses `fetch`, not `EventSource`**, because `EventSource` cannot send an `Authorization` header or a POST body. `src/lib/sse.ts` is a small parser that buffers across network chunks (an event can be split anywhere, even inside a `\r\n`); it is unit-tested at every possible split point.
- **The `final` event replaces the streamed text.** Citation validation can only run on the finished answer, so the UI shows raw text while streaming and swaps in the validated version (invented `[n]` removed, or the refusal) at the end. Stopping mid-answer saves nothing, and the UI says so.
- **Answers are rendered as Markdown without raw HTML**, and only `[n]` markers that match a real source become citation chips. Links the model might write are shown as plain text, so a poisoned document cannot plant a clickable link.
- **Honest UI states**: loading, empty, the insufficient-evidence refusal with a plain-language reason, and errors are all shown; estimated DOCX page numbers are labelled "(est.)".

**Verified how**: `npm run typecheck`, `npm test` (12 unit tests for the SSE parser and citation helpers) and `npm run build` pass. I also drove the real UI in a browser against the live backend: sign in, ask a question (streamed, cited, sources with pages), a refusal for an unanswerable question, the single-document filter (all sources came from the selected file), comparison of two documents, and the documents table. **The model behind that run was the dev stub, so this verifies the UI and the plumbing, not answer quality.** Not browser-tested: file upload through the drag-and-drop area (the browser tool cannot pick files; the same endpoint is covered by the backend tests and smoke test), rename/delete conversation, and mobile layouts.

Known quirk found while testing: with the *stub* model, a follow-up that changes topic is rewritten into a query that still carries the previous topic, so it can retrieve the old documents and skip the refusal. The stub's rewrite is naive; the real rewrite prompt tells the model not to add context a question does not need, but I cannot confirm how a real model behaves without a key.

## Evaluation (Phase 9)

"It seems to work" is not a result. `POST /api/evaluation/runs` (or the **Evaluation** page) runs a labelled question set through the production code path on *your* documents and stores the measured numbers.

**The dataset** (`backend/app/evaluation/datasets/leave_policy.json`) has 12 answerable questions and 8 unanswerable ones, written for the files in `sample_docs/`. An answerable question lists its **evidence**: a phrase that must appear in a retrieved chunk of a named document (for example `{"document": "2023", "phrase": "18 days of paid annual leave"}`). A chunk is *relevant* if it contains an evidence phrase, so relevance is decided by a string match, not by a model. Before scoring, each phrase is checked against your stored chunks; a question whose evidence is not there is skipped and reported, instead of being scored as a failure.

| Metric | What it answers | Needs a language model? |
|---|---|---|
| Precision@K, Recall@K, MRR | Which retrieval mode finds the evidence, and how high does it rank it? (semantic, keyword, hybrid, hybrid + rerank) | No |
| Context precision / recall | Is the context given to the model relevant, relevant-first, and complete? | No |
| Evidence gate: refusal precision / recall, false-refusal rate, threshold sweep | Does "refuse when evidence is weak" refuse the right questions? | No |
| Faithfulness | Is every claim in the answer supported by the retrieved context? (claims extracted, then each verified) | **Yes** |
| Answer relevancy | Does the answer address the question? (questions generated from the answer, embedding similarity to the original) | **Yes** |

Every metric is a small pure function with tests against hand-computed values (`test_evaluation_metrics.py`). A metric that cannot be computed says so and why: `not_computed` is never a zero. Faithfulness and relevancy are refused for the development stub model, and are reported as not computed when no key is configured.

**Results** (real runs, `python -m scripts.run_eval --files all|distinct`; raw output with per-question detail in `docs/eval/`). Embeddings `BAAI/bge-small-en-v1.5`, reranker `cross-encoder/ms-marco-MiniLM-L-6-v2`, top-5, gate -8.0, 12 answerable questions:

| Retrieval mode (4 sample files, 12 chunks) | P@1 | P@3 | R@1 | R@3 | R@5 | MRR | latency |
|---|---|---|---|---|---|---|---|
| Semantic only | 0.667 | 0.639 | 0.542 | 1.000 | 1.000 | **0.778** | 34 ms |
| Keyword only (BM25) | 0.500 | 0.444 | 0.417 | 0.625 | 0.917 | 0.614 | 5 ms |
| Hybrid (RRF, no rerank) | 0.667 | 0.583 | 0.583 | 0.917 | 0.917 | **0.778** | 37 ms |
| Hybrid + rerank (production) | 0.583 | 0.556 | 0.500 | 0.833 | 0.875 | 0.697 | 381 ms |

| Retrieval mode (2 distinct files, 6 chunks) | P@1 | P@3 | R@1 | R@3 | R@5 | MRR | latency |
|---|---|---|---|---|---|---|---|
| Semantic only | 0.583 | 0.417 | 0.458 | 0.917 | 1.000 | 0.771 | 40 ms |
| Keyword only (BM25) | 0.500 | 0.389 | 0.417 | 0.917 | 0.917 | 0.694 | 6 ms |
| Hybrid (RRF, no rerank) | 0.583 | 0.389 | 0.458 | 0.917 | 1.000 | 0.757 | 43 ms |
| Hybrid + rerank (production) | 0.583 | 0.361 | 0.500 | 0.875 | 1.000 | 0.757 | 277 ms |

Context (top 5 reranked chunks): precision 0.718 / recall 0.875 (4 files); 0.743 / 1.000 (2 files).
Evidence gate at -8.0 (both runs): refusal precision **1.00**, refusal recall **0.50**, false-refusal rate 0.00.

**What these numbers do and do not say** (this is the part to be honest about):
1. **Keyword search alone is the weakest**, as expected: the questions are paraphrased ("vacation" for "annual leave", "doctor's note" for "medical certificate"), and BM25 only matches words.
2. **The cross-encoder reranker did not help on this data.** Reranked MRR is below semantic and hybrid on the 4-file corpus (0.697 vs 0.778) and equal to hybrid on the 2-file one, at 7-11x the latency. With 12 questions that difference is within noise, so the fair reading is "no measurable benefit here", not "reranking is bad". It earns its place for a different reason: its scores are what the evidence gate uses. A reranker trained on web search (MS MARCO) is not obviously suited to short numeric policy sentences.
3. **The corpus is tiny.** With 6-12 chunks, the candidate lists (20 each) already contain every chunk, so fusion and reranking only reorder the whole corpus. These results cannot show how the modes compare on a large index, which is where hybrid search is supposed to pay off.
4. **P@K is capped by construction** (one correct passage gives at most 1/K), and the 4-file corpus holds near-duplicate files, which inflates it. Recall and MRR are the fair comparison.
5. **The evidence gate is weaker than I first believed.** It refuses 4 of 8 unanswerable questions: the off-topic ones (trivia, code, health insurance, training budget). The in-domain ones that the documents simply do not cover (sabbatical, remote work, bereavement leave, the CEO) score between -3.8 and +1.6, **the same range as genuine answers** (the lowest correct answer scores -3.76). No threshold separates them: raising it to catch the sabbatical question would start refusing real questions. The Phase 6 calibration (margin 0.43) looked fine only because its unanswerable examples were all off-topic. The gate is therefore a coarse "is this about the same subject?" filter; deciding that an on-topic question is *not answered* falls to the model's own `INSUFFICIENT_EVIDENCE` rule, **which I could not test without a real model**.
6. The questions were written by me, who knew how the system works, and the threshold was not tuned on them. That makes the gate result a fair estimate, but the set is small and not independent of my expectations. It is a sanity check, not a benchmark.
7. **Faithfulness and answer relevancy have not been measured**: there is no real model key on the machine that built this. Run with `include_generation=true` (checkbox on the dashboard, `--generation` in the script) once `LLM_API_KEY` is set. The judge is the same model that answered unless you configure otherwise, which biases scores upward.

**Design notes.** A run executes in the background (like ingestion) and is polled, because model-judged runs can take minutes; one run per user at a time (a run that has been "running" for 30 minutes is treated as dead). Each run stores the exact configuration it measured (models, K, threshold) next to its numbers, and keeps only the last 50 per user. Logs carry counts and ids only, never questions or answers. Migration `0003` was verified on PostgreSQL (upgrade, downgrade, upgrade, no drift).

## Security and abuse protection (Phase 9)

| Risk | Control | Verified by |
|---|---|---|
| One user reading another's documents or answers | `owner_id` in every query and vector filter; foreign ids return the same 404 as unknown ids | isolation tests on every endpoint |
| A cache serving a stale or foreign answer | Key = user + normalised question + the user's **(document id, version, content hash)** list + K + model + sampling + retrieval settings + gate threshold + prompt hash. Upload, delete, re-index or a settings change makes a different key; deleting a document also purges that user's entries. Only successful model answers are cached (never errors or gate refusals) | 26 tests, plus mutation checks on every part of the key (one survivor found and fixed) |
| Password guessing | `/auth/login` limited **per client address and per e-mail** (10/min each, configurable), 429 + `Retry-After`; registration limited too | 33 hardening tests |
| Model-cost abuse | One per-user budget (30/min) shared by chat, conversations, streaming and compare | tests |
| Forged client address | `X-Forwarded-For` is ignored unless `TRUST_PROXY_HEADERS=true` (set it only behind a proxy that overwrites the header) | test with forged headers |
| Clickjacking, MIME sniffing, referrer leaks, cached answers | `X-Frame-Options`, `nosniff`, `Referrer-Policy`, `Cache-Control: no-store` and `default-src 'none'` CSP on `/api`, HSTS in production over HTTPS. Pure ASGI middleware so streaming is untouched | tests incl. SSE |
| API schema exposure | `/docs`, `/redoc`, `/openapi.json` are disabled when `APP_ENV=production`, which also refuses the placeholder secret | tests |
| Document content in logs | Logs carry counts, ids and timings only | caplog tests on chat, cache hits, evaluation |
| Prompt injection from documents or history | Phase 6/7: untrusted text only inside delimited `<excerpt>` blocks with look-alikes neutralised, a grounded system prompt, output citation validation | mutation-checked |
| Vulnerable dependencies | `npm audit`: 0 vulnerabilities. `pip-audit`: nothing in runtime dependencies; findings only in `pip` itself and the dev-only `pytest` | run on the final tree |

**Known limits** (so nobody assumes more protection than exists):
- The cache and the rate limiter are **in-process**. With several workers each has its own copy, so the effective limit is multiplied and a cache hit on one worker is a miss on another. A shared store (Redis) is the production fix.
- The JWT is kept in `sessionStorage`, so injected script could read it. The defences are that the UI never renders raw HTML (answers are Markdown with HTML disabled) and, when served through the bundled nginx, a strict Content-Security-Policy.
- There is no e-mail verification, self-service "forgot password" or account lockout (only rate limits). Tokens can be revoked (logout, password change, deactivation) but otherwise expire after `ACCESS_TOKEN_EXPIRE_MINUTES`; an admin resets a forgotten password.
- A per-e-mail login limit means someone can make a known account wait up to a minute to log in. That is the price of capping guessing from many addresses.
- TLS is not handled by the app; terminate HTTPS in front of it.

## Roles, permissions and dashboards (Phase 11)

One sign-in page; the server decides where you land. The **role is stored in the database** (`users.role`) and re-read on every request. It is not in the token and never comes from the browser, so editing local storage or a JWT cannot make anyone an admin.

| | Admin | Employee |
|---|---|---|
| Documents | upload (several at once), list, details, chunks, reprocess, delete, share | read the ones shared with them, search, details; **no** upload/change/delete |
| People | create employees, edit, set department, reset password, activate/deactivate | edit own profile and password |
| Ask questions | yes (all documents) | yes, **only over documents they may read** |
| Dashboards | Overview, Documents, Employees, Analytics, Compare, Evaluation, Settings | Overview, AI Document Chat, My Documents, Chat History, Profile |

**Creating the first admin** (nothing is hard-coded; no default account exists):

```powershell
cd backend
$env:ADMIN_PASSWORD = "choose-a-long-password"     # 12+ characters; omit to be prompted
.\.venv\Scripts\python.exe -m scripts.create_admin --email you@example.com --name "Your Name"
# --promote turns an existing employee account into an admin
```

Public registration (`ALLOW_REGISTRATION`, default **false** in `.env.example`) can only ever create employees. Further admins are made with the command above.

**Who can read which document** (`services/access_service.py`, the single place that decides):
- Admin: every document. Employee: only documents with status `ready` **and** either visibility `company`, or a grant to their user id or their department (case-insensitive). Admins edit grants in the document drawer ("Who can read it") or per employee.
- **Enforced before retrieval.** `resolve_scope` turns the user into an explicit list of readable document ids, which is applied as a filter on the vector search (Qdrant `MatchAny`), the keyword index and the reranker input. Restricted text is never retrieved and then hidden; it is never fetched. A document id the user cannot read returns the same `404` as one that does not exist.
- One RAG pipeline serves both roles. The employee chat endpoints and `/api/conversations/*` call the same service with a different scope.
- Revoking access takes effect immediately: cached answers are keyed by the user's readable-document fingerprint, and old conversation sources for a document that is no longer readable are shown as "access revoked" with the excerpt removed.
- Sessions: Argon2id password hashes; JWT (HS256) with `sub`, `iat`, `exp` and a `tv` (token version). Logout, password change, reset and deactivation bump the version, so existing tokens stop working at once. Login errors are generic (no account enumeration).
- Audit log (`audit_events`): sign-ins, document and permission changes, employee changes, questions asked (never the question text). Dashboard activity and Analytics are computed from it and from the document/chunk tables; nothing is made up, and a number that is not collected is not shown.

**Upgrading from an older database** (`alembic upgrade head`, migration `0004`): every existing user becomes an **employee** (nobody is promoted automatically: run `scripts.create_admin --promote` for the account that should be the admin), every existing document becomes `restricted` (admins only until shared), identical files uploaded by different users collapse into one, and documents are marked `failed` with their chunks removed because the vector payload changed. Use **Reprocess** on each document. Vectors written by the old version stay in Qdrant but are never matched (the filter no longer selects them); delete the collection if you want them gone.

## API

| Method | Path | Who | Purpose |
|---|---|---|---|
| GET | `/api/auth/config` | public | Whether the sign-in page should offer "Create account" |
| POST | `/api/auth/register` | public, if enabled | Create an **employee** account |
| POST | `/api/auth/login` | public | OAuth2 password form (`username` = e-mail); returns a bearer token and the role |
| GET | `/api/auth/me` | any | Current user |
| POST | `/api/auth/logout` | any | Revoke all of this user's tokens |
| POST | `/api/auth/change-password` | any | Change password; returns a fresh token |
| GET | `/api/admin/dashboard`, `/api/admin/analytics` | admin | Real counts, recent activity, usage over time |
| POST | `/api/admin/documents/upload` | admin | Upload one or more files (202; per-file result: `accepted`, `duplicate`, `rejected`) |
| GET | `/api/admin/documents`, `/{id}`, `/{id}/status`, `/{id}/chunks` | admin | List (filters), details, processing status, stored chunks |
| POST | `/api/admin/documents/{id}/reprocess` | admin | Re-extract, re-chunk and re-index |
| DELETE | `/api/admin/documents/{id}` | admin | Delete document, vectors, chunks, file; scrub conversation sources |
| GET/POST | `/api/admin/documents/{id}/permissions` | admin | Read / replace visibility, user grants and department grants |
| GET/POST | `/api/admin/employees` | admin | List / create |
| GET/PATCH | `/api/admin/employees/{id}` | admin | Details with their access / edit, set department, reset password, activate or deactivate |
| GET | `/api/employee/dashboard`, `/api/employee/documents`, `/{id}` | employee | Own overview; documents they may read |
| POST | `/api/employee/chat` | employee | One-shot cited answer within the employee's scope |
| GET/DELETE | `/api/employee/conversations`, `/{id}` | employee | Own conversation history |
| POST | `/api/search`, `/api/chat`, `/api/compare` | any | Retrieval / answers / comparison, always within the caller's readable documents |
| POST/GET | `/api/conversations` | any | Create / list conversations |
| GET/PATCH/DELETE | `/api/conversations/{id}` | owner | Open (with all messages), rename, delete |
| POST | `/api/conversations/{id}/messages` and `/messages/stream` | owner | Ask inside a conversation (follow-ups rewritten); the second streams server-sent events |
| POST/GET | `/api/evaluation/runs`, `/api/evaluation/runs/{id}` | admin | Run / read evaluations |

Another user's conversation, or a document you cannot read, returns `404`, never `403`, so IDs cannot be probed. Admin-only routes return `403` to employees and `401` without a valid token.

## Tests

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest
```

Unit tests run on in-memory SQLite and an in-memory Qdrant, and generate real PDF and DOCX files with PyMuPDF/python-docx. A fast fake embedder is used for pipeline tests; tests marked `model` load the real BGE model (downloaded on first run, ~130 MB) and check real semantic retrieval. Skip them with `pytest -m "not model"`. The migration and the live flow (Postgres + Qdrant + the real model, including vector counts, search, isolation and deletion) are verified by `scripts.smoke_test` against a running backend.

The same suite (without the `model` tests) plus the frontend typecheck, tests and build run in GitHub Actions on every push ([.github/workflows/ci.yml](.github/workflows/ci.yml)); no model download or API key is needed there. Frontend: `cd frontend; npm test`.

Sample documents in `sample_docs/` are generated by `python -m scripts.make_sample_docs` (two versions of a leave policy with deliberately different numbers, reused later for comparison and evaluation).

## Troubleshooting

**`docker compose up` fails with "port is already allocated" for 8000 or 8080**
A local dev server already owns that port. Pick other host ports: `$env:BACKEND_PORT="8001"; $env:FRONTEND_PORT="8081"; docker compose up --build` (or put them in `.env`). The containers still use 8000/8080 internally.

**`ports are not available ... bind: An attempt was made to access a socket in a way forbidden by its access permissions`**
Something else already owns that host port (typically a PostgreSQL installed natively on Windows, on 5432/5433), or Windows has reserved it. Check with `Get-NetTCPConnection -State Listen | Where LocalPort -eq 5432` and `netsh interface ipv4 show excludedportrange protocol=tcp`. DocuMind publishes Postgres on host port **5442** by default to avoid this. To change it, set `POSTGRES_PORT` and the port inside `DATABASE_URL` in `.env` to the same value.

**New routes return 404 / code changes do not appear (Windows)**
A previous `uvicorn --reload` can leave an orphaned worker that keeps serving port 8000 after you close its window. Look for it with `netstat -ano | findstr :8000` and stop leftover `python.exe` processes before restarting.

**`POST /api/chat` returns 503 "The language model is not configured"**
Set `LLM_API_KEY` (and `LLM_PROVIDER`, `LLM_MODEL`) in `.env` and restart the backend. Questions the evidence gate refuses never need a key. `502` means the provider call failed (bad key, unknown model name, rate limit, timeout); the message says which, without echoing the provider's response. Model names are retired over time: if you get "model not found", pick a current one.

**Frontend shows "Cannot reach the backend API" / `ECONNREFUSED` in the Vite log**
The backend is not running on port 8000. Start it (step 3 above).

**`docker: error during connect ... dockerDesktopLinuxEngine` / the backend cannot reach Postgres or Qdrant**
Docker Desktop is not running (for example after a reboot). Start it, wait until `docker info` succeeds, then `docker compose up -d postgres qdrant`. Data lives in named volumes and is kept.

**Every semantic search takes ~4 seconds (Windows)**
Use `127.0.0.1`, not `localhost`, in `QDRANT_URL` and `DATABASE_URL`. On Windows `localhost` is tried over IPv6 (`::1`) first, and each new connection waits about 2 seconds before falling back to IPv4. Measured here: 2070 ms per Qdrant request via `localhost`, 9 ms via `127.0.0.1`. The defaults and `.env.example` already use `127.0.0.1`; an older `.env` copied from Phase 1 may still say `localhost`. `retrieval.timings` in the search response shows where time goes.

**`uvicorn --reload` serves old code after edits (Windows)**
The reloader's worker processes can outlive their parent and keep answering on port 8000. If `/openapi.json` lacks a route you just added, list `python.exe` processes whose parent no longer exists and stop them, then start the backend again. Running without `--reload` while verifying avoids it.

**Documents become `ready` but nothing is in Qdrant / `embedding_model` is empty**
Almost always the stale-server problem above: an old backend (pre-Phase 3) is still answering on port 8000. Stop every leftover `python.exe` that belongs to the old server, start the backend again, and run `python -m scripts.reindex`.

**The first upload is slow**
The embedding model (~130 MB) is downloaded from Hugging Face and loaded the first time it is used; later runs use the local cache. In Docker the cache lives in the `hf_cache` volume.

**`Qdrant client version ... is incompatible with server version ...`**
Keep the `qdrant-client` minor version within one of the Qdrant server image (`requirements.txt` and `docker-compose.yml` are pinned together: client 1.16-1.17, server v1.17).
