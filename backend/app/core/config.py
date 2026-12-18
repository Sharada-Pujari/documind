"""Central, typed application configuration.

All tunables come from environment variables (or a local ``.env`` file) so that
nothing sensitive or deployment-specific is hard-coded. Secrets use ``SecretStr``
so they are masked in ``repr()``/logs.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

PLACEHOLDER_SECRET = "change-me-in-development-only"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        # Looked up relative to the working directory: `backend/.env` or the repo-root `.env`.
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- Application -------------------------------------------------------
    app_name: str = "DocuMind AI"
    app_version: str = "0.1.0"
    app_env: Literal["development", "production", "test"] = "development"
    app_secret_key: SecretStr = SecretStr(PLACEHOLDER_SECRET)
    access_token_expire_minutes: int = Field(60, gt=0)
    jwt_algorithm: str = "HS256"
    allow_registration: bool = True
    cors_origins: Annotated[list[str], NoDecode] = ["http://localhost:5173"]
    # Single-container deployments: a directory holding the built frontend (`npm run build` output). When set, the
    # API also serves the UI from the same origin. Leave empty when nginx or a CDN serves the frontend.
    static_dir: Path | None = None

    # --- Database ----------------------------------------------------------
    database_url: str = "postgresql+psycopg://documind:change-me-local-only@127.0.0.1:5442/documind"

    # --- Qdrant ------------------------------------------------------------
    # 127.0.0.1, not "localhost": on Windows "localhost" tries IPv6 (::1) first and every request
    # then stalls ~2 s before falling back to IPv4.
    qdrant_url: str = "http://127.0.0.1:6333"
    qdrant_api_key: SecretStr | None = None
    qdrant_collection: str = "documind_chunks"

    # --- Uploads -----------------------------------------------------------
    upload_dir: Path = Path("./uploads")
    max_upload_mb: int = Field(25, gt=0)
    allowed_extensions: Annotated[list[str], NoDecode] = ["pdf", "docx", "txt"]
    max_files_per_upload: int = Field(20, gt=0)
    # DOCX/TXT have no reliable page concept, so text is grouped into "estimated pages".
    pseudo_page_chars: int = Field(3000, gt=0)

    # --- Chunking ----------------------------------------------------------
    chunk_size: int = Field(800, gt=0)
    chunk_overlap: int = Field(120, ge=0)

    # --- Models ------------------------------------------------------------
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dimension: int = Field(384, gt=0)
    embedding_batch_size: int = Field(32, gt=0)
    # BGE models are trained to see this prefix on *queries* (never on documents). For
    # bge-*-v1.5 it is optional and has a small effect; set empty for models that need none.
    embedding_query_instruction: str = "Represent this sentence for searching relevant passages: "
    qdrant_upsert_batch: int = Field(128, gt=0)
    reranker_model: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"
    warmup_models: bool = True  # load the models in the background at server start (see core/warmup.py)
    rerank_batch_size: int = Field(16, gt=0)
    rerank_max_length: int = Field(512, gt=0)  # tokens of (query + chunk) the cross-encoder reads

    # --- Retrieval ---------------------------------------------------------
    retrieval_top_k: int = Field(5, gt=0)
    dense_candidates: int = Field(20, gt=0)
    bm25_candidates: int = Field(20, gt=0)
    rerank_candidates: int = Field(20, gt=0)
    rrf_k: int = Field(60, gt=0)
    # BM25 (keyword) scoring. k1 controls term-frequency saturation, b the length normalisation.
    bm25_k1: float = Field(1.5, gt=0)
    bm25_b: float = Field(0.75, ge=0.0, le=1.0)
    bm25_cache_owners: int = Field(32, gt=0)  # per-user BM25 indexes kept in memory (LRU)
    max_search_top_k: int = Field(50, gt=0)  # hard cap on `top_k` a client may request
    max_query_chars: int = Field(1000, gt=0)

    # --- LLM ---------------------------------------------------------------
    llm_provider: Literal["gemini", "openai"] = "gemini"
    llm_model: str = "gemini-2.0-flash"
    llm_api_key: SecretStr | None = None
    llm_temperature: float = Field(0.1, ge=0.0, le=2.0)
    llm_timeout_seconds: float = Field(30.0, gt=0)
    llm_max_output_tokens: int = Field(700, gt=0)
    # Override only for an OpenAI-compatible gateway or a test server. Defaults are the public APIs.
    llm_base_url: str | None = None

    # --- Answer generation -------------------------------------------------
    # Characters of retrieved text placed in the prompt (a budget, not a target: fewer chunks may be used).
    max_context_chars: int = Field(12000, gt=0)
    # Evidence gate: if the best cross-encoder score is below this, no LLM call is made and the system
    # reports "insufficient evidence". PROVISIONAL: calibrated on a small sample (see README), to be
    # tuned on a labelled set in Phase 9. Set very low (e.g. -100) to disable the gate.
    min_rerank_score: float = -8.0

    # --- Conversations -----------------------------------------------------
    # A follow-up ("and for 2023?") is rewritten into a standalone question before retrieval. Only the
    # last few messages are shown to the rewriting model, each cut to a few hundred characters.
    history_messages: int = Field(6, ge=0)
    history_message_chars: int = Field(400, gt=0)
    max_conversation_title_chars: int = Field(120, gt=0)

    # --- Document comparison -----------------------------------------------
    compare_max_documents: int = Field(5, ge=2)
    compare_chunks_per_document: int = Field(3, ge=1)

    # --- Answer cache --------------------------------------------------------
    # In-memory, per process. 0 disables. See app/services/answer_cache.py for what makes a key.
    answer_cache_size: int = Field(256, ge=0)
    answer_cache_ttl_seconds: int = Field(3600, gt=0)

    # --- Abuse protection ----------------------------------------------------
    # Requests allowed per minute; 0 disables. Login and register are limited per client address (and login also
    # per e-mail), model-calling endpoints per user. In-memory, per process (see app/core/ratelimit.py).
    rate_limit_login_per_minute: int = Field(10, ge=0)
    rate_limit_register_per_minute: int = Field(5, ge=0)
    rate_limit_llm_per_minute: int = Field(30, ge=0)
    # Only enable behind a proxy that overwrites X-Forwarded-For / X-Forwarded-Proto. If clients can reach the
    # app directly with this on, they can forge their address and dodge the login limit.
    trust_proxy_headers: bool = False

    # --- Validators --------------------------------------------------------
    @field_validator("cors_origins", "allowed_extensions", mode="before")
    @classmethod
    def _split_csv(cls, value: object) -> object:
        """Accept ``a,b,c`` or a JSON list (``["a","b"]``) from the environment."""
        if isinstance(value, str):
            text = value.strip()
            if text.startswith("["):
                return json.loads(text)
            return [item.strip() for item in text.split(",") if item.strip()]
        return value

    @field_validator("static_dir", mode="before")
    @classmethod
    def _empty_path_is_none(cls, value: object) -> object:
        """`STATIC_DIR=` must mean "not set", not the current directory."""
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("qdrant_api_key", "llm_api_key", mode="before")
    @classmethod
    def _empty_secret_is_none(cls, value: object) -> object:
        """`KEY=` in an env file means "not set", not an empty secret."""
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("allowed_extensions")
    @classmethod
    def _normalise_extensions(cls, value: list[str]) -> list[str]:
        return [ext.lower().lstrip(".") for ext in value]

    @model_validator(mode="after")
    def _check_consistency(self) -> "Settings":
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError("CHUNK_OVERLAP must be smaller than CHUNK_SIZE")
        if self.app_env == "production":
            secret = self.app_secret_key.get_secret_value()
            if secret == PLACEHOLDER_SECRET or len(secret) < 32:
                raise ValueError(
                    "APP_SECRET_KEY must be set to a random value of at least 32 characters in production"
                )
        return self

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024


@lru_cache
def get_settings() -> Settings:
    """Cached settings accessor, usable as a FastAPI dependency."""
    return Settings()
