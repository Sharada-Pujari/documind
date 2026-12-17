"""Shared FastAPI dependencies."""

from __future__ import annotations

import uuid
from collections.abc import Callable

from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.ratelimit import RateLimits
from app.core.security import decode_claims
from app.database.postgres import get_db
from app.models.user import Role, User
from app.services.answer_cache import AnswerCache
from app.services.bm25_service import KeywordSearcher, get_keyword_searcher
from app.services.embedding_service import Embedder, get_embedder
from app.services.llm_service import LLMClient, get_llm_client
from app.services.reranker_service import Reranker, get_reranker
from app.services.user_service import get_user
from app.services.vector_store_service import VectorStore, get_vector_store

def provide_embedder(settings: Settings = Depends(get_settings)) -> Embedder:
    """Overridable in tests with a fast fake embedder."""
    return get_embedder(settings)


def provide_vector_store(settings: Settings = Depends(get_settings)) -> VectorStore:
    """Overridable in tests with an in-memory Qdrant."""
    return get_vector_store(settings)


def provide_llm_factory(settings: Settings = Depends(get_settings)) -> Callable[[], LLMClient]:
    """A callable rather than a client: the model is only needed if the evidence gate passes, so a
    missing API key must not break requests that never reach it. Overridable in tests."""
    return lambda: get_llm_client(settings)


def provide_reranker(settings: Settings = Depends(get_settings)) -> Reranker:
    """Overridable in tests with a deterministic fake reranker."""
    return get_reranker(settings)


def provide_keyword_searcher(settings: Settings = Depends(get_settings)) -> KeywordSearcher:
    """Overridable in tests with a fresh searcher (so no BM25 cache leaks between tests)."""
    return get_keyword_searcher(settings)


_answer_cache: AnswerCache | None = None
_rate_limits = RateLimits()


def provide_answer_cache(settings: Settings = Depends(get_settings)) -> AnswerCache:
    """One cache per process. Overridable in tests with a fresh instance."""
    global _answer_cache
    wanted = (settings.answer_cache_size, settings.answer_cache_ttl_seconds)
    if _answer_cache is None or (_answer_cache.max_entries, _answer_cache.ttl) != wanted:
        _answer_cache = AnswerCache(*wanted)
    return _answer_cache


def provide_rate_limits() -> RateLimits:
    """One set of counters per process. Overridable in tests with a fresh instance."""
    return _rate_limits


# `tokenUrl` makes Swagger UI's "Authorize" button work: log in once, every call is authenticated.
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login")

_CREDENTIALS_ERROR = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Invalid or expired credentials.",
    headers={"WWW-Authenticate": "Bearer"},
)


def get_current_user(
    token: str = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> User:
    claims = decode_claims(token, settings)
    if claims is None:
        raise _CREDENTIALS_ERROR
    subject, token_version = claims
    try:
        user_id = uuid.UUID(subject)
    except ValueError:
        raise _CREDENTIALS_ERROR from None
    # The user, their role and their active flag come from the DATABASE on every request. The token only proves
    # who the caller is; it never says what they are allowed to do.
    user = get_user(db, user_id)
    if user is None or not user.is_active or token_version != (user.token_version or 0):
        raise _CREDENTIALS_ERROR
    return user


def require_admin(user: User = Depends(get_current_user)) -> User:
    """Gate for every ``/api/admin`` endpoint."""
    if user.role != Role.ADMIN.value:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Administrator access is required.")
    return user


def require_employee(user: User = Depends(get_current_user)) -> User:
    """Gate for the ``/api/employee`` endpoints (personal dashboard, library and chat)."""
    if user.role != Role.EMPLOYEE.value:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This area is for employee accounts.")
    return user
