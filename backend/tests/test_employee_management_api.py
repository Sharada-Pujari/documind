"""Administrator: employee accounts (create, edit, deactivate) and what that does to their sessions."""

from __future__ import annotations

from tests.conftest import PASSWORD, login
from tests.helpers import LEAVE_POLICY_TEXT, grant, upload_text, user_id

NEW = {"name": "Priya Nair", "email": "priya@example.com", "password": "first-password-1", "department": "  hr "}


def create(client, admin, **over):
    return client.post("/api/admin/employees", headers=admin, json={**NEW, **over})


class TestCreate:
    def test_creates_an_employee_who_can_sign_in_with_the_given_password(self, client, alice):
        res = create(client, alice)
        assert res.status_code == 201, res.text
        body = res.json()
        assert body["name"] == "Priya Nair" and body["department"] == "hr" and body["is_active"] is True
        assert "password" not in body and "password_hash" not in body
        login_res = client.post("/api/auth/login", data={"username": NEW["email"], "password": NEW["password"]})
        assert login_res.status_code == 200 and login_res.json()["role"] == "employee"

    def test_duplicate_email_is_409(self, client, alice):
        assert create(client, alice).status_code == 201
        assert create(client, alice, email="PRIYA@example.com").status_code == 409

    def test_short_password_and_bad_email_are_rejected(self, client, alice):
        assert create(client, alice, password="short").status_code == 422
        assert create(client, alice, email="not-an-email").status_code == 422

    def test_creation_is_recorded_without_the_password(self, client, alice):
        create(client, alice)
        feed = client.get("/api/admin/dashboard", headers=alice).json()["recent_activity"]
        assert any(a["action"] == "employee.created" and a["target_label"] == NEW["email"] for a in feed)
        assert NEW["password"] not in str(feed)


class TestListAndDetail:
    def test_list_search_and_filters(self, client, alice, make_user):
        make_user("a@example.com", department="Finance", name="Anna Fin")
        make_user("b@example.com", department="HR", name="Ben Hr")
        listing = client.get("/api/admin/employees", headers=alice).json()
        assert listing["total"] == 2 and sorted(listing["departments"]) == ["Finance", "HR"]
        assert client.get("/api/admin/employees?q=anna", headers=alice).json()["total"] == 1
        assert client.get("/api/admin/employees?department=HR", headers=alice).json()["total"] == 1
        assert client.get("/api/admin/employees?active=false", headers=alice).json()["total"] == 0

    def test_detail_lists_exactly_what_the_employee_can_read(self, client, alice, bob):
        shared = upload_text(client, alice, "leave.txt", LEAVE_POLICY_TEXT)
        upload_text(client, alice, "secret.txt", "Board only. Salary bands are confidential.")
        bob_id = user_id(client, bob)
        assert client.get(f"/api/admin/employees/{bob_id}", headers=alice).json()["documents"] == []
        grant(client, alice, shared, users=[bob_id])
        detail = client.get(f"/api/admin/employees/{bob_id}", headers=alice).json()
        assert [d["filename"] for d in detail["documents"]] == ["leave.txt"]
        assert detail["accessible_documents"] == 1

    def test_unknown_employee_is_404(self, client, alice):
        assert client.get("/api/admin/employees/00000000-0000-0000-0000-000000000000", headers=alice).status_code == 404


class TestUpdate:
    def test_edit_name_and_department_and_clear_department(self, client, alice, make_user):
        make_user("a@example.com", department="Finance")
        eid = client.get("/api/admin/employees", headers=alice).json()["items"][0]["id"]
        res = client.patch(f"/api/admin/employees/{eid}", headers=alice, json={"name": "New Name", "department": "Ops"})
        assert res.status_code == 200 and (res.json()["name"], res.json()["department"]) == ("New Name", "Ops")
        cleared = client.patch(f"/api/admin/employees/{eid}", headers=alice, json={"department": None})
        assert cleared.json()["department"] is None

    def test_empty_patch_and_unknown_fields_are_rejected(self, client, alice, bob):
        bob_id = user_id(client, bob)
        assert client.patch(f"/api/admin/employees/{bob_id}", headers=alice, json={}).status_code == 422
        assert client.patch(f"/api/admin/employees/{bob_id}", headers=alice, json={"email": "x@y.com"}).status_code == 422

    def test_deactivation_kills_existing_sessions_and_blocks_login(self, client, alice, bob):
        bob_id = user_id(client, bob)
        assert client.get("/api/employee/dashboard", headers=bob).status_code == 200
        off = client.patch(f"/api/admin/employees/{bob_id}", headers=alice, json={"is_active": False})
        assert off.status_code == 200 and off.json()["is_active"] is False
        assert client.get("/api/employee/dashboard", headers=bob).status_code == 401
        relog = client.post("/api/auth/login", data={"username": "bob@example.com", "password": PASSWORD})
        assert relog.status_code == 401

        client.patch(f"/api/admin/employees/{bob_id}", headers=alice, json={"is_active": True})
        assert client.get("/api/employee/dashboard", headers=bob).status_code == 401  # the old token stays dead
        assert client.get("/api/employee/dashboard", headers=login(client, "bob@example.com")).status_code == 200

    def test_password_reset_signs_the_employee_out_and_the_new_password_works(self, client, alice, bob):
        bob_id = user_id(client, bob)
        client.patch(f"/api/admin/employees/{bob_id}", headers=alice, json={"new_password": "brand-new-pass-9"})
        assert client.get("/api/employee/dashboard", headers=bob).status_code == 401
        assert client.post("/api/auth/login", data={"username": "bob@example.com", "password": PASSWORD}).status_code == 401
        assert client.post(
            "/api/auth/login", data={"username": "bob@example.com", "password": "brand-new-pass-9"}
        ).status_code == 200

    def test_changes_are_audited_with_the_kind_of_change_only(self, client, alice, bob):
        bob_id = user_id(client, bob)
        client.patch(f"/api/admin/employees/{bob_id}", headers=alice, json={"is_active": False})
        feed = client.get("/api/admin/dashboard", headers=alice).json()["recent_activity"]
        assert any(a["action"] == "employee.deactivated" for a in feed)
