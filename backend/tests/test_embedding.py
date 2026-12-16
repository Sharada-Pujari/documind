"""Tests of the REAL embedding model (downloaded on first run, ~130 MB, then cached)."""

from __future__ import annotations

import math

import pytest

from app.services.embedding_service import EmbeddingDimensionMismatch, SentenceTransformerEmbedder

pytestmark = pytest.mark.model

MODEL = "BAAI/bge-small-en-v1.5"
INSTRUCTION = "Represent this sentence for searching relevant passages: "


@pytest.fixture(scope="module")
def embedder() -> SentenceTransformerEmbedder:
    emb = SentenceTransformerEmbedder(MODEL, 384, batch_size=8, query_instruction=INSTRUCTION)
    try:
        emb.embed_documents(["warm-up"])  # loads (and, the first time, downloads) the model
    except OSError as exc:  # offline machine without a cached model
        pytest.skip(f"embedding model unavailable: {type(exc).__name__}")
    return emb


def dot(a, b) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def test_vectors_have_the_configured_dimension_and_unit_length(embedder):
    vectors = embedder.embed_documents(["Annual leave is 24 days.", "Sick leave needs a certificate."])
    assert len(vectors) == 2
    for v in vectors:
        assert len(v) == 384
        assert math.isclose(math.sqrt(dot(v, v)), 1.0, abs_tol=1e-4)  # L2-normalised


def test_embedding_is_deterministic(embedder):
    a = embedder.embed_documents(["Employees receive 24 days of leave."])[0]
    b = embedder.embed_documents(["Employees receive 24 days of leave."])[0]
    assert dot(a, b) == pytest.approx(1.0, abs=1e-4)


def test_batching_does_not_change_results(embedder):
    texts = [f"Sentence number {i} about leave policy." for i in range(20)]  # > batch_size of 8
    batched = embedder.embed_documents(texts)
    single = [embedder.embed_documents([t])[0] for t in texts[:3]]
    assert len(batched) == 20
    for b, s in zip(batched[:3], single, strict=True):
        assert dot(b, s) == pytest.approx(1.0, abs=1e-3)


def test_empty_input_returns_empty_list(embedder):
    assert embedder.embed_documents([]) == []


def test_semantically_related_text_scores_higher_than_unrelated_text(embedder):
    docs = embedder.embed_documents(
        [
            "Employees receive 24 days of paid annual leave per calendar year.",  # relevant
            "The cafeteria is open from 8am to 3pm on weekdays.",  # unrelated
        ]
    )
    # No shared keywords with the relevant passage: only meaning links them.
    query = embedder.embed_query("How many vacation days do staff get each year?")
    assert dot(query, docs[0]) > dot(query, docs[1]) + 0.1


def test_query_instruction_changes_query_vectors_but_not_documents(embedder):
    plain = SentenceTransformerEmbedder(MODEL, 384, query_instruction="")
    plain._model = embedder._model  # reuse the loaded weights
    text = "maternity leave duration"
    assert dot(embedder.embed_query(text), plain.embed_query(text)) < 0.9999
    assert dot(embedder.embed_documents([text])[0], plain.embed_documents([text])[0]) == pytest.approx(1.0, abs=1e-5)


@pytest.mark.parametrize(
    ("question", "expected_fact"),
    [
        # None of these questions share their key words with the matching passage.
        ("How many vacation days do employees get?", "24 days of paid annual leave"),
        ("What paperwork is needed if I am off ill for several days?", "medical certificate"),
        ("How long is time off for new mothers?", "26 weeks"),
    ],
)
def test_real_vectors_retrieve_the_right_chunk_end_to_end(embedder, tmp_path, question, expected_fact):
    """Whole Phase 3 path with the real model: file -> chunks -> real embeddings -> Qdrant -> search."""
    import uuid

    from qdrant_client import QdrantClient
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.core.config import Settings
    from app.database.postgres import Base
    from app.models.document import Document
    from app.models.user import User
    from app.services.ingestion_service import process_document
    from app.services.vector_store_service import VectorStore
    from tests.helpers import LEAVE_POLICY_TEXT

    settings = Settings(_env_file=None, app_env="test", upload_dir=tmp_path, chunk_size=300, chunk_overlap=40)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    store = VectorStore(QdrantClient(":memory:"), "real_model_test", 384)

    user_id, doc_id = uuid.uuid4(), uuid.uuid4()
    (tmp_path / f"{doc_id}.txt").write_text(LEAVE_POLICY_TEXT, encoding="utf-8")
    with factory() as db:
        db.add(User(id=user_id, email="u@example.com", password_hash="x"))
        db.add(
            Document(
                id=doc_id, owner_id=user_id, filename="policy.txt", file_type="txt", content_hash="h",
                size_bytes=1, storage_path=f"{doc_id}.txt",
            )
        )
        db.commit()

    process_document(doc_id, factory, settings, embedder, store)

    assert store.count(user_id, doc_id) >= 3
    top = store.search(embedder.embed_query(question), user_id, limit=1)[0]
    assert expected_fact in top.payload["text"]
    assert top.payload["embedding_model"] == MODEL


def test_wrong_configured_dimension_is_rejected_at_load_time():
    emb = SentenceTransformerEmbedder(MODEL, 100)  # model really produces 384
    with pytest.raises(EmbeddingDimensionMismatch, match="384"):
        emb.embed_documents(["anything"])
