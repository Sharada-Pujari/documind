# DocuMind AI

An intelligent, RAG-based document research assistant. Upload PDF, DOCX and TXT files, ask questions in natural language, and get answers grounded in your documents, with source names, page numbers and excerpts. If the documents don't contain the answer, the system says so instead of guessing.

> **Status:** under active development, built phase by phase. See [docs/PLAN.md](docs/PLAN.md) for the architecture and roadmap. This README is expanded as each phase lands.

## Current state

| Phase | Status |
|---|---|
| 1. Foundation: config, FastAPI skeleton, Postgres/Qdrant clients, health checks, frontend scaffold, Docker | done |
| 2. Auth, upload, validation, extraction, cleaning, chunking, background ingestion | **done** |
| 3. Embeddings + Qdrant storage and deletion | next |
| 4-10. Retrieval, reranking, LLM answers, citations, UI, evaluation, hardening | planned |

What works today: register/log in (JWT), upload PDF/DOCX/TXT (several at once), duplicate detection, background processing with live status, inspect the resulting chunks (text, page range, section), list/delete documents, strict per-user isolation. Nothing is searchable yet: that starts in Phase 3.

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
6. **Persistence**: chunks are saved to PostgreSQL with `owner_id`, `document_id`, document name, page range, chunk index and metadata. Phase 3 adds embedding and the Qdrant upsert before the status becomes `ready`.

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
| DELETE | `/api/documents/{id}` | Delete the document, its chunks and its file |

Another user's document returns `404`, never `403`, so IDs cannot be probed.

## Tests

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest
```

Unit tests run on in-memory SQLite and generate real PDF and DOCX files with PyMuPDF/python-docx. The migration and the live flow are verified against PostgreSQL by `scripts.smoke_test`.

Sample documents in `sample_docs/` are generated by `python -m scripts.make_sample_docs` (two versions of a leave policy with deliberately different numbers, reused later for comparison and evaluation).

## Troubleshooting

**`ports are not available ... bind: An attempt was made to access a socket in a way forbidden by its access permissions`**
Something else already owns that host port (typically a PostgreSQL installed natively on Windows, on 5432/5433), or Windows has reserved it. Check with `Get-NetTCPConnection -State Listen | Where LocalPort -eq 5432` and `netsh interface ipv4 show excludedportrange protocol=tcp`. DocuMind publishes Postgres on host port **5442** by default to avoid this. To change it, set `POSTGRES_PORT` and the port inside `DATABASE_URL` in `.env` to the same value.

**New routes return 404 / code changes do not appear (Windows)**
A previous `uvicorn --reload` can leave an orphaned worker that keeps serving port 8000 after you close its window. Look for it with `netstat -ano | findstr :8000` and stop leftover `python.exe` processes before restarting.

**Frontend shows "Cannot reach the backend API" / `ECONNREFUSED` in the Vite log**
The backend is not running on port 8000. Start it (step 3 above).
