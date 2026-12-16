FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt .
# CPU-only PyTorch first: the default wheel drags in multi-GB CUDA libraries we do not need.
# sentence-transformers then sees torch as already satisfied.
RUN pip install torch --index-url https://download.pytorch.org/whl/cpu \
    && pip install -r requirements.txt

COPY app ./app
COPY alembic.ini ./
COPY alembic ./alembic

# Run as an unprivileged user; uploads live on a mounted volume.
# Downloaded Hugging Face models are cached in /models (a volume) so they survive rebuilds.
ENV HF_HOME=/models
RUN useradd --create-home --uid 1000 appuser \
    && mkdir -p /app/uploads /models \
    && chown -R appuser:appuser /app /models
USER appuser

EXPOSE 8000
# Apply pending database migrations, then start the API.
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000"]
