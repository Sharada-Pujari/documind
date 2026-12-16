"""PostgreSQL access via SQLAlchemy 2.0.

The engine is created lazily so importing the app (and running unit tests) does
not require a running database.
"""

from __future__ import annotations

from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import get_settings


class Base(DeclarativeBase):
    """Declarative base for all ORM models (added from Phase 2 onwards)."""


@lru_cache
def get_engine() -> Engine:
    settings = get_settings()
    return create_engine(settings.database_url, pool_pre_ping=True, future=True)


@lru_cache
def _session_factory() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), autoflush=False, expire_on_commit=False)


def get_session_factory() -> sessionmaker[Session]:
    """Dependency for background jobs: they outlive the request, so they must open their
    own session rather than reuse the request-scoped one."""
    return _session_factory()


def get_db() -> Iterator[Session]:
    """FastAPI dependency yielding a session that is always closed."""
    session = _session_factory()()
    try:
        yield session
    finally:
        session.close()


def check_postgres() -> tuple[bool, str | None]:
    """Return ``(ok, error_type)``. Only the exception *type* is returned so that
    connection strings and credentials never leak into API responses."""
    try:
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
        return True, None
    except Exception as exc:  # noqa: BLE001 - health check must never raise
        return False, type(exc).__name__
