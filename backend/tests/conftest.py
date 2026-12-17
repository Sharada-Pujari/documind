from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401  (register models on Base.metadata)
from app.api.deps import get_settings, provide_embedder, provide_keyword_searcher, provide_llm_factory, provide_reranker, provide_vector_store
from app.core.config import Settings
from app.database.postgres import Base, get_db, get_session_factory
from app.main import create_app
from app.services.bm25_service import KeywordSearcher
from app.services.vector_store_service import VectorStore
from tests.fakes import FAKE_DIM, FakeEmbedder, FakeLLM, FakeReranker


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
def client(settings, session_factory, embedder, vector_store, keyword_searcher, reranker, llm) -> TestClient:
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
    return TestClient(app)


def register_and_login(client: TestClient, email: str, password: str = "correct horse battery") -> dict[str, str]:
    """Create a user and return ready-to-use Authorization headers."""
    res = client.post("/api/auth/register", json={"email": email, "password": password})
    assert res.status_code == 201, res.text
    res = client.post("/api/auth/login", data={"username": email, "password": password})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


@pytest.fixture
def alice(client) -> dict[str, str]:
    return register_and_login(client, "alice@example.com")


@pytest.fixture
def bob(client) -> dict[str, str]:
    return register_and_login(client, "bob@example.com")
