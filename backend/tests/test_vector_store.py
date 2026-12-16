from __future__ import annotations

import uuid

import pytest
from qdrant_client import QdrantClient

from app.services.vector_store_service import VectorPoint, VectorStore, VectorStoreError, chunk_payload
from tests.fakes import FAKE_DIM, FakeEmbedder

EMB = FakeEmbedder()


def point(text: str, owner: uuid.UUID, document: uuid.UUID, index: int = 0) -> VectorPoint:
    chunk_id = uuid.uuid4()
    return VectorPoint(
        id=chunk_id,
        vector=EMB.embed_documents([text])[0],
        payload=chunk_payload(
            chunk_id=chunk_id,
            document_id=document,
            owner_id=owner,
            document_name="doc.txt",
            chunk_index=index,
            page_start=1,
            page_end=1,
            text=text,
            section=None,
            page_basis="native",
            embedding_model=EMB.model_name,
            document_version=1,
        ),
    )


@pytest.fixture
def alice():
    return uuid.uuid4()


@pytest.fixture
def bob():
    return uuid.uuid4()


def test_upsert_then_count_and_payload_round_trip(vector_store, alice):
    doc = uuid.uuid4()
    pts = [point(f"annual leave policy number {i}", alice, doc, i) for i in range(10)]  # batch size is 4
    vector_store.upsert(pts)

    assert vector_store.count(alice) == 10
    assert vector_store.count(alice, doc) == 10
    hit = vector_store.search(EMB.embed_query("annual leave policy number 3"), alice, limit=1)[0]
    assert hit.payload["document_id"] == str(doc)
    assert hit.payload["owner_id"] == str(alice)
    assert hit.payload["chunk_index"] == 3
    assert hit.payload["page_start"] == 1 and hit.payload["document_name"] == "doc.txt"
    assert hit.payload["text"] == "annual leave policy number 3"


def test_search_returns_nearest_first_with_cosine_scores(vector_store, alice):
    doc = uuid.uuid4()
    vector_store.upsert(
        [
            point("annual leave is twenty four days", alice, doc, 0),
            point("sick leave needs a medical certificate", alice, doc, 1),
            point("the cafeteria serves lunch daily", alice, doc, 2),
        ]
    )
    hits = vector_store.search(EMB.embed_query("how many days of annual leave"), alice, limit=3)
    assert hits[0].payload["chunk_index"] == 0
    assert [h.score for h in hits] == sorted((h.score for h in hits), reverse=True)
    assert 0.0 <= hits[0].score <= 1.0001


def test_search_never_returns_another_users_chunks(vector_store, alice, bob):
    text = "confidential salary band information for executives"
    vector_store.upsert([point(text, alice, uuid.uuid4()), point(text, bob, uuid.uuid4())])

    hits = vector_store.search(EMB.embed_query(text), alice, limit=10)
    assert len(hits) == 1
    assert hits[0].payload["owner_id"] == str(alice)

    assert all(h.payload["owner_id"] == str(bob) for h in vector_store.search(EMB.embed_query(text), bob, limit=10))


def test_search_can_be_restricted_to_selected_documents(vector_store, alice):
    doc_a, doc_b = uuid.uuid4(), uuid.uuid4()
    vector_store.upsert([point("leave policy text", alice, doc_a), point("leave policy text", alice, doc_b)])
    query = EMB.embed_query("leave policy")

    assert len(vector_store.search(query, alice, 10)) == 2  # None = all of the owner's documents
    only_a = vector_store.search(query, alice, 10, document_ids=[doc_a])
    assert [h.payload["document_id"] for h in only_a] == [str(doc_a)]
    assert vector_store.search(query, alice, 10, document_ids=[]) == []  # empty selection = nothing


def test_document_filter_cannot_widen_access_to_other_users(vector_store, alice, bob):
    bobs_doc = uuid.uuid4()
    vector_store.upsert([point("bob secret plan", bob, bobs_doc)])
    # Alice guesses Bob's document id: the mandatory owner filter still excludes it.
    assert vector_store.search(EMB.embed_query("bob secret plan"), alice, 10, document_ids=[bobs_doc]) == []


def test_delete_document_removes_only_that_document(vector_store, alice):
    keep, drop = uuid.uuid4(), uuid.uuid4()
    vector_store.upsert([point("keep me one", alice, keep), point("drop me one", alice, drop), point("drop me two", alice, drop)])
    vector_store.delete_document(alice, drop)
    assert vector_store.count(alice, drop) == 0
    assert vector_store.count(alice, keep) == 1


def test_delete_with_wrong_owner_deletes_nothing(vector_store, alice, bob):
    doc = uuid.uuid4()
    vector_store.upsert([point("alice private note", alice, doc)])
    vector_store.delete_document(bob, doc)  # right document id, wrong owner
    assert vector_store.count(alice, doc) == 1


def test_upsert_is_idempotent(vector_store, alice):
    doc = uuid.uuid4()
    pts = [point("same chunk", alice, doc)]
    vector_store.upsert(pts)
    vector_store.upsert(pts)
    assert vector_store.count(alice, doc) == 1


def test_operations_on_a_missing_collection_are_safe(alice):
    store = VectorStore(QdrantClient(":memory:"), "never_created", FAKE_DIM)
    assert store.count(alice) == 0
    assert store.search([0.0] * FAKE_DIM, alice, 5) == []
    store.delete_document(alice, uuid.uuid4())  # no error


def test_ensure_collection_is_idempotent(vector_store):
    vector_store.ensure_collection()
    vector_store.ensure_collection()


def test_existing_collection_with_other_dimension_is_rejected():
    client = QdrantClient(":memory:")
    VectorStore(client, "shared", 64).ensure_collection()
    with pytest.raises(VectorStoreError, match="64-dimensional"):
        VectorStore(client, "shared", 384).ensure_collection()


def test_backend_failures_become_safe_errors(alice):
    class BrokenClient:
        def collection_exists(self, *_a, **_k):
            raise ConnectionError("http://user:password@qdrant:6333 refused")

    store = VectorStore(BrokenClient(), "c", FAKE_DIM)  # type: ignore[arg-type]
    with pytest.raises(VectorStoreError) as info:
        store.count(alice)
    assert "password" not in str(info.value)  # connection details never leak


def test_a_known_collection_is_not_re_checked_on_every_search(alice):
    client = QdrantClient(":memory:")
    store = VectorStore(client, "spy_chunks", FAKE_DIM)
    store.upsert([point("alpha beta", alice, uuid.uuid4())])
    calls = []
    original = client.collection_exists
    client.collection_exists = lambda *a, **k: calls.append(1) or original(*a, **k)  # type: ignore[method-assign]
    vector = FakeEmbedder().embed_query("alpha")
    for _ in range(3):
        assert store.search(vector, alice, 5)
    assert calls == []  # latency matters: each avoided call is a network round trip


def test_store_recovers_after_the_collection_is_dropped(alice):
    client = QdrantClient(":memory:")
    store = VectorStore(client, "drop_chunks", FAKE_DIM)
    doc = uuid.uuid4()
    store.upsert([point("alpha beta", alice, doc)])
    vector = FakeEmbedder().embed_query("alpha")
    client.delete_collection("drop_chunks")

    with pytest.raises(VectorStoreError):
        store.search(vector, alice, 5)  # the failure is surfaced safely, and the cached belief is dropped
    assert store.search(vector, alice, 5) == []  # now it checks again and reports "nothing there"
    store.upsert([point("alpha beta", alice, doc)])  # a write re-creates the collection
    assert len(store.search(vector, alice, 5)) == 1
