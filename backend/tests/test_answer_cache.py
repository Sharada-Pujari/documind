"""The answer cache: it must save work without ever serving a stale or foreign answer."""

from __future__ import annotations

import logging
import uuid

import pytest

from app.api.deps import get_settings
from app.schemas.chat import ChatResponse, ChatRetrievalInfo
from app.services.answer_cache import AnswerCache, cache_key, normalise_question
from app.services.ingestion_service import process_document
from tests.fakes import FailingLLM
from tests.helpers import EXPENSE_POLICY_TEXT, LEAVE_POLICY_TEXT, upload_text

Q = "How many days of annual leave do employees get?"


def ask(client, headers, question=Q, **body):
    return client.post("/api/chat", headers=headers, json={"question": question, **body})


def with_settings(client, settings, **update):
    client.app.dependency_overrides[get_settings] = lambda: settings.model_copy(update=update)


@pytest.fixture
def cached(answer_cache, llm):
    answer_cache.max_entries = 64
    llm.reply = "Employees receive 24 days [1]."
    return answer_cache


@pytest.fixture
def leave(client, alice) -> str:
    return upload_text(client, alice, "leave.txt", LEAVE_POLICY_TEXT)


class TestCaching:
    def test_second_identical_question_is_served_from_cache_without_the_model(self, client, alice, leave, cached, llm, reranker):
        first = ask(client, alice).json()
        assert first["cached"] is False and len(llm.calls) == 1
        retrievals = len(reranker.calls)
        for _, _, entry in cached._entries.values():
            entry.retrieval.took_ms = 99999.0  # pretend the original request was very slow (e.g. a cold model load)

        second = ask(client, alice).json()
        assert second["cached"] is True
        assert len(llm.calls) == 1 and len(reranker.calls) == retrievals  # no model call, no retrieval at all
        strip = lambda body: {  # noqa: E731
            **{k: v for k, v in body.items() if k not in ("cached", "retrieval")},
            "retrieval": {k: v for k, v in body["retrieval"].items() if k != "took_ms"},
        }
        assert strip(second) == strip(first)  # identical answer, sources and retrieval details
        assert second["retrieval"]["took_ms"] < 5000  # a hit reports its own cost, not the original request's
        assert cached.hits == 1

    def test_wording_differences_that_do_not_change_the_question_still_hit(self, client, alice, leave, cached, llm):
        ask(client, alice)
        assert ask(client, alice, "  how MANY days of   annual leave do employees get?  ").json()["cached"] is True
        assert len(llm.calls) == 1
        assert normalise_question(" A \n b ") == "a b"

    def test_a_different_question_is_a_miss(self, client, alice, leave, cached, llm):
        ask(client, alice)
        assert ask(client, alice, "How many days of sick leave?").json()["cached"] is False
        assert len(llm.calls) == 2


class TestIsolation:
    def test_one_users_cached_answer_is_never_served_to_another(self, client, alice, bob, leave, cached, llm):
        alice_answer = ask(client, alice).json()
        bob_doc = upload_text(client, bob, "leave.txt", LEAVE_POLICY_TEXT)  # identical text, different owner
        bob_answer = ask(client, bob).json()

        assert bob_answer["cached"] is False and len(llm.calls) == 2
        assert {s["document_id"] for s in bob_answer["sources"]} == {bob_doc}
        assert leave not in {s["document_id"] for s in bob_answer["sources"]}
        assert alice_answer["sources"][0]["document_id"] == leave

        assert ask(client, bob).json()["cached"] is True  # and bob's own repeat does hit
        assert ask(client, alice).json()["sources"][0]["document_id"] == leave

    def test_the_cache_does_not_bypass_ownership_checks(self, client, alice, bob, leave, cached):
        ask(client, alice, document_ids=[leave])
        res = ask(client, bob, document_ids=[leave])  # the key would differ, but the check must come first anyway
        assert res.status_code == 404

    def test_requires_login(self, client, leave, cached):
        assert client.post("/api/chat", json={"question": Q}).status_code == 401


class TestInvalidation:
    def test_uploading_a_document_invalidates(self, client, alice, leave, cached, llm):
        ask(client, alice)
        upload_text(client, alice, "expenses.txt", EXPENSE_POLICY_TEXT)
        assert ask(client, alice).json()["cached"] is False
        assert len(llm.calls) == 2

    def test_deleting_a_document_purges_and_invalidates(self, client, alice, leave, cached, llm):
        other = upload_text(client, alice, "expenses.txt", EXPENSE_POLICY_TEXT)
        ask(client, alice)
        assert len(cached) == 1
        assert client.delete(f"/api/documents/{other}", headers=alice).status_code == 204
        assert len(cached) == 0  # text is gone from memory immediately, not after the TTL
        assert ask(client, alice).json()["cached"] is False

    def test_a_deleted_document_is_never_cited_from_the_cache(self, client, alice, leave, cached, llm):
        ask(client, alice)
        assert client.delete(f"/api/documents/{leave}", headers=alice).status_code == 204
        after = ask(client, alice).json()
        assert after["cached"] is False and after["sources"] == []

    def test_reindexing_a_document_invalidates(self, client, alice, leave, cached, llm, session_factory, settings, embedder, vector_store):
        ask(client, alice)
        process_document(uuid.UUID(leave), session_factory, settings, embedder, vector_store, bump_version=True)
        assert ask(client, alice).json()["cached"] is False
        assert len(llm.calls) == 2

    def test_another_users_activity_does_not_invalidate_my_entries(self, client, alice, bob, leave, cached, llm):
        ask(client, alice)
        upload_text(client, bob, "bobs.txt", EXPENSE_POLICY_TEXT)
        assert ask(client, alice).json()["cached"] is True  # bob's upload is not in alice's scope
        bob_doc = client.get("/api/documents", headers=bob).json()["items"][0]["id"]
        assert client.delete(f"/api/documents/{bob_doc}", headers=bob).status_code == 204
        assert ask(client, alice).json()["cached"] is True  # and neither is bob's delete (it purges only bob's entries)
        assert len(llm.calls) == 1

    def test_a_different_scope_or_top_k_is_a_miss(self, client, alice, leave, cached, llm):
        other = upload_text(client, alice, "expenses.txt", EXPENSE_POLICY_TEXT)
        ask(client, alice)
        assert ask(client, alice, document_ids=[leave]).json()["cached"] is False
        assert ask(client, alice, document_ids=[leave]).json()["cached"] is True
        assert ask(client, alice, document_ids=[other]).json()["cached"] is False
        assert ask(client, alice, top_k=2).json()["cached"] is False

    @pytest.mark.parametrize(
        "change",
        [{"llm_model": "another-model"}, {"min_rerank_score": -3.0}, {"llm_temperature": 0.9}, {"max_context_chars": 5000}],
    )
    def test_changing_the_model_or_pipeline_settings_is_a_miss(self, client, settings, alice, leave, cached, llm, change):
        ask(client, alice)
        with_settings(client, settings, **change)
        assert ask(client, alice).json()["cached"] is False


class TestWhatIsNotCached:
    def test_model_errors_are_never_cached(self, client, alice, leave, cached, llm):
        from app.api.deps import provide_llm_factory

        client.app.dependency_overrides[provide_llm_factory] = lambda: (lambda: FailingLLM())
        assert ask(client, alice).status_code == 502
        assert len(cached) == 0
        client.app.dependency_overrides[provide_llm_factory] = lambda: (lambda: llm)
        recovered = ask(client, alice)
        assert recovered.status_code == 200 and recovered.json()["cached"] is False

    def test_gate_refusals_are_not_cached(self, client, settings, alice, leave, cached, llm):
        with_settings(client, settings, min_rerank_score=1000.0)
        res = ask(client, alice).json()
        assert res["sufficient_evidence"] is False and res["generation"] is None
        assert len(cached) == 0 and llm.calls == []

    def test_disabled_cache_never_stores(self, client, alice, leave, answer_cache, llm):
        assert answer_cache.max_entries == 0
        llm.reply = "24 days [1]."
        ask(client, alice)
        assert ask(client, alice).json()["cached"] is False and len(llm.calls) == 2


def test_cache_hits_log_no_question_or_answer(client, alice, leave, cached, caplog):
    ask(client, alice)
    with caplog.at_level(logging.DEBUG):
        ask(client, alice)
    assert "chat cache hit" in caplog.text
    assert "annual leave" not in caplog.text and "24 days" not in caplog.text


# ----------------------------------------------------------------------------- the cache object itself
def response(text: str = "a") -> ChatResponse:
    return ChatResponse(
        question="q", answer=text, sufficient_evidence=True, insufficient_reason=None, sources=[],
        retrieval=ChatRetrievalInfo(
            mode="hybrid", top_k=5, reranked=True, top_rerank_score=1.0, min_rerank_score=-8.0,
            candidates={}, timings={}, took_ms=1.0, standalone_question=None, rewrite_failed=False,
        ),
        generation=None, cached=False,
    )


class Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


class TestCacheObject:
    def test_ttl_expiry(self):
        clock = Clock()
        cache = AnswerCache(8, ttl_seconds=10, clock=clock)
        owner = uuid.uuid4()
        cache.put(owner, "k", response())
        clock.now = 9.9
        assert cache.get("k") is not None
        clock.now = 10.1
        assert cache.get("k") is None and len(cache) == 0

    def test_lru_eviction_keeps_recently_used(self):
        cache = AnswerCache(2, ttl_seconds=100)
        owner = uuid.uuid4()
        cache.put(owner, "a", response("a"))
        cache.put(owner, "b", response("b"))
        cache.get("a")  # a is now the most recently used
        cache.put(owner, "c", response("c"))
        assert cache.get("b") is None and cache.get("a") is not None and cache.get("c") is not None

    def test_purge_owner_only_touches_that_owner(self):
        cache = AnswerCache(8, ttl_seconds=100)
        a, b = uuid.uuid4(), uuid.uuid4()
        cache.put(a, "1", response())
        cache.put(a, "2", response())
        cache.put(b, "3", response())
        assert cache.purge_owner(a) == 2
        assert cache.get("1") is None and cache.get("3") is not None

    def test_entries_are_copied_in_and_out(self):
        cache = AnswerCache(8, ttl_seconds=100)
        original = response("original")
        cache.put(uuid.uuid4(), "k", original)
        original.answer = "mutated after put"
        got = cache.get("k")
        assert got.answer == "original"
        got.answer = "mutated after get"
        assert cache.get("k").answer == "original"

    def test_size_zero_disables(self):
        cache = AnswerCache(0, ttl_seconds=100)
        cache.put(uuid.uuid4(), "k", response())
        assert cache.get("k") is None and not cache.enabled


def test_key_depends_on_the_user_and_the_scope(settings):
    a, b = uuid.uuid4(), uuid.uuid4()
    scope = [["doc", 1, "hash"]]
    base = cache_key(a, Q, scope, 5, settings)
    assert base == cache_key(a, Q.upper(), scope, 5, settings)
    assert base != cache_key(b, Q, scope, 5, settings)
    assert base != cache_key(a, Q, [["doc", 2, "hash"]], 5, settings)
    assert base != cache_key(a, Q, [["doc", 1, "other-hash"]], 5, settings)
    assert base != cache_key(a, Q, scope, 4, settings)
