"""Background model warm-up: calls both models, never raises, and is skippable."""

from __future__ import annotations

from app.core import warmup
from app.core.config import Settings
from tests.fakes import ExplodingEmbedder, ExplodingReranker, FakeEmbedder, FakeReranker


def test_warm_up_runs_one_inference_on_each_model():
    embedder, reranker = FakeEmbedder(), FakeReranker()
    warmup.warm_models(embedder, reranker)
    assert len(embedder.document_calls) == 1 and len(reranker.calls) == 1


def test_a_failing_model_never_stops_the_server_and_the_other_still_warms(caplog):
    reranker = FakeReranker()
    warmup.warm_models(ExplodingEmbedder(), reranker)  # raises RuntimeError("... secret detail")
    assert len(reranker.calls) == 1
    assert "secret detail" not in caplog.text  # only the exception type is logged
    warmup.warm_models(FakeEmbedder(), ExplodingReranker())  # must not raise either


def test_disabled_warm_up_starts_nothing():
    assert warmup.start_warmup(Settings(_env_file=None, warmup_models=False)) is None


def test_enabled_warm_up_runs_on_a_daemon_thread(monkeypatch):
    embedder, reranker = FakeEmbedder(), FakeReranker()
    monkeypatch.setattr(warmup, "get_embedder", lambda s: embedder)
    monkeypatch.setattr(warmup, "get_reranker", lambda s: reranker)
    thread = warmup.start_warmup(Settings(_env_file=None, warmup_models=True))
    assert thread is not None and thread.daemon
    thread.join(timeout=5)
    assert len(embedder.document_calls) == 1 and len(reranker.calls) == 1


def test_building_the_app_never_loads_models(monkeypatch):
    # Unit tests create the app many times; warm-up belongs to server start (lifespan), not creation.
    called = []
    monkeypatch.setattr(warmup, "start_warmup", lambda s: called.append(s))
    from app.main import create_app

    create_app()
    assert called == []
