from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401  (register models on Base.metadata)
from app.api.deps import (
    get_settings,
    provide_answer_cache,
    provide_embedder,
    provide_keyword_searcher,
    provide_llm_factory,
    provide_rate_limits,
    provide_reranker,
    provide_vector_store,
)
from app.core.config import Settings
from app.core.ratelimit import RateLimits
from app.models.user import Role
from app.services import user_service
from app.services.answer_cache import AnswerCache
from app.database.postgres import Base, get_db, get_session_factory
from app.main import create_app
from app.services.bm25_service import KeywordSearcher
from app.services.vector_store_service import VectorStore
from tests.fakes import FAKE_DIM, FakeEmbedder, FakeLLM, FakeReranker


@pytest.fixture(autouse=True)
def _isolate_from_the_developers_environment(monkeypatch):
    """``Settings`` reads real environment variables, so a developer who has exported ``LLM_API_KEY`` (or run
    the app with a stub model in the same shell) would silently change what the tests exercise."""
    for name in (
        "LLM_PROVIDER", "LLM_MODEL", "LLM_API_KEY", "LLM_BASE_URL", "LLM_TEMPERATURE", "LLM_TIMEOUT_SECONDS",
        "LLM_MAX_OUTPUT_TOKENS", "MIN_RERANK_SCORE", "MAX_CONTEXT_CHARS", "APP_ENV", "APP_SECRET_KEY",
        "TRUST_PROXY_HEADERS", "ANSWER_CACHE_SIZE",
    ):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        _env_file=None,
        app_env="test",
        app_secret_key="test-secret-key-for-unit-tests-0123456789",
        upload_dir=tmp_path / "uploads",
        max_upload_mb=1,
        chunk_size=400,
        chunk_overlap=60,
        # Off by default so unrelated tests are not affected; the hardening tests switch them on explicitly.
        answer_cache_size=0,
        rate_limit_login_per_minute=0,
        rate_limit_register_per_minute=0,
        rate_limit_llm_per_minute=0,
    )


@pytest.fixture
def session_factory():
    """Fresh in-memory SQLite per test. The models use portable column types, so the same
    schema code runs here and on PostgreSQL (migrations are verified against PostgreSQL)."""
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    engine.dispose()


@pytest.fixture
def embedder() -> FakeEmbedder:
    return FakeEmbedder()


@pytest.fixture
def vector_store() -> VectorStore:
    # Qdrant's in-process mode: same client API and filter semantics, no server needed.
    # A tiny upsert batch makes every test exercise the batching code path.
    return VectorStore(QdrantClient(":memory:"), "test_chunks", FAKE_DIM, upsert_batch=4)


@pytest.fixture
def llm() -> FakeLLM:
    return FakeLLM()


@pytest.fixture
def reranker() -> FakeReranker:
    return FakeReranker()


@pytest.fixture
def keyword_searcher() -> KeywordSearcher:
    return KeywordSearcher(k1=1.5, b=0.75, max_owners=4)


@pytest.fixture
def answer_cache() -> AnswerCache:
    """Disabled (size 0) so unrelated tests are unaffected. A test that wants caching sets ``max_entries``."""
    return AnswerCache(max_entries=0, ttl_seconds=3600)


@pytest.fixture
def rate_limits() -> RateLimits:
    return RateLimits()


@pytest.fixture
def client(settings, session_factory, embedder, vector_store, keyword_searcher, reranker, llm, answer_cache, rate_limits) -> TestClient:
    app = create_app()

    def override_db():
        with session_factory() as session:
            yield session

    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_session_factory] = lambda: session_factory
    app.dependency_overrides[provide_embedder] = lambda: embedder
    app.dependency_overrides[provide_vector_store] = lambda: vector_store
    app.dependency_overrides[provide_keyword_searcher] = lambda: keyword_searcher
    app.dependency_overrides[provide_reranker] = lambda: reranker
    app.dependency_overrides[provide_llm_factory] = lambda: (lambda: llm)
    app.dependency_overrides[provide_answer_cache] = lambda: answer_cache
    app.dependency_overrides[provide_rate_limits] = lambda: rate_limits
    return TestClient(app)


PASSWORD = "correct horse battery"


def create_account(
    session_factory,
    email: str,
    role: Role = Role.EMPLOYEE,
    password: str = PASSWORD,
    name: str | None = None,
    department: str | None = None,
) -> None:
    """Create an account directly in the database (the way the ``create_admin`` command does): there is
    deliberately no public API for making administrators."""
    with session_factory() as db:
        user_service.create_user(db, email, password, name=name or email.split("@")[0], role=role, department=department)


def login(client: TestClient, email: str, password: str = PASSWORD) -> dict[str, str]:
    res = client.post("/api/auth/login", data={"username": email, "password": password})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def register_and_login(client: TestClient, email: str, password: str = PASSWORD) -> dict[str, str]:
    """Public self-registration (always an employee) followed by a login."""
    res = client.post("/api/auth/register", json={"name": email.split("@")[0], "email": email, "password": password})
    assert res.status_code == 201, res.text
    return login(client, email, password)


@pytest.fixture
def make_user(client, session_factory):
    """``make_user("x@example.com", Role.ADMIN, department="HR")`` -> Authorization headers."""

    def make(email: str, role: Role = Role.EMPLOYEE, department: str | None = None, name: str | None = None):
        create_account(session_factory, email, role, department=department, name=name)
        return login(client, email)

    return make


@pytest.fixture
def alice(make_user) -> dict[str, str]:
    """An ADMINISTRATOR: the person who uploads documents in most tests."""
    return make_user("alice@example.com", Role.ADMIN)


@pytest.fixture
def bob(make_user) -> dict[str, str]:
    """An ordinary EMPLOYEE with no department and no special grants (sees company-wide documents only)."""
    return make_user("bob@example.com", Role.EMPLOYEE)