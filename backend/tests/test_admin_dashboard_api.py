"""Admin dashboard, analytics and the administrator CLI: every number is computed from real rows."""

from __future__ import annotations

import io

import pytest

from app.models.user import Role
from tests.conftest import PASSWORD
from tests.helpers import EXPENSE_POLICY_TEXT, LEAVE_POLICY_TEXT, grant, upload_text, user_id

QUESTION = "How many days of paid annual leave do employees receive?"


def dashboard(client, admin):
    return client.get("/api/admin/dashboard", headers=admin).json()


class TestDashboard:
    def test_an_empty_system_reports_zeros_not_placeholders(self, client, alice):
        d = dashboard(client, alice)
        assert (d["documents_total"], d["documents_ready"], d["documents_failed"], d["chunks_total"]) == (0, 0, 0, 0)
        assert (d["employees_total"], d["questions_total"], d["questions_last_7_days"]) == (0, 0, 0)

    def test_counts_follow_the_data(self, client, alice, bob, llm):
        leave = upload_text(client, alice, "leave.txt", LEAVE_POLICY_TEXT)
        upload_text(client, alice, "expenses.txt", EXPENSE_POLICY_TEXT)
        client.post(  # a failed ingestion
            "/api/admin/documents/upload", headers=alice, files=[("files", ("empty.txt", io.BytesIO(b"   "), "text/plain"))]
        )
        grant(client, alice, leave, users=[user_id(client, bob)])
        llm.reply = "24 days [1]."
        client.post("/api/employee/chat", headers=bob, json={"question": QUESTION})
        client.post("/api/chat", headers=alice, json={"question": QUESTION})  # admin questions are not "employee questions"

        d = dashboard(client, alice)
        listed = client.get("/api/admin/documents", headers=alice).json()
        assert d["documents_total"] == listed["total"]
        assert d["documents_ready"] == 2
        assert d["chunks_total"] == sum(i["chunk_count"] for i in listed["items"])
        assert (d["employees_total"], d["employees_active"]) == (1, 1)
        assert (d["questions_total"], d["questions_last_7_days"]) == (1, 1)
        assert d["recent_activity"][0]["actor_name"]

    def test_deactivated_employees_are_not_active(self, client, alice, bob):
        client.patch(f"/api/admin/employees/{user_id(client, bob)}", headers=alice, json={"is_active": False})
        d = dashboard(client, alice)
        assert (d["employees_total"], d["employees_active"]) == (1, 0)

    def test_activity_never_contains_question_text(self, client, alice, bob, llm):
        leave = upload_text(client, alice, "leave.txt", LEAVE_POLICY_TEXT)
        grant(client, alice, leave, users=[user_id(client, bob)])
        llm.reply = "24 days [1]."
        client.post("/api/employee/chat", headers=bob, json={"question": QUESTION})
        feed = dashboard(client, alice)["recent_activity"]
        assert any(a["action"] == "question.asked" for a in feed)
        assert "annual leave" not in str(feed)


class TestAnalytics:
    def test_usage_comes_from_citations_that_really_happened(self, client, alice, bob, llm):
        leave = upload_text(client, alice, "leave.txt", LEAVE_POLICY_TEXT)
        upload_text(client, alice, "expenses.txt", EXPENSE_POLICY_TEXT)
        grant(client, alice, leave, users=[user_id(client, bob)])
        llm.reply = "24 days [1]."
        client.post("/api/employee/chat", headers=bob, json={"question": QUESTION})
        client.post("/api/employee/chat", headers=bob, json={"question": "How many sick leave days per year?"})
        llm.reply = "no citations here"  # refused: counts as unanswered
        client.post("/api/employee/chat", headers=bob, json={"question": "What is the leave notice period?"})

        a = client.get("/api/admin/analytics?days=7", headers=alice).json()
        assert a["questions_total"] == 3 and a["answered"] == 2 and a["unanswered"] == 1
        assert sum(p["questions"] for p in a["questions_per_day"]) == 3 and len(a["questions_per_day"]) == 7
        assert a["most_used_documents"][0]["filename"] == "leave.txt" and a["most_used_documents"][0]["citations"] == 2
        assert [u["filename"] for u in a["least_used_documents"]][0] == "expenses.txt"
        assert a["most_active_employees"][0]["email"] == "bob@example.com" and a["most_active_employees"][0]["questions"] == 3
        assert a["processing"]["ready"] == 2 and a["truncated"] is False

    def test_validation_of_the_window(self, client, alice):
        assert client.get("/api/admin/analytics?days=0", headers=alice).status_code == 422
        assert client.get("/api/admin/analytics?days=100000", headers=alice).status_code == 422


class TestCreateAdminCommand:
    @pytest.fixture
    def run(self, monkeypatch, session_factory):
        from scripts import create_admin

        monkeypatch.setattr(create_admin, "get_session_factory", lambda: session_factory)
        monkeypatch.setattr(create_admin, "get_settings", lambda: None)

        def go(*argv, password="a-long-admin-password"):
            monkeypatch.setenv("ADMIN_PASSWORD", password)
            return create_admin.main(list(argv))

        return go

    def test_creates_an_admin_who_can_use_the_admin_api(self, client, run):
        assert run("--email", "boss@example.com", "--name", "Boss") == 0
        res = client.post("/api/auth/login", data={"username": "boss@example.com", "password": "a-long-admin-password"})
        assert res.json()["role"] == "admin"
        token = {"Authorization": f"Bearer {res.json()['access_token']}"}
        assert client.get("/api/admin/dashboard", headers=token).status_code == 200

    def test_refuses_short_passwords_and_duplicates(self, run):
        assert run("--email", "boss@example.com", "--name", "Boss", password="short") == 1
        assert run("--email", "boss@example.com", "--name", "Boss") == 0
        assert run("--email", "boss@example.com", "--name", "Boss") == 1

    def test_promote_turns_an_employee_into_an_admin_and_ends_their_old_session(self, client, run, bob):
        assert run("--email", "bob@example.com", "--promote") == 0
        assert client.get("/api/auth/me", headers=bob).status_code == 401  # old token is dead
        again = client.post("/api/auth/login", data={"username": "bob@example.com", "password": PASSWORD})
        assert again.json()["role"] == "admin"

    def test_promote_unknown_account_fails(self, run):
        assert run("--email", "nobody@example.com", "--promote") == 1


def test_public_registration_never_creates_admins_even_for_the_first_user(client):
    res = client.post("/api/auth/register", json={"name": "First", "email": "first@example.com", "password": PASSWORD})
    assert res.json()["role"] == Role.EMPLOYEE.value
