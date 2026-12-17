"""Document-level permissions: grants by user and by department, company visibility, revocation, and that an
employee can never reach (or even detect) a document they may not read - on every endpoint."""

from __future__ import annotations

import pytest

from app.models.user import Role
from tests.helpers import EXPENSE_POLICY_TEXT, LEAVE_POLICY_TEXT, grant, upload_text, user_id

QUESTION = "How many days of paid annual leave do employees receive?"


@pytest.fixture
def leave_doc(client, alice) -> str:
    return upload_text(client, alice, "leave.txt", LEAVE_POLICY_TEXT)


def ask(client, headers, question=QUESTION, **extra):
    return client.post("/api/chat", headers=headers, json={"question": question, **extra})


def employee_docs(client, headers) -> list[str]:
    return [d["filename"] for d in client.get("/api/employee/documents", headers=headers).json()["items"]]


class TestWhoCanRead:
    def test_new_documents_are_private_to_admins_by_default(self, client, alice, bob, leave_doc):
        assert employee_docs(client, bob) == []
        assert client.get(f"/api/employee/documents/{leave_doc}", headers=bob).status_code == 404

    def test_company_visibility_shows_it_to_everyone(self, client, alice, bob):
        upload_text(client, alice, "leave.txt", LEAVE_POLICY_TEXT, visibility="company")
        assert employee_docs(client, bob) == ["leave.txt"]

    def test_user_grant(self, client, alice, bob, make_user, leave_doc):
        carol = make_user("carol@example.com")
        grant(client, alice, leave_doc, users=[user_id(client, bob)])
        assert employee_docs(client, bob) == ["leave.txt"]
        assert employee_docs(client, carol) == []

    def test_department_grant_is_case_insensitive_and_follows_the_employee(self, client, alice, make_user, leave_doc):
        hr = make_user("hr@example.com", department="HR")
        finance = make_user("fin@example.com", department="Finance")
        grant(client, alice, leave_doc, departments=["hr"])
        assert employee_docs(client, hr) == ["leave.txt"]
        assert employee_docs(client, finance) == []

        # moving the employee to another department changes what they can read immediately
        hr_id = user_id(client, hr)
        client.patch(f"/api/admin/employees/{hr_id}", headers=alice, json={"department": "Finance"})
        assert employee_docs(client, hr) == []

    def test_setting_company_visibility_discards_the_old_access_list(self, client, alice, bob, leave_doc):
        grant(client, alice, leave_doc, users=[user_id(client, bob)])
        out = grant(client, alice, leave_doc, visibility="company")
        assert out["users"] == [] and out["departments"] == []

    def test_permissions_replace_rather_than_accumulate(self, client, alice, bob, make_user, leave_doc):
        carol = make_user("carol@example.com")
        grant(client, alice, leave_doc, users=[user_id(client, bob)])
        grant(client, alice, leave_doc, users=[user_id(client, carol)])
        assert employee_docs(client, bob) == [] and employee_docs(client, carol) == ["leave.txt"]

    def test_unknown_or_admin_user_ids_are_rejected(self, client, alice, leave_doc):
        res = client.post(
            f"/api/admin/documents/{leave_doc}/permissions",
            headers=alice,
            json={"visibility": "restricted", "user_ids": [user_id(client, alice)]},
        )
        assert res.status_code in (404, 422), res.text

    def test_documents_still_processing_are_not_readable(self, client, alice, bob, session_factory, leave_doc):
        from app.models.document import Document, DocumentStatus

        grant(client, alice, leave_doc, users=[user_id(client, bob)])
        with session_factory() as db:
            doc = db.get(Document, __import__("uuid").UUID(leave_doc))
            doc.status = DocumentStatus.PROCESSING.value
            db.commit()
        assert employee_docs(client, bob) == []


class TestRetrievalIsScopedBeforeSearching:
    @pytest.fixture
    def two_docs(self, client, alice, bob):
        leave = upload_text(client, alice, "leave.txt", LEAVE_POLICY_TEXT)
        expense = upload_text(client, alice, "expenses.txt", EXPENSE_POLICY_TEXT)
        grant(client, alice, leave, users=[user_id(client, bob)])
        return leave, expense

    def test_chat_only_sees_granted_documents(self, client, bob, llm, two_docs, reranker):
        llm.reply = "Fact [1]."
        res = ask(client, bob, "What is the hotel limit and the laptop replacement rule for purchases?")
        assert res.status_code == 200
        seen = {s["document_name"] for s in res.json()["sources"]}
        assert seen <= {"leave.txt"}
        # nothing from the restricted document was ever shown to the reranker or the model
        assert all("EXP-4417" not in p for _, passages in reranker.calls for p in passages)
        assert all("EXP-4417" not in user for _, user in llm.calls)

    def test_naming_an_unreadable_document_is_indistinguishable_from_an_unknown_one(self, client, bob, two_docs):
        import uuid

        _, expense = two_docs
        real = ask(client, bob, document_ids=[expense])
        fake = ask(client, bob, document_ids=[str(uuid.uuid4())])
        assert real.status_code == fake.status_code == 404
        assert real.json() == fake.json()

    def test_employee_chat_endpoint_is_scoped_too(self, client, bob, llm, two_docs, reranker):
        _, expense = two_docs
        assert client.post("/api/employee/chat", headers=bob, json={"question": "q", "document_ids": [expense]}).status_code == 404
        llm.reply = "Fact [1]."
        ok = client.post("/api/employee/chat", headers=bob, json={"question": "hotel EXP-4417 reimbursement"})
        assert ok.status_code == 200
        assert all("EXP-4417" not in p for _, passages in reranker.calls for p in passages)

    def test_search_compare_and_chunks_cannot_reach_it(self, client, bob, two_docs):
        leave, expense = two_docs
        found = client.post("/api/search", headers=bob, json={"query": "hotel EXP-4417 reimbursement"})
        assert found.status_code == 200
        assert all(r["document_id"] != expense for r in found.json()["results"])
        assert client.post("/api/search", headers=bob, json={"query": "x", "document_ids": [expense]}).status_code == 404
        compare = client.post("/api/compare", headers=bob, json={"document_ids": [leave, expense], "topic": "leave"})
        assert compare.status_code == 404
        assert client.get(f"/api/admin/documents/{expense}/chunks", headers=bob).status_code == 403

    def test_an_employee_with_nothing_shared_gets_a_refusal_not_an_error(self, client, alice, bob, leave_doc, llm):
        llm.reply = "Fact [1]."
        res = ask(client, bob)
        assert res.status_code == 200 and res.json()["sufficient_evidence"] is False and res.json()["sources"] == []
        assert llm.calls == []  # the model was never called


class TestRevocationAndHistory:
    def test_revoking_access_stops_answers_immediately_even_for_a_cached_question(self, client, alice, bob, leave_doc, llm):
        llm.reply = "24 days [1]."
        grant(client, alice, leave_doc, users=[user_id(client, bob)])
        assert ask(client, bob).json()["sufficient_evidence"] is True
        assert ask(client, bob).json()["sufficient_evidence"] is True  # now served from the cache
        grant(client, alice, leave_doc, users=[])
        after = ask(client, bob).json()
        assert after["sufficient_evidence"] is False and after["sources"] == []

    def test_saved_conversation_hides_excerpts_of_documents_no_longer_readable(self, client, alice, bob, leave_doc, llm):
        llm.reply = "24 days [1]."
        grant(client, alice, leave_doc, users=[user_id(client, bob)])
        reply = client.post("/api/employee/chat", headers=bob, json={"question": QUESTION}).json()
        cid = reply["conversation_id"]
        before = client.get(f"/api/employee/conversations/{cid}", headers=bob).json()
        assert before["messages"][-1]["sources"][0]["excerpt"]

        grant(client, alice, leave_doc, users=[])
        after = client.get(f"/api/employee/conversations/{cid}", headers=bob).json()
        source = after["messages"][-1]["sources"][0]
        assert source["excerpt"] == "" and source["access_revoked"] is True
        assert "24 days" not in str(after["messages"][-1]["sources"])

    def test_deleting_a_document_scrubs_every_users_history(self, client, alice, bob, leave_doc, llm):
        llm.reply = "24 days [1]."
        grant(client, alice, leave_doc, users=[user_id(client, bob)])
        cid = client.post("/api/employee/chat", headers=bob, json={"question": QUESTION}).json()["conversation_id"]
        assert client.delete(f"/api/admin/documents/{leave_doc}", headers=alice).status_code == 204
        after = client.get(f"/api/employee/conversations/{cid}", headers=bob).json()
        assert all(s["excerpt"] == "" for m in after["messages"] for s in m["sources"])
        assert employee_docs(client, bob) == []

    def test_permission_changes_are_audited(self, client, alice, bob, leave_doc):
        grant(client, alice, leave_doc, users=[user_id(client, bob)])
        feed = client.get("/api/admin/dashboard", headers=alice).json()["recent_activity"]
        assert any(a["action"] == "document.permissions_changed" for a in feed)


class TestConversationsBelongToTheirOwner:
    def test_other_employees_and_admins_get_404_not_the_content(self, client, alice, bob, make_user, leave_doc, llm):
        llm.reply = "24 days [1]."
        grant(client, alice, leave_doc, users=[user_id(client, bob)])
        cid = client.post("/api/employee/chat", headers=bob, json={"question": QUESTION}).json()["conversation_id"]
        carol = make_user("carol@example.com")
        assert client.get(f"/api/employee/conversations/{cid}", headers=carol).status_code == 404
        assert client.delete(f"/api/employee/conversations/{cid}", headers=carol).status_code == 404
        assert client.get(f"/api/conversations/{cid}", headers=alice).status_code == 404
        assert client.get("/api/employee/conversations", headers=carol).json()["total"] == 0

    def test_follow_up_continues_the_same_conversation(self, client, alice, bob, leave_doc, llm):
        llm.reply = "24 days [1]."
        grant(client, alice, leave_doc, users=[user_id(client, bob)])
        first = client.post("/api/employee/chat", headers=bob, json={"question": QUESTION}).json()
        again = client.post(
            "/api/employee/chat", headers=bob, json={"question": "And sick leave?", "conversation_id": first["conversation_id"]}
        ).json()
        assert again["conversation_id"] == first["conversation_id"]
        detail = client.get(f"/api/employee/conversations/{first['conversation_id']}", headers=bob).json()
        assert len(detail["messages"]) == 4


class TestAdminDocumentManagement:
    def test_upload_list_detail_reprocess_delete(self, client, alice, bob, leave_doc):
        listed = client.get("/api/admin/documents", headers=alice).json()
        assert listed["total"] == 1 and listed["items"][0]["visibility"] == "restricted"
        detail = client.get(f"/api/admin/documents/{leave_doc}", headers=alice).json()
        assert detail["chunk_count"] > 0 and detail["status"] == "ready" and detail["uploaded_by_name"]

        again = client.post(f"/api/admin/documents/{leave_doc}/reprocess", headers=alice)
        assert again.status_code == 202, again.text
        after = client.get(f"/api/admin/documents/{leave_doc}", headers=alice).json()
        assert after["status"] == "ready" and after["version"] == detail["version"] + 1

        assert client.delete(f"/api/admin/documents/{leave_doc}", headers=alice).status_code == 204
        assert client.get(f"/api/admin/documents/{leave_doc}", headers=alice).status_code == 404

    def test_employees_cannot_upload(self, client, bob):
        import io

        res = client.post(
            "/api/admin/documents/upload", headers=bob, files=[("files", ("a.txt", io.BytesIO(b"hello world"), "text/plain"))]
        )
        assert res.status_code == 403

    def test_unsupported_files_are_reported_per_file_with_the_reason(self, client, alice):
        import io

        res = client.post(
            "/api/admin/documents/upload",
            headers=alice,
            files=[
                ("files", ("bad.exe", io.BytesIO(b"MZ"), "application/octet-stream")),
                ("files", ("ok.txt", io.BytesIO(LEAVE_POLICY_TEXT.encode()), "text/plain")),
            ],
        )
        outcomes = {r["filename"]: r["outcome"] for r in res.json()["results"]}
        assert outcomes == {"bad.exe": "rejected", "ok.txt": "accepted"}

    def test_a_second_admin_manages_the_same_documents(self, client, alice, make_user, leave_doc):
        other = make_user("root@example.com", Role.ADMIN)
        assert client.get("/api/admin/documents", headers=other).json()["total"] == 1
