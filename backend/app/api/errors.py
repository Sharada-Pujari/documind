"""One place that maps pipeline failures to HTTP errors, so every endpoint answers them identically."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import HTTPException, status

from app.services.llm_service import LLMError, LLMNotConfigured
from app.services.rag_service import RagRequestError
from app.services.vector_store_service import VectorStoreError

logger = logging.getLogger(__name__)


def http_error(exc: Exception) -> HTTPException | None:
    """The HTTP form of a pipeline exception, or ``None`` if it is not one of ours."""
    if isinstance(exc, RagRequestError):
        return HTTPException(exc.status_code, exc.detail)
    if isinstance(exc, VectorStoreError):
        return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The vector store is unavailable.")
    if isinstance(exc, LLMNotConfigured):
        return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc))
    if isinstance(exc, LLMError):
        logger.warning("LLM call failed: %s", exc)  # the message is already safe: no provider text
        return HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc))
    return None


@contextmanager
def translate_errors() -> Iterator[None]:
    try:
        yield
    except Exception as exc:
        translated = http_error(exc)
        if translated is None:
            raise
        raise translated from None
