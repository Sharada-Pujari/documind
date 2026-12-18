from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.config import PLACEHOLDER_SECRET, Settings


def make(**overrides) -> Settings:
    # _env_file=None isolates tests from any developer .env on disk.
    return Settings(_env_file=None, **overrides)


def test_defaults_match_documented_values():
    s = make()
    assert s.chunk_size == 800
    assert s.chunk_overlap == 120
    assert s.embedding_model == "BAAI/bge-small-en-v1.5"
    assert s.reranker_model == "cross-encoder/ms-marco-MiniLM-L-6-v2"
    assert s.allowed_extensions == ["pdf", "docx", "txt"]


def test_overlap_must_be_smaller_than_chunk_size():
    with pytest.raises(ValidationError):
        make(chunk_size=200, chunk_overlap=200)


def test_production_rejects_placeholder_secret():
    with pytest.raises(ValidationError):
        make(app_env="production", app_secret_key=PLACEHOLDER_SECRET)


def test_production_rejects_short_secret():
    with pytest.raises(ValidationError):
        make(app_env="production", app_secret_key="short")


def test_production_accepts_strong_secret():
    s = make(app_env="production", app_secret_key="x" * 48)
    assert s.app_env == "production"


def test_csv_env_values_are_parsed(monkeypatch):
    monkeypatch.setenv("ALLOWED_EXTENSIONS", ".PDF, docx")
    monkeypatch.setenv("CORS_ORIGINS", "http://a.test,http://b.test")
    s = make()
    assert s.allowed_extensions == ["pdf", "docx"]
    assert s.cors_origins == ["http://a.test", "http://b.test"]


def test_json_list_env_values_are_parsed(monkeypatch):
    monkeypatch.setenv("CORS_ORIGINS", '["http://a.test"]')
    assert make().cors_origins == ["http://a.test"]


def test_empty_api_keys_become_none(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "")
    monkeypatch.setenv("QDRANT_API_KEY", "  ")
    s = make()
    assert s.llm_api_key is None
    assert s.qdrant_api_key is None


def test_empty_static_dir_means_not_set(monkeypatch):
    monkeypatch.setenv("STATIC_DIR", "")
    assert make().static_dir is None


def test_secrets_are_masked_in_repr():
    s = make(llm_api_key="super-secret-value")
    assert "super-secret-value" not in repr(s)
    assert s.llm_api_key.get_secret_value() == "super-secret-value"


def test_max_upload_bytes():
    assert make(max_upload_mb=2).max_upload_bytes == 2 * 1024 * 1024


def test_settings_fields_are_declared_once():
    # Pydantic silently accepts a field declared twice; guard against copy/paste slips.
    import ast
    import inspect

    import app.core.config as cfg

    tree = ast.parse(inspect.getsource(cfg))
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Settings")
    names = [n.target.id for n in cls.body if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name)]
    assert len(names) == len(set(names)), sorted({n for n in names if names.count(n) > 1})


@pytest.mark.parametrize("configured", [
    "Represent this sentence for searching relevant passages:",
    "Represent this sentence for searching relevant passages: ",
])
def test_query_instruction_is_joined_with_exactly_one_space(configured):
    from app.services.embedding_service import SentenceTransformerEmbedder

    emb = SentenceTransformerEmbedder("any-model", 384, query_instruction=configured)
    assert emb._query_instruction == "Represent this sentence for searching relevant passages: "
    assert SentenceTransformerEmbedder("any-model", 384, query_instruction="  ")._query_instruction == ""
