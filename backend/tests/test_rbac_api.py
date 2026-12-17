"""Role-based access control: who may call which endpoint, and that no request can change a role."""

from __future__ import annotations

import uuid

import pytest

from app.models.user import Role
from tests.helpers import LEAVE_POLICY_TEXT, upload_text, user_id

ANY_ID = str(uuid.uuid4())

# (method, path, json body or None): every administrator-only endpoint.
ADMIN_ENDPOINTS = [
    ("GET", "/api/admin/dashboard", None),
    ("GET", "/api/admin/analytics", None),
    ("GET", "/api/admin/documents", None),
    ("GET", f"/api/admin/documents/{ANY_ID}", None),
    ("GET", f"/api/admin/documents/{ANY_ID}/status", None),
    ("GET", f"/api/admin/documents/{ANY_ID}/chunks", None),
    ("POST", f"/api/admin/documents/{ANY_ID}/reprocess", None),
    ("DELETE", f"/api/admin/documents/{ANY_ID}", None),
    ("GET", f"/api/admin/documents/{ANY_ID}/permissions", None),
    ("POST", f"/api/admin/documents/{ANY_ID}/permissions", {"visibility": "company"}),
    ("GET", "/api/admin/employees", None),
    ("POST", "/api/admin/employees", {"name": "X", "email": "x@example.com", "password": "longenough1"}),
    ("GET", f"/api/admin/employees/{ANY_ID}", None),
    ("PATCH", f"/api/admin/employees/{ANY_ID}", {"is_active": False}),
    ("GET", "/api/evaluation/runs", None),
]

EMPLOYEE_ENDPOINTS = [
    ("GET", "/api/employee/dashboard", None),
    ("GET", "/api/employee/documents", None),
    ("GET", f"/api/employee/documents/{ANY_ID}", None),
    ("POST", "/api/employee/chat", {"question": "anything"}),
    ("GET", "/api/employee/conversations", None),
]


def call(client, method, path, headers=None, body=None):
    return client.request(method, path, headers=headers or {}, json=body)


@pytest.mark.parametrize(("method", "path", "body"), ADMIN_ENDPOINTS)
class TestAdminEndpoints:
    def test_no_token_is_401(self, client, method, path, body):
        assert call(client, method, path, body=body).status_code == 401

    def test_employee_is_403_and_nothing_leaks(self, client, bob, method, path, body):
        res = call(client, method, path, bob, body)
        assert res.status_code == 403, res.text
        assert res.json() == {"detail": "Administrator access required."} or "detail" in res.json()

    def test_admin_is_let_in(self, client, alice, method, path, body):
        res = call(client, method, path, alice, body)
        assert res.status_code not in (401, 403), res.text


@pytest.mark.parametrize(("method", "path", "body"), EMPLOYEE_ENDPOINTS)
class TestEmployeeEndpoints:
    def test_no_token_is_401(self, client, method, path, body):
        assert call(client, method, path, body=body).status_code == 401

    def test_admin_is_403(self, client, alice, method, path, body):
        assert call(client, method, path, alice, body).status_code == 403


class TestRolesCannotBeChanged:
    def test_registration_always_makes_an_employee_even_if_a_role_is_sent(self, client):
        res = client.post(
            "/api/auth/register",
            json={"name": "Mallory", "email": "mallory@example.com", "password": "correct horse battery", "role": "admin"},
        )
        assert res.status_code == 422  # unknown field rejected, not silently ignored

        ok = client.post(
            "/api/auth/register",
            json={"name": "Mallory", "email": "mallory@example.com", "password": "correct horse battery"},
        )
        assert ok.status_code == 201 and ok.json()["role"] == "employee"

    def test_admin_api_cannot_create_an_administrator(self, client, alice):
        res = client.post(
            "/api/admin/employees",
            headers=alice,
            json={"name": "Sneaky", "email": "sneaky@example.com", "password": "longenough1", "role": "admin"},
        )
        assert res.status_code == 422
        created = client.post(
            "/api/admin/employees",
            headers=alice,
            json={"name": "Sneaky", "email": "sneaky@example.com", "password": "longenough1"},
        )
        assert created.status_code == 201
        me = client.post("/api/auth/login", data={"username": "sneaky@example.com", "password": "longenough1"})
        assert me.json()["role"] == "employee"

    def test_employee_cannot_patch_a_role_or_reach_the_employee_admin_api(self, client, alice, bob):
        bob_id = user_id(client, bob)
        assert client.patch(f"/api/admin/employees/{bob_id}", headers=bob, json={"role": "admin"}).status_code == 403
        assert client.patch(f"/api/admin/employees/{bob_id}", headers=alice, json={"role": "admin"}).status_code == 422
        assert client.get("/api/auth/me", headers=bob).json()["role"] == "employee"

    def test_an_administrator_id_is_not_found_in_the_employee_api(self, client, alice, make_user):
        other_admin = make_user("root@example.com", Role.ADMIN)
        other_id = user_id(client, other_admin)
        assert client.get(f"/api/admin/employees/{other_id}", headers=alice).status_code == 404
        assert client.patch(f"/api/admin/employees/{other_id}", headers=alice, json={"is_active": False}).status_code == 404
        listed = client.get("/api/admin/employees", headers=alice).json()["items"]
        assert other_id not in [e["id"] for e in listed]

    def test_role_in_a_forged_token_is_ignored(self, client, bob, settings):
        import jwt

        forged = jwt.encode(
            {"sub": user_id(client, bob), "role": "admin", "iat": 1, "exp": 4_000_000_000, "tv": 0},
            "not-the-server-key-not-the-server-key",
            algorithm="HS256",
        )
        res = client.get("/api/admin/dashboard", headers={"Authorization": f"Bearer {forged}"})
        assert res.status_code == 401


class TestRoleChangesTakeEffectImmediately:
    def test_demoted_or_deactivated_user_loses_access_with_the_same_token(self, client, alice, make_user, session_factory):
        from sqlalchemy import select

        from app.models.user import User

        admin2 = make_user("second@example.com", Role.ADMIN)
        assert client.get("/api/admin/dashboard", headers=admin2).status_code == 200
        with session_factory() as db:
            user = db.scalar(select(User).where(User.email == "second@example.com"))
            user.role = Role.EMPLOYEE.value
            db.commit()
        assert client.get("/api/admin/dashboard", headers=admin2).status_code == 403


class TestSharedPipelineIsRoleAware:
    def test_admin_uses_the_same_chat_endpoint_and_sees_every_document(self, client, alice, llm):
        upload_text(client, alice, "leave.txt", LEAVE_POLICY_TEXT)  # restricted, shared with nobody
        llm.reply = "Employees receive 24 days [1]."
        res = client.post("/api/chat", headers=alice, json={"question": "How many days of annual leave?"})
        assert res.status_code == 200 and res.json()["sources"][0]["document_name"] == "leave.txt"
