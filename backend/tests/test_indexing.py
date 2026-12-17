"""Ingestion -> embedding -> Qdrant, and the consistency guarantees between the two stores."""

from __future__ import annotations

import io
import uuid

from sqlalchemy import select

from app.models.document import Chunk, Document
from app.services.ingestion_service import process_document
from app.services.vector_store_service import VectorStoreError
from tests.fakes import ExplodingEmbedder
from app.core.workspace import WORKSPACE_ID
from tests.helpers import LEAVE_POLICY_TEXT


def upload_one(client, headers, name, data):
    res = client.post(
        "/api/admin/documents/upload", headers=headers, files=[("files", (name, io.BytesIO(data), "application/octet-stream"))]
    )
    assert res.status_code == 202, res.text
    return res.json()["results"][0]["document"]["id"]


def owner_of(session_factory, doc_id) -> uuid.UUID:
    with session_factory() as db:
        return db.get(Document, uuid.UUID(doc_id)).owner_id


def test_every_chunk_gets_exactly_one_vector_with_the_same_id(client, alice, session_factory, vector_store):
    doc_id = upload_one(client, alice, "policy.txt", LEAVE_POLICY_TEXT.encode())
    owner = owner_of(session_factory, doc_id)

    with session_factory() as db:
        chunk_ids = {str(c.id) for c in db.scalars(select(Chunk))}
    assert chunk_ids
    assert vector_store.count(owner, uuid.UUID(doc_id)) == len(chunk_ids)

    hits = vector_store.search([1.0] + [0.0] * 127, owner, limit=100)
    assert {h.chunk_id for h in hits} == chunk_ids  # Postgres chunk id == Qdrant point id


def test_vector_payload_carries_citation_and_permission_metadata(client, alice, session_factory, vector_store):
    doc_id = upload_one(client, alice, "policy.txt", LEAVE_POLICY_TEXT.encode())
    owner = owner_of(session_factory, doc_id)
    hit = vector_store.search([1.0] + [0.0] * 127, owner, limit=1)[0]
    payload = hit.payload
    for key in (
        "chunk_id", "document_id", "owner_id", "document_name", "chunk_index", "page_start", "page_end",
        "text", "embedding_model", "document_version", "section", "page_basis",
    ):
        assert key in payload, key
    assert payload["document_id"] == doc_id
    assert payload["owner_id"] == str(owner)
    assert payload["document_name"] == "policy.txt"
    assert payload["embedding_model"] == "fake-hash-embedder"


def test_chunk_rows_record_the_embedding_model(client, alice, session_factory):
    upload_one(client, alice, "policy.txt", LEAVE_POLICY_TEXT.encode())
    with session_factory() as db:
        assert {c.embedding_model for c in db.scalars(select(Chunk))} == {"fake-hash-embedder"}


def test_exactly_the_chunk_texts_are_embedded_in_one_batch(client, alice, session_factory, embedder):
    upload_one(client, alice, "policy.txt", LEAVE_POLICY_TEXT.encode())
    with session_factory() as db:
        stored = [c.text for c in db.scalars(select(Chunk).order_by(Chunk.chunk_index))]
    assert embedder.document_calls == [stored]  # one batched call; no filename or metadata mixed in


def test_vectors_share_the_workspace_key_and_are_separated_by_document_id(client, alice, session_factory, vector_store):
    a_doc = upload_one(client, alice, "a.txt", b"Finance text about leave.")
    b_doc = upload_one(client, alice, "b.txt", b"Technical text about leave.")
    owner = owner_of(session_factory, a_doc)
    assert owner == owner_of(session_factory, b_doc) == WORKSPACE_ID

    query = [1.0] + [0.0] * 127
    assert {h.payload["document_id"] for h in vector_store.search(query, owner, 50)} == {a_doc, b_doc}
    # the per-document filter that permissions are turned into:
    assert {h.payload["document_id"] for h in vector_store.search(query, owner, 50, [uuid.UUID(a_doc)])} == {a_doc}
    assert vector_store.search(query, owner, 50, []) == []  # "may read nothing" returns nothing
    assert vector_store.search(query, uuid.uuid4(), 50) == []  # a different workspace key matches nothing


def test_delete_removes_vectors_but_leaves_other_documents(client, alice, session_factory, vector_store):
    keep = upload_one(client, alice, "keep.txt", b"Keep this document about holidays.")
    drop = upload_one(client, alice, "drop.txt", b"Drop this document about expenses.")
    owner = owner_of(session_factory, keep)

    assert client.delete(f"/api/admin/documents/{drop}", headers=alice).status_code == 204

    assert vector_store.count(owner, uuid.UUID(drop)) == 0
    assert vector_store.count(owner, uuid.UUID(keep)) >= 1


def test_an_employee_cannot_delete_documents_or_their_vectors(client, alice, bob, session_factory, vector_store):
    doc = upload_one(client, alice, "a.txt", b"Alice's text about leave policy.")
    owner = owner_of(session_factory, doc)
    before = vector_store.count(owner, uuid.UUID(doc))
    assert client.delete(f"/api/admin/documents/{doc}", headers=bob).status_code == 403
    assert vector_store.count(owner, uuid.UUID(doc)) == before > 0


def test_delete_is_refused_and_nothing_changes_when_the_vector_store_is_down(
    client, alice, session_factory, vector_store, monkeypatch
):
    doc = upload_one(client, alice, "a.txt", b"Text that must survive a failed delete.")

    def boom(*_a, **_k):
        raise VectorStoreError("down")

    monkeypatch.setattr(vector_store, "delete_document", boom)
    res = client.delete(f"/api/admin/documents/{doc}", headers=alice)

    assert res.status_code == 503
    assert client.get(f"/api/admin/documents/{doc}", headers=alice).status_code == 200  # still there: retry is possible
    with session_factory() as db:
        assert db.scalars(select(Chunk)).first() is not None


# ------------------------------------------------------------ failure handling
def test_vector_store_failure_marks_failed_and_leaves_no_rows_or_vectors(
    client, alice, session_factory, vector_store, monkeypatch
):
    def boom(_points):
        raise VectorStoreError("Could not write vectors to the vector store.")

    monkeypatch.setattr(vector_store, "upsert", boom)
    doc = upload_one(client, alice, "policy.txt", LEAVE_POLICY_TEXT.encode())

    status = client.get(f"/api/admin/documents/{doc}/status", headers=alice).json()
    assert status["status"] == "failed"
    assert "vector store" in status["error_message"]
    assert status["chunk_count"] == 0
    with session_factory() as db:
        assert db.scalars(select(Chunk)).first() is None  # transaction rolled back
    assert vector_store.count(owner_of(session_factory, doc), uuid.UUID(doc)) == 0


def test_partial_vectors_are_cleaned_up_when_the_final_commit_fails(
    client, alice, session_factory, vector_store, embedder, settings
):
    """Vectors written, then something fails: the vectors must not stay searchable."""
    original_upsert = vector_store.upsert

    def upsert_then_fail(points):
        original_upsert(points)
        raise VectorStoreError("write acknowledged late")

    vector_store.upsert = upsert_then_fail  # type: ignore[method-assign]
    doc = upload_one(client, alice, "policy.txt", LEAVE_POLICY_TEXT.encode())
    assert client.get(f"/api/admin/documents/{doc}/status", headers=alice).json()["status"] == "failed"
    assert vector_store.count(owner_of(session_factory, doc), uuid.UUID(doc)) == 0


def test_embedding_failure_marks_document_failed(settings, session_factory, vector_store, client, alice):
    doc = upload_one(client, alice, "policy.txt", LEAVE_POLICY_TEXT.encode())
    owner = owner_of(session_factory, doc)
    # Re-process the same document with an embedder that crashes.
    process_document(uuid.UUID(doc), session_factory, settings, ExplodingEmbedder(), vector_store)

    status = client.get(f"/api/admin/documents/{doc}/status", headers=alice).json()
    assert status["status"] == "failed"
    assert status["error_message"] == "The embedding model could not be run."
    assert "secret detail" not in str(status)  # raw exception text never reaches the user
    assert vector_store.count(owner, uuid.UUID(doc)) == 0
    with session_factory() as db:
        assert db.scalars(select(Chunk)).first() is None


# ----------------------------------------------------------------- re-indexing
def test_reprocessing_replaces_vectors_and_bumps_the_version(
    client, alice, settings, session_factory, vector_store, embedder
):
    doc = upload_one(client, alice, "policy.txt", LEAVE_POLICY_TEXT.encode())
    owner = owner_of(session_factory, doc)
    before = vector_store.count(owner, uuid.UUID(doc))
    with session_factory() as db:
        old_chunk_ids = {c.id for c in db.scalars(select(Chunk))}

    process_document(uuid.UUID(doc), session_factory, settings, embedder, vector_store, bump_version=True)

    assert vector_store.count(owner, uuid.UUID(doc)) == before  # replaced, not duplicated
    with session_factory() as db:
        new_chunk_ids = {c.id for c in db.scalars(select(Chunk))}
        assert db.get(Document, uuid.UUID(doc)).version == 2
    assert new_chunk_ids.isdisjoint(old_chunk_ids)
    assert vector_store.count(owner) == len(new_chunk_ids)
    hit = vector_store.search(embedder.embed_query("annual leave"), owner, 1)[0]
    assert hit.payload["document_version"] == 2


def test_processing_a_deleted_document_is_a_noop(settings, session_factory, vector_store, embedder):
    process_document(uuid.uuid4(), session_factory, settings, embedder, vector_store)  # must not raise
