# DocuMind AI

An intelligent, RAG-based document research assistant. Upload PDF, DOCX and TXT files, ask questions in natural language, and get answers grounded in your documents, with source names, page numbers and excerpts. If the documents don't contain the answer, the system says so instead of guessing.

> **Status:** under active development, built phase by phase. See [docs/PLAN.md](docs/PLAN.md) for the architecture and roadmap. This README is expanded as each phase lands.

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
| 9-10. Evaluation, hardening, Docker | planned |

What works today: register/log in (JWT), upload PDF/DOCX/TXT (several at once), duplicate detection, background processing with live status, inspect the resulting chunks, list/delete documents, strict per-user isolation, and **search your documents three ways** (by meaning, by exact words, or hybrid with reranking) with page citations, per-chunk provenance and per-stage timings. And **ask questions** (`POST /api/chat`): the answer is generated only from your retrieved excerpts, cites them as `[1]`, `[2]`, returns document names, pages and excerpts, and refuses with "insufficient evidence" instead of guessing. There is no conversation memory yet (Phase 7).

## Quick start (local development)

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

## Try it: upload a document (Swagger UI)

1. Open http://localhost:8000/docs.
2. `POST /api/auth/register` with an e-mail and a password of 8+ characters.
3. Click **Authorize** (top right), enter the e-mail as *username* and your password, and confirm.
4. `POST /api/documents/upload`, choose files from `sample_docs/` (e.g. both `hr_leave_policy_*.pdf`), and execute. You get `202 Accepted` immediately.
5. `GET /api/documents` (or `/{id}/status`) until `status` is `ready`. A file that cannot be processed ends as `failed` with an `error_message`.
6. `GET /api/documents/{id}/chunks` shows exactly how the text was cleaned and split: page range, section and size of every chunk.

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

## API (Phase 2)

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/auth/register` | Create an account |
| POST | `/api/auth/login` | OAuth2 password form (`username` = e-mail) returns a bearer token |
| GET | `/api/auth/me` | Current user |
| POST | `/api/documents/upload` | Upload one or more files (202; per-file result: `accepted`, `duplicate`, `rejected`) |
| GET | `/api/documents` | List your documents (`limit`, `offset`) |
| GET | `/api/documents/{id}` | Document details |
| GET | `/api/documents/{id}/status` | Processing status and error message |
| GET | `/api/documents/{id}/chunks` | Inspect the stored chunks |
| POST | `/api/search` | Retrieve chunks: `semantic`, `keyword` or `hybrid` (RRF + rerank), optional `top_k`, `document_ids`, `rerank` |
| POST | `/api/chat` | Grounded, cited answer from your documents, or an "insufficient evidence" refusal (`question`, optional `document_ids`, `top_k`) |
| POST/GET | `/api/conversations` | Create / list conversations |
| GET/PATCH/DELETE | `/api/conversations/{id}` | Open (with all messages), rename, delete |
| POST | `/api/conversations/{id}/messages` | Ask inside a conversation (follow-ups are rewritten); saves both turns |
| POST | `/api/conversations/{id}/messages/stream` | Same, as server-sent events |
| POST | `/api/compare` | Compare 2+ of your documents on a topic, each gated on its own |
| DELETE | `/api/documents/{id}` | Delete the document, its vectors, its chunks and its file |

Another user's document returns `404`, never `403`, so IDs cannot be probed.

## Tests

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest
```

Unit tests run on in-memory SQLite and an in-memory Qdrant, and generate real PDF and DOCX files with PyMuPDF/python-docx. A fast fake embedder is used for pipeline tests; tests marked `model` load the real BGE model (downloaded on first run, ~130 MB) and check real semantic retrieval. Skip them with `pytest -m "not model"`. The migration and the live flow (Postgres + Qdrant + the real model, including vector counts, search, isolation and deletion) are verified by `scripts.smoke_test` against a running backend.

Sample documents in `sample_docs/` are generated by `python -m scripts.make_sample_docs` (two versions of a leave policy with deliberately different numbers, reused later for comparison and evaluation).

## Troubleshooting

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
