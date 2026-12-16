"""Qdrant client access (collection management is added in Phase 3)."""

from __future__ import annotations

from functools import lru_cache

from qdrant_client import QdrantClient

from app.core.config import get_settings


@lru_cache
def get_qdrant_client() -> QdrantClient:
    settings = get_settings()
    api_key = settings.qdrant_api_key.get_secret_value() if settings.qdrant_api_key else None
    return QdrantClient(url=settings.qdrant_url, api_key=api_key, timeout=10)


def check_qdrant() -> tuple[bool, str | None]:
    """Return ``(ok, error_type)`` without ever raising or leaking the URL/key."""
    try:
        get_qdrant_client().get_collections()
        return True, None
    except Exception as exc:  # noqa: BLE001 - health check must never raise
        return False, type(exc).__name__
