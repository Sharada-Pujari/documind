from __future__ import annotations

from tests.conftest import register_and_login


def test_register_returns_user_without_password_material(client):
    res = client.post("/api/auth/register", json={"email": "New.User@Example.com", "password": "a-long-password"})
    assert res.status_code == 201
    body = res.json()
    assert body["email"] == "new.user@example.com"  # normalised
    assert "password" not in res.text.lower()
    assert "hash" not in res.text.lower()


def test_duplicate_email_is_rejected_case_insensitively(client):
    payload = {"password": "a-long-password"}
    assert client.post("/api/auth/register", json={"email": "a@example.com", **payload}).status_code == 201
    res = client.post("/api/auth/register", json={"email": "A@EXAMPLE.COM", **payload})
    assert res.status_code == 409


def test_register_validates_input(client):
    assert client.post("/api/auth/register", json={"email": "not-an-email", "password": "a-long-password"}).status_code == 422
    assert client.post("/api/auth/register", json={"email": "a@example.com", "password": "short"}).status_code == 422
    assert client.post("/api/auth/register", json={"email": "a@example.com", "password": "x" * 500}).status_code == 422


def test_registration_can_be_disabled(client, settings):
    settings.allow_registration = False
    res = client.post("/api/auth/register", json={"email": "a@example.com", "password": "a-long-password"})
    assert res.status_code == 403


def test_login_and_me(client):
    headers = register_and_login(client, "carol@example.com")
    res = client.get("/api/auth/me", headers=headers)
    assert res.status_code == 200
    assert res.json()["email"] == "carol@example.com"


def test_wrong_password_and_unknown_email_give_identical_errors(client):
    register_and_login(client, "dave@example.com", "right-password-123")
    wrong_pw = client.post("/api/auth/login", data={"username": "dave@example.com", "password": "nope-nope-nope"})
    unknown = client.post("/api/auth/login", data={"username": "ghost@example.com", "password": "nope-nope-nope"})
    assert wrong_pw.status_code == unknown.status_code == 401
    assert wrong_pw.json() == unknown.json()  # no account enumeration


def test_protected_routes_require_a_valid_token(client):
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/auth/me", headers={"Authorization": "Bearer garbage"}).status_code == 401
    assert client.get("/api/documents").status_code == 401
