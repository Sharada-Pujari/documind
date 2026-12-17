from __future__ import annotations

import io
from pathlib import Path

from sqlalchemy import select

from app.models.document import Chunk, Document
from app.models.user import Role
from tests.conftest import register_and_login
from tests.helpers import LEAVE_POLICY_TEXT, make_docx, make_pdf


def upload(client, headers, *files):
    """files: (filename, bytes) tuples."""
    payload = [("files", (name, io.BytesIO(data), "application/octet-stream")) for name, data in files]
    return client.post("/api/admin/documents/upload", headers=headers, files=payload)


def upload_one(client, headers, name, data):
    res = upload(client, headers, (name, data))
    assert res.status_code == 202, res.text
    return res.json()["results"][0]


# ------------------------------------------------------------------ happy paths
def test_txt_upload_is_processed_in_the_background(client, alice):
    result = upload_one(client, alice, "policy.txt", LEAVE_POLICY_TEXT.encode())
    assert result["outcome"] == "accepted"
    doc_id = result["document"]["id"]
    assert result["document"]["status"] == "pending"  # response is returned before processing

    status = client.get(f"/api/admin/documents/{doc_id}/status", headers=alice).json()
    assert status["status"] == "ready"
    assert status["chunk_count"] >= 2
    assert status["error_message"] is None


def test_pdf_upload_keeps_real_page_numbers(client, alice):
    filler = " ".join(f"Additional supporting sentence number {i} for this page." for i in range(6))
    pdf = make_pdf(
        [
            f"Annual leave is 24 days per year. {filler}",
            f"Sick leave is 12 days per year. {filler}",
            f"Maternity leave is 26 weeks. {filler}",
        ],
        header="Acme Corp HR Policy",
        footer=True,
    )
    doc_id = upload_one(client, alice, "leave.pdf", pdf)["document"]["id"]

    doc = client.get(f"/api/admin/documents/{doc_id}", headers=alice).json()
    assert doc["status"] == "ready"
    assert doc["page_count"] == 3
    assert doc["page_basis"] == "native"

    chunks = client.get(f"/api/admin/documents/{doc_id}/chunks", headers=alice).json()["items"]
    all_text = " ".join(c["text"] for c in chunks)
    assert "24 days" in all_text and "26 weeks" in all_text
    assert "Acme Corp HR Policy" not in all_text  # running header stripped
    assert "Page 1 of 3" not in all_text  # footer stripped
    assert len(chunks) >= 3
    # A chunk's range covers all text it contains, including overlap carried over from the
    # previous page, so the page holding the sentence must always be inside the range.
    sick = next(c for c in chunks if "Sick leave" in c["text"])
    assert sick["page_start"] <= 2 <= sick["page_end"]
    maternity = next(c for c in chunks if "Maternity leave" in c["text"])
    assert maternity["page_start"] <= 3 <= maternity["page_end"]
    assert chunks[0]["page_start"] == 1 and chunks[-1]["page_end"] == 3


def test_chunks_carry_required_metadata(client, alice, session_factory):
    doc_id = upload_one(client, alice, "policy.txt", LEAVE_POLICY_TEXT.encode())["document"]["id"]
    with session_factory() as db:
        document = db.get(Document, __import__("uuid").UUID(doc_id))
        chunks = db.scalars(select(Chunk).where(Chunk.document_id == document.id)).all()
    assert chunks
    for chunk in chunks:
        assert chunk.owner_id == document.owner_id  # needed for permission filtering
        assert chunk.document_name == "policy.txt"
        assert chunk.page_start <= chunk.page_end
        assert chunk.extra["page_basis"] == "estimated"
        assert chunk.extra["char_count"] == len(chunk.text)
    assert sorted(c.chunk_index for c in chunks) == list(range(len(chunks)))


def test_docx_upload(client, alice):
    data = make_docx(["1. Annual Leave", "Employees receive 24 days of leave per year."])
    doc_id = upload_one(client, alice, "policy.docx", data)["document"]["id"]
    doc = client.get(f"/api/admin/documents/{doc_id}", headers=alice).json()
    assert doc["status"] == "ready"
    assert doc["file_type"] == "docx"


def test_multiple_files_in_one_request(client, alice):
    res = upload(client, alice, ("a.txt", b"Alpha document text."), ("b.txt", b"Bravo document text."))
    results = res.json()["results"]
    assert [r["outcome"] for r in results] == ["accepted", "accepted"]
    assert client.get("/api/admin/documents", headers=alice).json()["total"] == 2


# ----------------------------------------------------------------- duplicates
def test_duplicate_upload_is_detected_by_content_hash(client, alice):
    first = upload_one(client, alice, "policy.txt", LEAVE_POLICY_TEXT.encode())
    second = upload_one(client, alice, "renamed-copy.txt", LEAVE_POLICY_TEXT.encode())  # same bytes, new name
    assert second["outcome"] == "duplicate"
    assert second["document"]["id"] == first["document"]["id"]
    assert client.get("/api/admin/documents", headers=alice).json()["total"] == 1


def test_the_same_file_uploaded_by_two_admins_is_one_document(client, alice, make_user):
    other_admin = make_user("second-admin@example.com", Role.ADMIN)
    a = upload_one(client, alice, "shared.txt", b"Identical content for both admins.")
    b = upload_one(client, other_admin, "shared.txt", b"Identical content for both admins.")
    assert a["outcome"] == "accepted" and b["outcome"] == "duplicate"
    assert a["document"]["id"] == b["document"]["id"]  # one copy per file in the company library


def test_the_uploader_is_recorded(client, alice):
    doc = upload_one(client, alice, "a.txt", b"Who uploaded me?")["document"]
    assert doc["uploaded_by_name"] == "alice"


# ----------------------------------------------------------------- validation
def test_disallowed_extension_is_rejected(client, alice):
    result = upload_one(client, alice, "malware.exe", b"MZ\x90\x00")
    assert result["outcome"] == "rejected"
    assert "not supported" in result["error"]


def test_extension_must_match_content(client, alice):
    # A text file renamed to .pdf, and a PDF renamed to .docx: both must be refused.
    fake_pdf = upload_one(client, alice, "fake.pdf", b"just some plain text, not a pdf")
    fake_docx = upload_one(client, alice, "fake.docx", make_pdf(["real pdf"]))
    assert fake_pdf["outcome"] == "rejected" and "valid PDF" in fake_pdf["error"]
    assert fake_docx["outcome"] == "rejected" and "valid DOCX" in fake_docx["error"]


def test_empty_and_binary_files_are_rejected(client, alice):
    assert upload_one(client, alice, "empty.txt", b"")["outcome"] == "rejected"
    binary = upload_one(client, alice, "blob.txt", b"abc\x00\x01\x02binary")
    assert binary["outcome"] == "rejected"


def test_oversized_file_is_rejected(client, alice, settings):
    too_big = b"a" * (settings.max_upload_bytes + 1)
    result = upload_one(client, alice, "huge.txt", too_big)
    assert result["outcome"] == "rejected"
    assert "limit" in result["error"]
    # nothing was left behind in the temp folder
    leftovers = list((settings.upload_dir / "_tmp").glob("*")) if (settings.upload_dir / "_tmp").exists() else []
    assert leftovers == []


def test_one_bad_file_does_not_fail_the_batch(client, alice):
    res = upload(client, alice, ("good.txt", b"This one is fine."), ("bad.exe", b"MZ"))
    outcomes = {r["filename"]: r["outcome"] for r in res.json()["results"]}
    assert outcomes == {"good.txt": "accepted", "bad.exe": "rejected"}


def test_too_many_files_in_one_request(client, alice, settings):
    files = [(f"f{i}.txt", f"document number {i}".encode()) for i in range(settings.max_files_per_upload + 1)]
    assert upload(client, alice, *files).status_code == 413


def test_path_traversal_filename_cannot_escape_the_upload_dir(client, alice, settings, tmp_path):
    result = upload_one(client, alice, "../../evil.txt", b"harmless text")
    assert result["outcome"] == "accepted"
    assert result["document"]["filename"] == "evil.txt"
    stored = [p for p in settings.upload_dir.rglob("*.txt")]
    assert len(stored) == 1
    assert settings.upload_dir.resolve() in stored[0].resolve().parents
    assert not (tmp_path / "evil.txt").exists()


# ------------------------------------------------------------ processing errors
def test_scanned_pdf_ends_in_failed_status_with_a_helpful_message(client, alice):
    blank_pdf = make_pdf(["", ""])  # pages with no text layer, like a scan
    doc_id = upload_one(client, alice, "scan.pdf", blank_pdf)["document"]["id"]
    status = client.get(f"/api/admin/documents/{doc_id}/status", headers=alice).json()
    assert status["status"] == "failed"
    assert "No extractable text" in status["error_message"]
    assert status["chunk_count"] == 0


def test_password_protected_pdf_fails_cleanly(client, alice):
    doc_id = upload_one(client, alice, "locked.pdf", make_pdf(["secret"], password="pw12345"))["document"]["id"]
    status = client.get(f"/api/admin/documents/{doc_id}/status", headers=alice).json()
    assert status["status"] == "failed"
    assert "password" in status["error_message"]


# --------------------------------------------------------- authorisation
def test_unauthenticated_requests_are_refused(client):
    assert client.get("/api/admin/documents").status_code == 401
    assert client.post("/api/admin/documents/upload", files=[("files", ("a.txt", b"x", "text/plain"))]).status_code == 401


def test_every_admin_document_endpoint_refuses_employees(client, alice, bob):
    doc_id = upload_one(client, alice, "alice.txt", b"Company-confidential notes.")["document"]["id"]
    files = [("files", ("b.txt", b"employees cannot upload", "text/plain"))]
    calls = [
        client.get("/api/admin/documents", headers=bob),
        client.post("/api/admin/documents/upload", headers=bob, files=files),
        client.get(f"/api/admin/documents/{doc_id}", headers=bob),
        client.get(f"/api/admin/documents/{doc_id}/status", headers=bob),
        client.get(f"/api/admin/documents/{doc_id}/chunks", headers=bob),
        client.post(f"/api/admin/documents/{doc_id}/reprocess", headers=bob),
        client.delete(f"/api/admin/documents/{doc_id}", headers=bob),
        client.get(f"/api/admin/documents/{doc_id}/permissions", headers=bob),
        client.post(f"/api/admin/documents/{doc_id}/permissions", headers=bob, json={"visibility": "company"}),
    ]
    assert [c.status_code for c in calls] == [403] * len(calls)
    assert [d["filename"] for d in client.get("/api/admin/documents", headers=alice).json()["items"]] == ["alice.txt"]


def test_a_document_an_employee_cannot_read_is_indistinguishable_from_a_missing_one(client, alice, bob):
    doc_id = upload_one(client, alice, "alice.txt", b"Restricted notes.")["document"]["id"]
    missing = "00000000-0000-0000-0000-000000000000"
    forbidden = client.get(f"/api/employee/documents/{doc_id}", headers=bob)
    absent = client.get(f"/api/employee/documents/{missing}", headers=bob)
    assert forbidden.status_code == absent.status_code == 404
    assert forbidden.json() == absent.json()  # same body: existence is not leaked
    assert client.get("/api/employee/documents", headers=bob).json() == {"items": [], "total": 0}


# --------------------------------------------------------------- deletion
def test_delete_removes_document_chunks_and_file(client, alice, session_factory, settings):
    doc_id = upload_one(client, alice, "policy.txt", LEAVE_POLICY_TEXT.encode())["document"]["id"]
    with session_factory() as db:
        stored_path = settings.upload_dir.resolve() / db.scalar(select(Document.storage_path))
        assert db.scalars(select(Chunk)).first() is not None
    assert stored_path.exists()

    assert client.delete(f"/api/admin/documents/{doc_id}", headers=alice).status_code == 204

    assert client.get(f"/api/admin/documents/{doc_id}", headers=alice).status_code == 404
    assert not Path(stored_path).exists()
    with session_factory() as db:
        assert db.scalars(select(Chunk)).first() is None
        assert db.scalars(select(Document)).first() is None


def test_deleting_one_document_leaves_others_intact(client, alice, session_factory):
    keep = upload_one(client, alice, "keep.txt", b"Keep this document around.")["document"]["id"]
    drop = upload_one(client, alice, "drop.txt", b"Remove this document please.")["document"]["id"]
    client.delete(f"/api/admin/documents/{drop}", headers=alice)
    assert client.get(f"/api/admin/documents/{keep}/status", headers=alice).json()["chunk_count"] >= 1
    with session_factory() as db:
        assert {c.document_name for c in db.scalars(select(Chunk))} == {"keep.txt"}


def test_a_deleted_file_can_be_uploaded_again(client, alice):
    first = upload_one(client, alice, "a.txt", b"Re-uploadable content.")["document"]["id"]
    client.delete(f"/api/admin/documents/{first}", headers=alice)
    again = upload_one(client, alice, "a.txt", b"Re-uploadable content.")
    assert again["outcome"] == "accepted"


# ------------------------------------------------------------- misc
def test_listing_supports_pagination_and_newest_first(client, alice):
    for i in range(3):
        upload_one(client, alice, f"doc{i}.txt", f"Distinct content {i}".encode())
    page = client.get("/api/admin/documents?limit=2&offset=0", headers=alice).json()
    assert page["total"] == 3
    assert len(page["items"]) == 2
    assert page["items"][0]["filename"] == "doc2.txt"


def test_invalid_document_id_is_a_validation_error(client, alice):
    assert client.get("/api/admin/documents/not-a-uuid", headers=alice).status_code == 422


def test_a_self_registered_account_cannot_manage_documents(client):
    carol = register_and_login(client, "carol@example.com")
    res = client.post("/api/admin/documents/upload", headers=carol, files=[("files", ("c.txt", b"x", "text/plain"))])
    assert res.status_code == 403
    assert client.get("/api/admin/documents", headers=carol).status_code == 403
