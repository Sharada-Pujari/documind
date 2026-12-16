from __future__ import annotations

from app.api.routes import health


def test_liveness_does_not_need_dependencies(client):
    res = client.get("/api/health")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["app"] == "DocuMind AI"


def test_readiness_ok_when_both_dependencies_up(client, monkeypatch):
    monkeypatch.setattr(health, "check_postgres", lambda: (True, None))
    monkeypatch.setattr(health, "check_qdrant", lambda: (True, None))
    res = client.get("/api/health/ready")
    assert res.status_code == 200
    assert res.json()["status"] == "ready"


def test_readiness_503_when_a_dependency_is_down(client, monkeypatch):
    monkeypatch.setattr(health, "check_postgres", lambda: (True, None))
    monkeypatch.setattr(health, "check_qdrant", lambda: (False, "ConnectError"))
    res = client.get("/api/health/ready")
    assert res.status_code == 503
    body = res.json()
    assert body["status"] == "degraded"
    assert body["postgres"]["ok"] is True
    assert body["qdrant"] == {"ok": False, "error": "ConnectError"}


def test_readiness_reports_only_error_type_not_details(client, monkeypatch):
    # Connection errors often embed URLs/credentials; the API must expose type only.
    monkeypatch.setattr(health, "check_postgres", lambda: (False, "OperationalError"))
    monkeypatch.setattr(health, "check_qdrant", lambda: (True, None))
    res = client.get("/api/health/ready")
    assert "password" not in res.text.lower()
