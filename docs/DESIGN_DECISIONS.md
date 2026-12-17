# Design decisions (and how to explain them)

Each section is a decision, the alternatives, why this one, and what it costs. The last section lists what is
**not** verified, because an interviewer will ask and the honest answer is the strong one.

## 1. Architecture in one minute

```
Browser (React SPA)
   |  same origin, /api/*            (nginx serves the UI and proxies the API; SSE passes through unbuffered)
   v
FastAPI backend ----> PostgreSQL   source of truth: users, documents, chunks, conversations, evaluation runs
        |
        +-----------> Qdrant       rebuildable vector index of the chunks (payload carries owner_id / document_id)
        |
        +-----------> LLM API      Gemini or OpenAI (or an OpenAI-compatible gateway); key only from the environment
```

Ingest: validate -> hash -> extract -> clean -> chunk -> embed -> store (background task, status polled by the UI).
Query: condense follow-up -> hybrid retrieval (dense + BM25, fused by RRF) -> cross-encoder rerank -> evidence gate ->
grounded prompt -> LLM -> citation validation -> response (+ optional cache).

## 2. Retrieval

**Why hybrid (dense + BM25) and not just vectors?**
Embeddings capture meaning but blur exact tokens: policy numbers, "2023", names, codes. BM25 is the opposite. The two
fail on different questions, so combining them covers both. We use **Reciprocal Rank Fusion**
(`score = sum 1/(k + rank)`, k = 60) because it needs only ranks: cosine similarities and BM25 scores live on
different scales and cannot be added without fragile normalisation.

**Why a cross-encoder reranker on top?**
Bi-encoders embed query and chunk separately (fast, approximate). A cross-encoder reads them together (slow,
more precise), so it runs only on the ~20 fused candidates. It also gives a calibrated-enough score that the
evidence gate can threshold.
*Honest result:* on our small dataset the reranker did **not** improve MRR (0.778 hybrid vs 0.697 hybrid+rerank on
4 files) and costs ~300 ms vs ~40 ms. With 12 chunks, first-stage retrieval is already near the ceiling, so there is
little left for a reranker to fix. We report this instead of claiming a win; its real value is the score used by the gate.

**Why my own BM25?** A few dozen lines, per-user in-memory indexes rebuilt from Postgres, filtered to exactly the
documents the user may see. It keeps retrieval scoped by `owner_id` without a second search service.

**Chunking:** ~800 characters with 120 overlap, split at paragraph/sentence boundaries, with page range and section
kept as metadata. Small enough to be specific, large enough to hold a full rule; overlap protects sentences that
straddle a boundary. DOCX/TXT have no pages, so "pseudo pages" of ~3000 characters are used and labelled as estimates.

## 3. Grounded answers and "I don't know"

**Evidence gate.** If the best reranker score is below `MIN_RERANK_SCORE` (-8.0), the system refuses *without calling
the LLM*. This saves cost, removes the chance of a confident invention, and is deterministic and testable.
*Measured:* on the 20-question set, refusal precision 1.0, refusal recall 0.5, false-refusal rate 0. The gate
catches off-topic questions; questions that are on-topic but absent from the documents still reach the LLM and rely on
the prompt rule "answer only from the excerpts". That second line of defence is **not verified with a real model**.

**Citations are validated server-side.** The model is told to cite `[n]`; the backend checks every `n` exists in
the excerpts it was given and drops invalid markers. A model cannot cite a document it never saw.

**Prompt injection.** Document text is untrusted. It is only placed inside delimited `<excerpt>` blocks (with look-alike
tags neutralised), the system prompt says the contents are data and never instructions, and the output is checked.
This reduces risk; it does not make injection impossible, and the README says so.

**Follow-ups.** Recent messages are used *only* to rewrite a follow-up into a standalone question for retrieval.
They are not pasted into the answer prompt, so an earlier (possibly wrong) answer cannot become evidence.

## 4. Data and isolation

**Postgres is the source of truth; Qdrant is an index.** If the index is lost or the embedding model changes, a
re-index script rebuilds it from Postgres. Nothing exists only in the vector store.

**Access control is enforced in the query, not after it.** The library is one company workspace (`WORKSPACE_ID` in
`documents.owner_id`; it is a key now, not a user). Before any search, `access_service.resolve_scope(user)` produces an
explicit list of readable document ids: everything for an admin; for an employee, `ready` documents that are
`company`-visible or granted to their user id or department. That list is a Qdrant `MatchAny` filter and also scopes the
BM25 corpus, so restricted text is never retrieved, reranked or sent to the model. A document an employee cannot read
returns the *same* 404 as a nonexistent id, so ids cannot be probed. A test replaces the reranker and the LLM with
spies and asserts they never see restricted text.

**Roles live in the database.** The JWT carries only `sub`, `iat`, `exp` and a token version `tv`; role, active flag and
version are re-read on every request. So a demotion or deactivation applies immediately, and a forged or edited token
cannot claim a role. Logout, password change, reset and deactivation bump `tv`. The frontend role guard is only
navigation; the server decides.

**Why one pipeline.** Admin and employee chat call the same `rag_service`; only the scope differs. Two code paths would
drift, and a permissions bug would then hide in whichever copy nobody tests.

**Cache and history stay safe when access changes.** Cached answers are keyed by user and the fingerprint of the
documents that user may read, so revoking access is a different key. Saved conversations keep their sources, but a source
whose document is no longer readable is returned as `access_revoked` with the excerpt removed.

**Audit log, analytics.** Dashboard activity and analytics are computed from `audit_events` plus the document and chunk
tables. Question text is never stored in the log. The log is capped (20,000 events), so analytics windows older than the
cap are incomplete; the UI shows only what was recorded.

**Deliberately not built:** employee uploads, access levels beyond "read", a separate department table (a department is
a string on the user), per-employee search indexes, rendering PDF pages next to citations (the source panel shows the
excerpt and page number), and a self-service password reset. The employee chat UI streams through
`/api/conversations/{id}/messages/stream` (same pipeline) instead of `/api/employee/chat`, which exists and is tested
but is not used by the UI.

**Logs** carry counts, ids and timings, never questions, answers or document text (checked with caplog tests).

## 5. Streaming

Answers stream over **Server-Sent Events** (`meta`, `token`, `final`, `error`). The `final` event *replaces* the
streamed text, because only the complete answer can be citation-validated; showing unvalidated tokens live and then
correcting them is the honest trade-off. The browser uses `fetch` + a small SSE parser instead of `EventSource`
because `EventSource` cannot send an `Authorization` header or a POST body. A buffering proxy would hold tokens back
until the answer ends, so streaming is protected twice: the backend sends `X-Accel-Buffering: no` (nginx honours it
per response) and nginx also sets `proxy_buffering off` for `/api/`. Measured through the Compose stack: tokens arrive
about 30 ms apart. I tried switching the nginx directive to `on` and streaming still worked, which shows the header alone
is enough; the directive is defence in depth for a backend that forgets the header, not a proven necessity.

## 6. Evaluation

The point is to *measure* retrieval instead of trusting it.

- **Relevance is defined by evidence**: each question lists a phrase that must appear in a given document. A chunk is
  relevant if it contains that phrase. This is deterministic and needs no LLM.
- **Metrics are pure functions** over "which evidence items does each ranked chunk cover":
  Precision@K (divides by K, so it is structurally capped when only one chunk is relevant), Recall@K, MRR,
  context precision (average precision) and context recall.
- **Gate evaluation** treats "should refuse" as the positive class (precision/recall/false-refusal rate) and sweeps the
  threshold so the default can be checked against data: the lowest answerable score was -3.76 and the highest
  unanswerable score +1.64 (4 files). The -8.0 default is deliberately conservative (it never refused an answerable
  question here), at the cost of letting in-domain-but-absent questions through.
- **LLM-judged metrics** (faithfulness: extract claims then verify each; answer relevancy: generate questions from the
  answer then compare embeddings) are implemented but refuse to score with a stub model, and a judge failure yields
  "not computed", never a made-up number.

**Limits.** 20 questions over 2 sample documents, written by the project author (and an assistant), so it is a
regression check and a way to compare configurations, not a benchmark.

## 7. Caching and abuse protection

**Answer cache key** = user + normalised question + the user's ready documents as (id, version, content hash) + K +
model + sampling + retrieval settings + gate threshold + prompt hash. Anything that could change the answer changes
the key, so staleness is prevented by construction instead of by invalidation. Only successful LLM answers are cached.
Entries are deep-copied in and out so a caller cannot mutate the cache, and deleting a document purges that user.
A hit reports its own latency, not the original request's.

**Rate limits** (sliding window, blocked requests are not counted): login per client address *and* per e-mail,
registration per address, LLM endpoints per user. `X-Forwarded-For` is trusted only when `TRUST_PROXY_HEADERS=true`,
because otherwise any client could pick its own address and bypass the limit.

**Both are in-process.** With N workers the limits multiply by N and caches are not shared. The production answer is
Redis; for one container it is correct and dependency-free.

## 8. Frontend and deployment

- Answers are rendered as Markdown with **raw HTML disabled**; only `[n]` markers that exist become citation chips.
- The JWT lives in `sessionStorage`. That is readable by injected script, so the defences are no raw HTML plus a strict
  CSP from nginx (`script-src 'self'`, `connect-src 'self'`, `object-src 'none'`, `frame-ancestors 'none'`).
- One origin: nginx serves the SPA and proxies `/api`, so there is no CORS configuration to get wrong.
- nginx **overwrites** `X-Forwarded-For` with the real client address, which is what makes trusting that header safe.
- Containers: the backend and nginx run as non-root, the backend image uses CPU-only PyTorch (the default wheel pulls
  multi-GB of CUDA libraries), models are cached in a volume, and migrations run on start.
- CI runs backend tests (fake models, no downloads, no API key), frontend typecheck/tests/build and validates the
  compose file.

## 9. Likely interview questions

| Question | Short answer |
|---|---|
| Why RRF instead of a weighted sum? | Scores from different retrievers are not comparable; ranks are. No tuning of weights, robust. |
| Why not just stuff everything into a long-context model? | Cost and latency scale with corpus size, quality drops on needle-in-haystack, and you lose per-claim citations and per-user isolation. |
| How do you stop hallucinations? | Three layers: evidence gate before the model, a grounded prompt with a refusal rule, citation validation after. Only the first is fully deterministic. |
| How do you know retrieval is good? | The evaluation module: MRR, recall@K, context precision/recall on a labelled set, per mode. It showed the reranker gave no gain on this corpus. |
| What happens if embeddings change? | `embedding_model` is stored per chunk; re-index rebuilds Qdrant from Postgres. |
| How would you scale it? | Move ingestion to a queue/worker, shared Redis for cache and limits, Qdrant replicas, run API workers behind a load balancer, add chunk de-duplication across duplicate files. |
| What would you improve next? | Verify with a real model, de-duplicate identical chunks across PDF/DOCX/TXT copies, write-level document permissions, SSO, bigger labelled evaluation set. |

## 10. What is NOT verified (say this out loud)

- **No real LLM was called.** Provider code (Gemini/OpenAI), streaming from a real provider, the prompt's refusal
  behaviour on in-domain-but-absent questions, and the LLM-judged metrics were exercised only against a local stub that
  checks plumbing, not quality. Retrieval and the gate were measured with real models.
- The evaluation set is small and author-written; the numbers describe this corpus only.
- Cache and rate limiting are per process.
- No e-mail verification or self-service password reset (an admin resets it). Tokens are revocable only through the
  per-user version, not individually.
- `scripts.smoke_test`, `run_eval` and `calibrate_gate` were updated for the roles but **not re-run live** after
  Phase 11 (the smoke test needs an otherwise empty library). The automated suite and manual browser checks were.
- The browser checks used the dev stub model; the layout was checked on a wide desktop viewport, not on phones.
