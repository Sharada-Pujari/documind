# DocuMind AI

An intelligent, RAG-based document research assistant. Upload PDF, DOCX and TXT files, ask questions in natural language, and get answers grounded in your documents, with source names, page numbers and excerpts. If the documents don't contain the answer, the system says so instead of guessing.

> **Status:** under active development, built phase by phase. See [docs/PLAN.md](docs/PLAN.md) for the architecture and roadmap. This README is expanded as each phase lands.

## Current state (Phase 1: foundation)

Implemented: project structure, typed configuration, FastAPI app with liveness/readiness endpoints, PostgreSQL and Qdrant client helpers, a React + Vite + TypeScript + Tailwind scaffold with a live system-status screen, and a Docker Compose stack.

Not implemented yet: upload, ingestion, retrieval, chat, evaluation (see the roadmap).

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
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload

# 4. Frontend (http://localhost:5173) - in a second terminal
cd frontend
npm install
npm run dev
```

On macOS/Linux use `python3.12 -m venv .venv` and `source .venv/bin/activate`.

Run the backend tests: `cd backend && .\.venv\Scripts\python.exe -m pytest`.

## Verify Phase 1

| Check | Expected |
|---|---|
| `GET http://localhost:8000/api/health` | `200` `{"status":"ok", ...}` |
| `GET http://localhost:8000/api/health/ready` | `200 ready` with Docker services up; `503 degraded` naming the unavailable one otherwise |
| Open `http://localhost:5173` | "System status" card with PostgreSQL / Qdrant indicators |
| `pytest` | all tests pass |
