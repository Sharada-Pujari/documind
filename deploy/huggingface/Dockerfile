# Single-container image: the API plus the built React app (served by the API itself, same origin).
# Used for free hosting on a Hugging Face Docker Space, but it runs anywhere that runs one container.
# Build from the repository root:   docker build -f deploy/huggingface/Dockerfile -t documind .
#
# PostgreSQL and Qdrant are NOT inside this image: give it a hosted Postgres (DATABASE_URL) and Qdrant (QDRANT_URL).

# ---- Stage 1: build the frontend (type errors fail the build) -----------------------------------
FROM node:22-alpine AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/index.html frontend/tsconfig.json frontend/vite.config.ts ./
COPY frontend/src ./src
RUN npm run build

# ---- Stage 2: the API with the UI baked in --------------------------------------------------------
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HOME=/models \
    STATIC_DIR=/app/static \
    UPLOAD_DIR=/app/uploads \
    APP_ENV=production

WORKDIR /app

COPY backend/requirements.txt .
# CPU-only PyTorch first (the default wheel pulls multi-GB CUDA libraries).
RUN pip install torch --index-url https://download.pytorch.org/whl/cpu \
    && pip install -r requirements.txt

# Download the two small models at BUILD time so the first request after a (re)start does not wait for them.
# (Loading through the same libraries the app uses fetches only the files it needs. snapshot_download would also
# pull every ONNX/OpenVINO variant in those repositories and add gigabytes.)
RUN python -c "from sentence_transformers import SentenceTransformer, CrossEncoder; SentenceTransformer('BAAI/bge-small-en-v1.5'); CrossEncoder('cross-encoder/ms-marco-MiniLM-L-6-v2')"

COPY backend/app ./app
COPY backend/alembic.ini ./
COPY backend/alembic ./alembic
# Operator commands (`python -m scripts.create_admin`) for anyone who can run a command inside the container.
COPY backend/scripts ./scripts
COPY --from=web /web/dist ./static

# Unprivileged user (uid 1000 is what Hugging Face Spaces runs containers as).
RUN useradd --create-home --uid 1000 appuser \
    && mkdir -p /app/uploads /models \
    && chown -R appuser:appuser /app /models
USER appuser

# Hugging Face Spaces route to 7860 (app_port in SPACE_README). Other hosts (e.g. Render) set $PORT.
EXPOSE 7860
# Apply database migrations, then start the API (which also serves the UI).
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-7860}"]
