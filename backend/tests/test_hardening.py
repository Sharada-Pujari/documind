"""Rate limiting, security headers, and the production switches."""

from __future__ import annotations

import io

import pytest
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient

from app.api.deps import get_settings
from app.core.ratelimit import RateLimits, SlidingWindowLimiter, retry_after_header
from app.core.security_headers import SecurityHeadersMiddleware
from tests.conftest import register_and_login
from tests.helpers import LEAVE_POLICY_TEXT, upload_text


def with_settings(client, settings, **update):
    client.app.dependency_overrides[get_settings] = lambda: settings.model_copy(update=update)


class Clock:
    now = 1000.0

    def __call__(self) -> float:
        return self.now


# ----------------------------------------------------------------------------- the limiter itself
class TestSlidingWindow:
    def test_allows_up_to_the_limit_then_reports_how_long_to_wait(self):
        clock = Clock()
        limiter = SlidingWindowLimiter(3, 60, clock=clock)
        assert [limiter.check("k") for _ in range(3)] == [None, None, None]
        clock.now += 20
        wait = limiter.check("k")
        assert wait == pytest.approx(40.0)  # the oldest hit leaves the window 60s after it happened
        assert retry_after_header(wait) == "40"

    def test_the_window_slides(self):
        clock = Clock()
        limiter = SlidingWindowLimiter(2, 60, clock=clock)
        limiter.check("k")
        clock.now += 30
        limiter.check("k")
        clock.now += 31  # the first hit is now 61s old, the second 31s
        assert limiter.check("k") is None
        assert limiter.check("k") is not None

    def test_blocked_requests_are_not_counted_so_waiting_helps(self):
        clock = Clock()
        limiter = SlidingWindowLimiter(1, 60, clock=clock)
        limiter.check("k")
        for _ in range(50):
            assert limiter.check("k") is not None  # hammering does not extend the block
        clock.now += 60.1
        assert limiter.check("k") is None

    def test_keys_are_independent(self):
        limiter = SlidingWindowLimiter(1, 60, clock=Clock())
        assert limiter.check("a") is None and limiter.check("b") is None
        assert limiter.check("a") is not None

    def test_zero_disables_the_limit(self):
        limiter = SlidingWindowLimiter(0, 60, clock=Clock())
        assert all(limiter.check("k") is None for _ in range(1000))

    def test_memory_is_bounded(self):
        clock = Clock()
        limiter = SlidingWindowLimiter(5, 60, max_keys=100, clock=clock)
        for i in range(1000):
            limiter.check(f"attacker-{i}")
        assert len(limiter._hits) <= 101

    def test_registry_rebuilds_when_the_configured_limit_changes(self):
        limits = RateLimits(clock=Clock())
        assert limits.check("x", "k", 1) is None and limits.check("x", "k", 1) is not None
        assert limits.check("x", "k", 5) is None  # a new limit starts a fresh window


# ----------------------------------------------------------------------------- login and register
def login(client, email="alice@example.com", password="wrong password", headers=None):
    return client.post("/api/auth/login", data={"username": email, "password": password}, headers=headers or {})


class TestLoginLimit:
    def test_repeated_attempts_from_one_address_get_429_with_retry_after(self, client, settings):
        with_settings(client, settings, rate_limit_login_per_minute=3)
        assert [login(client).status_code for _ in range(3)] == [401, 401, 401]
        blocked = login(client)
        assert blocked.status_code == 429
        assert int(blocked.headers["retry-after"]) >= 1
        assert "Too many" in blocked.json()["detail"]

    def test_the_correct_password_is_also_blocked_once_over_the_limit(self, client, settings):
        register_and_login(client, "alice@example.com", "correct horse battery")
        with_settings(client, settings, rate_limit_login_per_minute=2)
        login(client, password="nope")
        login(client, password="nope")
        assert login(client, password="correct horse battery").status_code == 429  # no free guess for the attacker

    def test_a_forged_forwarded_for_header_does_not_help_when_proxies_are_not_trusted(self, client, settings):
        with_settings(client, settings, rate_limit_login_per_minute=3, trust_proxy_headers=False)
        # a different e-mail each time, so only the per-address limit can be what stops the 4th attempt
        codes = [
            login(client, email=f"user{i}@example.com", headers={"X-Forwarded-For": f"10.0.0.{i}"}).status_code
            for i in range(5)
        ]
        assert codes == [401, 401, 401, 429, 429]

    def test_behind_a_trusted_proxy_each_real_client_has_its_own_budget(self, client, settings):
        # different e-mails so only the per-address budget is in play here
        with_settings(client, settings, rate_limit_login_per_minute=2, trust_proxy_headers=True)
        for ip in ("1.1.1.1", "2.2.2.2"):
            for n in range(2):
                assert login(client, email=f"u{ip}{n}@example.com", headers={"X-Forwarded-For": ip}).status_code == 401
        assert login(client, email="z@example.com", headers={"X-Forwarded-For": "1.1.1.1"}).status_code == 429
        assert login(client, email="z@example.com", headers={"X-Forwarded-For": "3.3.3.3"}).status_code == 401

    def test_one_account_cannot_be_guessed_at_from_many_addresses(self, client, settings):
        with_settings(client, settings, rate_limit_login_per_minute=3, trust_proxy_headers=True)
        codes = [login(client, email="victim@example.com", headers={"X-Forwarded-For": f"9.9.9.{i}"}).status_code for i in range(5)]
        assert codes == [401, 401, 401, 429, 429]  # every address is fresh, but the account is not

    def test_email_matching_ignores_case_and_padding(self, client, settings):
        with_settings(client, settings, rate_limit_login_per_minute=2, trust_proxy_headers=True)
        variants = ["Victim@Example.com", " victim@example.com", "VICTIM@EXAMPLE.COM"]
        codes = [login(client, email=e, headers={"X-Forwarded-For": f"8.8.8.{i}"}).status_code for i, e in enumerate(variants)]
        assert codes == [401, 401, 429]

    def test_registration_has_its_own_limit(self, client, settings):
        with_settings(client, settings, rate_limit_register_per_minute=2)
        codes = [
            client.post("/api/auth/register", json={"name": "User", "email": f"user{i}@example.com", "password": "correct horse battery"}).status_code
            for i in range(3)
        ]
        assert codes == [201, 201, 429]

    def test_disabled_by_zero(self, client, settings):
        with_settings(client, settings, rate_limit_login_per_minute=0)
        assert {login(client).status_code for _ in range(30)} == {401}


# ----------------------------------------------------------------------------- model-calling endpoints
class TestModelEndpointLimit:
    @pytest.fixture
    def setup(self, client, settings, alice, llm):
        doc_a = upload_text(client, alice, "a.txt", LEAVE_POLICY_TEXT)
        doc_b = upload_text(client, alice, "b.txt", LEAVE_POLICY_TEXT.replace("24", "18"))
        conversation = client.post("/api/conversations", headers=alice, json={}).json()["id"]
        llm.reply = "24 days [1]."
        with_settings(client, settings, rate_limit_llm_per_minute=2)
        return doc_a, doc_b, conversation

    def test_chat(self, client, alice, setup):
        codes = [client.post("/api/chat", headers=alice, json={"question": f"annual leave days {i}"}).status_code for i in range(3)]
        assert codes == [200, 200, 429]

    def test_the_budget_is_shared_across_chat_conversations_stream_and_compare(self, client, alice, setup):
        doc_a, doc_b, conv = setup
        assert client.post("/api/chat", headers=alice, json={"question": "annual leave days"}).status_code == 200
        assert client.post(f"/api/conversations/{conv}/messages", headers=alice, json={"question": "annual leave days"}).status_code == 200
        for res in (
            client.post(f"/api/conversations/{conv}/messages/stream", headers=alice, json={"question": "annual leave days"}),
            client.post("/api/compare", headers=alice, json={"document_ids": [doc_a, doc_b], "topic": "annual leave"}),
            client.post("/api/chat", headers=alice, json={"question": "annual leave days"}),
        ):
            assert res.status_code == 429 and int(res.headers["retry-after"]) >= 1

    def test_users_have_separate_budgets(self, client, alice, bob, setup):
        for _ in range(3):
            client.post("/api/chat", headers=alice, json={"question": "annual leave days"})
        assert client.post("/api/chat", headers=bob, json={"question": "annual leave days"}).status_code != 429

    def test_a_rejected_request_does_not_reach_the_model(self, client, alice, setup, llm):
        for _ in range(2):
            client.post("/api/chat", headers=alice, json={"question": "annual leave days"})
        calls = len(llm.calls)
        client.post("/api/chat", headers=alice, json={"question": "annual leave days"})
        assert len(llm.calls) == calls

    def test_unauthenticated_requests_get_401_not_429(self, client, setup):
        assert {client.post("/api/chat", json={"question": "x"}).status_code for _ in range(5)} == {401}

    def test_reading_endpoints_are_not_limited(self, client, alice, setup):
        for _ in range(5):
            assert client.get("/api/admin/documents", headers=alice).status_code == 200


# ----------------------------------------------------------------------------- headers
API_EXPECTED = {
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "referrer-policy": "no-referrer",
    "cache-control": "no-store",
    "cross-origin-resource-policy": "same-origin",
}


class TestSecurityHeaders:
    def test_every_api_response_carries_them(self, client, alice):
        for res in (client.get("/api/health"), client.get("/api/admin/documents", headers=alice)):
            for name, value in API_EXPECTED.items():
                assert res.headers[name] == value, (res.url, name)
            assert res.headers["content-security-policy"] == "default-src 'none'; frame-ancestors 'none'"
            assert "camera=()" in res.headers["permissions-policy"]

    def test_error_responses_carry_them_too(self, client):
        for res in (client.get("/api/admin/documents"), client.get("/api/nope"), client.post("/api/auth/register", json={})):
            assert res.status_code in (401, 404, 422)
            assert res.headers["x-content-type-options"] == "nosniff" and res.headers["cache-control"] == "no-store"

    def test_the_docs_page_is_not_given_the_api_csp_which_would_break_it(self, client):
        res = client.get("/docs")
        assert res.status_code == 200 and res.headers["x-content-type-options"] == "nosniff"
        assert "content-security-policy" not in res.headers and res.headers.get("cache-control") != "no-store"

    def test_not_sent_over_plain_http_in_development(self, client):
        assert "strict-transport-security" not in client.get("/api/health").headers

    def test_streaming_still_streams_and_keeps_the_routes_own_cache_header(self, client, alice, llm, settings):
        upload_text(client, alice, "a.txt", LEAVE_POLICY_TEXT)
        conv = client.post("/api/conversations", headers=alice, json={}).json()["id"]
        llm.reply = "24 days [1]."
        res = client.post(f"/api/conversations/{conv}/messages/stream", headers=alice, json={"question": "annual leave days"})
        assert res.status_code == 200 and "text/event-stream" in res.headers["content-type"]
        assert "event: token" in res.text and "event: final" in res.text
        assert res.headers["x-content-type-options"] == "nosniff"
        assert res.headers["x-accel-buffering"] == "no"  # the route's own header was not clobbered


def tiny_app(**middleware) -> TestClient:
    app = FastAPI()

    @app.get("/api/ping")
    def ping():
        return {"ok": True}

    @app.get("/api/custom")
    def custom():
        from fastapi.responses import JSONResponse

        return JSONResponse({"ok": True}, headers={"Cache-Control": "max-age=60", "X-Frame-Options": "SAMEORIGIN"})

    @app.get("/api/stream")
    def stream():
        return StreamingResponse(io.BytesIO(b"chunk-1|chunk-2|chunk-3"), media_type="text/plain")

    app.add_middleware(SecurityHeadersMiddleware, **middleware)
    return TestClient(app, base_url="https://testserver")


class TestMiddlewareDirectly:
    def test_hsts_only_in_production_over_https(self):
        assert "max-age=31536000" in tiny_app(production=True).get("/api/ping").headers["strict-transport-security"]
        assert "strict-transport-security" not in tiny_app(production=False).get("/api/ping").headers
        http = TestClient(tiny_app(production=True).app, base_url="http://testserver")
        assert "strict-transport-security" not in http.get("/api/ping").headers

    def test_forwarded_proto_is_trusted_only_when_configured(self):
        def over_proxy(trust: bool):
            plain = TestClient(tiny_app(production=True, trust_proxy_headers=trust).app, base_url="http://testserver")
            return plain.get("/api/ping", headers={"X-Forwarded-Proto": "https"}).headers

        assert "strict-transport-security" in over_proxy(True)
        assert "strict-transport-security" not in over_proxy(False)

    def test_existing_headers_are_never_overwritten(self):
        headers = tiny_app().get("/api/custom").headers
        assert headers["cache-control"] == "max-age=60" and headers["x-frame-options"] == "SAMEORIGIN"
        assert headers["x-content-type-options"] == "nosniff"  # the ones it did not set are still added

    def test_bodies_pass_through_unchanged(self):
        assert tiny_app().get("/api/stream").text == "chunk-1|chunk-2|chunk-3"


# ----------------------------------------------------------------------------- production switches
class TestProductionMode:
    @pytest.fixture
    def production_app(self, monkeypatch):
        from app.core import config
        from app.main import create_app

        monkeypatch.setenv("APP_ENV", "production")
        monkeypatch.setenv("APP_SECRET_KEY", "x" * 48)
        config.get_settings.cache_clear()
        try:
            yield TestClient(create_app())
        finally:
            monkeypatch.undo()
            config.get_settings.cache_clear()

    def test_interactive_docs_and_schema_are_off(self, production_app):
        for path in ("/docs", "/redoc", "/openapi.json"):
            assert production_app.get(path).status_code == 404, path
        assert production_app.get("/api/health").status_code == 200  # the API itself is unaffected

    def test_docs_are_on_in_development(self, client):
        for path in ("/docs", "/redoc", "/openapi.json"):
            assert client.get(path).status_code == 200, path

    def test_production_refuses_the_placeholder_secret(self, monkeypatch):
        from app.core.config import Settings

        with pytest.raises(ValueError):
            Settings(_env_file=None, app_env="production")
