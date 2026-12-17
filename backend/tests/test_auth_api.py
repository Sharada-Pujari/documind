from __future__ import annotations

import jwt
from pydantic import SecretStr
from sqlalchemy import select

from app.core.security import create_access_token
from app.models.audit import AuditEvent
from app.models.user import Role, User
from tests.conftest import PASSWORD, create_account, login, register_and_login


def _register(client, **overrides):
    body = {"name": "A Person", "email": "a@example.com", "password": "a-long-password", **overrides}
    return client.post("/api/auth/register", json=body)


def test_register_returns_user_without_password_material(client):
    res = _register(client, email="New.User@Example.com", name="  New   User ")
    assert res.status_code == 201
    body = res.json()
    assert body["email"] == "new.user@example.com"  # normalised
    assert body["name"] == "New User"  # whitespace collapsed
    assert "password" not in res.text.lower()
    assert "hash" not in res.text.lower()


def test_public_registration_always_creates_an_employee(client, session_factory):
    assert _register(client).json()["role"] == "employee"
    with session_factory() as db:
        assert db.scalar(select(User.role).where(User.email == "a@example.com")) == "employee"


def test_registration_cannot_ask_for_a_role(client):
    """Mass-assignment guard: unknown fields are rejected outright instead of being silently ignored."""
    for extra in ({"role": "admin"}, {"is_admin": True}, {"department": "HR"}):
        res = _register(client, email="evil@example.com", **extra)
        assert res.status_code == 422, extra


def test_duplicate_email_is_rejected_case_insensitively(client):
    assert _register(client, email="a@example.com").status_code == 201
    assert _register(client, email="A@EXAMPLE.COM").status_code == 409


def test_register_validates_input(client):
    assert _register(client, email="not-an-email").status_code == 422
    assert _register(client, password="short").status_code == 422
    assert _register(client, password="x" * 500).status_code == 422
    assert _register(client, name="   ").status_code == 422
    assert client.post("/api/auth/register", json={"email": "a@example.com", "password": "a-long-password"}).status_code == 422


def test_registration_can_be_disabled(client, settings):
    settings.allow_registration = False
    assert _register(client).status_code == 403
    assert client.get("/api/auth/config").json() == {"registration_enabled": False}


def test_auth_config_reports_registration_enabled(client):
    assert client.get("/api/auth/config").json() == {"registration_enabled": True}


def test_login_and_me(client):
    headers = register_and_login(client, "carol@example.com")
    res = client.get("/api/auth/me", headers=headers)
    assert res.status_code == 200
    assert res.json()["email"] == "carol@example.com"
    assert res.json()["role"] == "employee"


def test_login_returns_the_role_for_the_redirect(client, session_factory):
    create_account(session_factory, "boss@example.com", Role.ADMIN)
    res = client.post("/api/auth/login", data={"username": "boss@example.com", "password": PASSWORD})
    assert res.json()["role"] == "admin"


def test_wrong_password_and_unknown_email_give_identical_errors(client):
    register_and_login(client, "dave@example.com", "right-password-123")
    wrong_pw = client.post("/api/auth/login", data={"username": "dave@example.com", "password": "nope-nope-nope"})
    unknown = client.post("/api/auth/login", data={"username": "ghost@example.com", "password": "nope-nope-nope"})
    assert wrong_pw.status_code == unknown.status_code == 401
    assert wrong_pw.json() == unknown.json()  # no account enumeration


def test_a_deactivated_account_cannot_log_in_and_looks_like_a_wrong_password(client, session_factory):
    create_account(session_factory, "gone@example.com")
    with session_factory() as db:
        db.scalar(select(User).where(User.email == "gone@example.com")).is_active = False
        db.commit()
    res = client.post("/api/auth/login", data={"username": "gone@example.com", "password": PASSWORD})
    assert res.status_code == 401
    assert res.json() == {"detail": "Incorrect e-mail or password."}


def test_protected_routes_require_a_valid_token(client):
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/auth/me", headers={"Authorization": "Bearer garbage"}).status_code == 401
    assert client.get("/api/admin/documents").status_code == 401
    assert client.get("/api/employee/dashboard").status_code == 401


def test_the_token_carries_no_role(client, session_factory, settings):
    """The role is read from the database on every request; it never travels in the token, so there is nothing
    in it to forge."""
    create_account(session_factory, "boss@example.com", Role.ADMIN)
    token = client.post("/api/auth/login", data={"username": "boss@example.com", "password": PASSWORD}).json()[
        "access_token"
    ]
    claims = jwt.decode(token, settings.app_secret_key.get_secret_value(), algorithms=["HS256"])
    assert set(claims) == {"sub", "iat", "exp", "tv"}


def test_a_forged_role_claim_changes_nothing(client, session_factory, settings):
    create_account(session_factory, "worker@example.com", Role.EMPLOYEE)
    with session_factory() as db:
        user = db.scalar(select(User).where(User.email == "worker@example.com"))
        user_id = str(user.id)
    forged = jwt.encode(
        {"sub": user_id, "tv": 0, "role": "admin", "exp": 9999999999}, settings.app_secret_key.get_secret_value(), "HS256"
    )
    res = client.get("/api/admin/dashboard", headers={"Authorization": f"Bearer {forged}"})
    assert res.status_code == 403


def test_a_token_signed_with_another_key_is_rejected(client, session_factory, settings):
    create_account(session_factory, "worker@example.com")
    with session_factory() as db:
        user_id = str(db.scalar(select(User.id).where(User.email == "worker@example.com")))
    other = settings.model_copy(update={"app_secret_key": SecretStr("a-completely-different-secret-key-0123456789")})
    token = create_access_token(user_id, other)
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_logout_invalidates_every_token_of_the_account(client):
    headers = register_and_login(client, "erin@example.com")
    second_device = login(client, "erin@example.com")
    assert client.get("/api/auth/me", headers=headers).status_code == 200
    assert client.post("/api/auth/logout", headers=headers).status_code == 204
    assert client.get("/api/auth/me", headers=headers).status_code == 401
    assert client.get("/api/auth/me", headers=second_device).status_code == 401
    # signing in again works
    assert client.get("/api/auth/me", headers=login(client, "erin@example.com")).status_code == 200


def test_change_password(client):
    headers = register_and_login(client, "fay@example.com", "old-password-123")
    other_session = login(client, "fay@example.com", "old-password-123")

    wrong = client.post(
        "/api/auth/change-password", headers=headers, json={"current_password": "nope", "new_password": "new-password-123"}
    )
    assert wrong.status_code == 400

    same = client.post(
        "/api/auth/change-password",
        headers=headers,
        json={"current_password": "old-password-123", "new_password": "old-password-123"},
    )
    assert same.status_code == 422

    ok = client.post(
        "/api/auth/change-password",
        headers=headers,
        json={"current_password": "old-password-123", "new_password": "new-password-123"},
    )
    assert ok.status_code == 200
    fresh = {"Authorization": f"Bearer {ok.json()['access_token']}"}
    assert client.get("/api/auth/me", headers=fresh).status_code == 200  # this session continues
    assert client.get("/api/auth/me", headers=headers).status_code == 401  # the old token is dead
    assert client.get("/api/auth/me", headers=other_session).status_code == 401
    assert client.post("/api/auth/login", data={"username": "fay@example.com", "password": "old-password-123"}).status_code == 401
    assert client.post("/api/auth/login", data={"username": "fay@example.com", "password": "new-password-123"}).status_code == 200


def test_sign_in_and_registration_are_recorded_without_secrets(client, session_factory):
    register_and_login(client, "gus@example.com")
    with session_factory() as db:
        rows = db.scalars(select(AuditEvent)).all()
        assert {r.action for r in rows} == {"auth.register", "auth.login"}
        assert "password" not in repr([(r.detail, r.target_label) for r in rows]).lower()
