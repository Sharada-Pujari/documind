"""POST /api/search: both retrievers, isolation, filters, validation, caching and logging."""

from __future__ import annotations

import logging
import uuid

import pytest

from app.api.deps import provide_vector_store
from app.models.document import Chunk, Document, DocumentStatus
from app.services.ingestion_service import process_document
from app.services.vector_store_service import VectorStoreError
from tests.helpers import EXPENSE_POLICY_TEXT, LEAVE_POLICY_TEXT, grant, upload_text

MODES = ["semantic", "keyword", "hybrid"]


def search(client, headers, query, **extra):
    return client.post("/api/search", headers=headers, json={"query": query, **extra})


@pytest.fixture
def library(client, alice):
    """Alice owns a leave policy and an expense policy."""
    return {
        "leave": upload_text(client, alice, "leave.txt", LEAVE_POLICY_TEXT),
        "expense": upload_text(client, alice, "expenses.txt", EXPENSE_POLICY_TEXT),
    }


# ------------------------------------------------------------------ relevance
def test_keyword_search_finds_an_exact_number(client, alice, library):
    body = search(client, alice, "26 weeks", mode="keyword").json()
    assert body["results"][0]["document_name"] == "leave.txt"
    assert "26 weeks" in body["results"][0]["text"]
    assert body["retrieval"]["score_type"] == "bm25"


def test_keyword_search_finds_a_rare_code_inside_the_right_document(client, alice, library):
    body = search(client, alice, "EXP-4417", mode="keyword").json()
    assert [r["document_name"] for r in body["results"]] == ["expenses.txt"]  # only chunk containing the code
    assert "EXP-4417" in body["results"][0]["text"]


def test_keyword_search_matches_section_headings(client, alice, library):
    body = search(client, alice, "maternity", mode="keyword").json()
    assert body["results"] and body["results"][0]["document_name"] == "leave.txt"


def test_semantic_search_ranks_the_matching_chunk_first(client, alice, library):
    body = search(client, alice, "medical certificate for sick leave absence", mode="semantic").json()
    assert "sick leave" in body["results"][0]["text"].lower()
    assert body["retrieval"]["score_type"] == "cosine_similarity"


@pytest.mark.parametrize("mode", MODES)
def test_results_carry_citation_fields_and_ranks_are_ordered(client, alice, library, mode):
    body = search(client, alice, "leave days per year", mode=mode, top_k=10).json()
    results = body["results"]
    assert results
    assert [r["rank"] for r in results] == list(range(1, len(results) + 1))
    scores = [r["score"] for r in results]
    assert scores == sorted(scores, reverse=True)
    first = results[0]
    for field in (
        "chunk_id", "document_id", "document_name", "chunk_index", "page_start", "page_end", "text", "retriever"
    ):
        assert first[field] not in (None, ""), field
    assert first["retriever"] == mode
    assert body["retrieval"]["returned"] == len(results)
    assert body["retrieval"]["took_ms"] >= 0


@pytest.mark.parametrize("mode", MODES)
def test_top_k_limits_the_number_of_results(client, alice, library, mode):
    assert len(search(client, alice, "leave employees policy", mode=mode, top_k=1).json()["results"]) == 1


def test_keyword_search_returns_nothing_without_a_shared_word(client, alice, library):
    body = search(client, alice, "zebra giraffe", mode="keyword").json()
    assert body["results"] == []  # lexical matcher: no overlap, no result


def test_stopword_only_keyword_query_is_ok_and_empty(client, alice, library):
    res = search(client, alice, "the of and", mode="keyword")
    assert res.status_code == 200 and res.json()["results"] == []


# ------------------------------------------------------------------- security
@pytest.mark.parametrize("mode", MODES)
def test_employees_only_ever_see_chunks_of_documents_they_may_read(client, alice, bob, library, mode):
    assert search(client, alice, "annual leave", mode=mode).json()["results"]
    assert search(client, bob, "annual leave", mode=mode).json()["results"] == []  # nothing shared with bob yet

    grant(client, alice, library["leave"], visibility="company")
    upload_text(client, alice, "finance.txt", "Finance only: annual leave budget is secret-finance-token.")  # restricted
    bob_docs = {r["document_name"] for r in search(client, bob, "annual leave", mode=mode).json()["results"]}
    alice_docs = {r["document_name"] for r in search(client, alice, "annual leave", mode=mode).json()["results"]}
    assert bob_docs == {"leave.txt"}
    assert "finance.txt" in alice_docs  # the administrator reads everything
    texts = [r["text"] for r in search(client, bob, "annual leave secret-finance-token", mode=mode).json()["results"]]
    assert not any("secret-finance-token" in t for t in texts)


@pytest.mark.parametrize("mode", MODES)
def test_filtering_by_someone_elses_document_is_404_and_indistinguishable_from_unknown(
    client, alice, bob, library, mode
):
    foreign = search(client, bob, "annual leave", mode=mode, document_ids=[library["leave"]])
    unknown = search(client, bob, "annual leave", mode=mode, document_ids=[str(uuid.uuid4())])
    assert foreign.status_code == unknown.status_code == 404
    assert foreign.json() == unknown.json()


@pytest.mark.parametrize("mode", MODES)
def test_one_foreign_id_among_valid_ones_rejects_the_whole_request(client, alice, bob, library, mode):
    readable = upload_text(client, alice, "open.txt", "an open document about annual leave", visibility="company")
    assert search(client, bob, "annual leave", mode=mode, document_ids=[readable]).status_code == 200
    res = search(client, bob, "annual leave", mode=mode, document_ids=[readable, library["leave"]])
    assert res.status_code == 404


def test_authentication_is_required(client, library):
    assert client.post("/api/search", json={"query": "leave"}).status_code == 401


def test_documents_that_are_not_ready_are_not_keyword_searchable(client, alice, library, session_factory):
    with session_factory() as db:
        owner = db.get(Document, uuid.UUID(library["leave"])).owner_id
        doc = Document(
            owner_id=owner, filename="half.txt", file_type="txt", content_hash="f" * 64, size_bytes=1,
            storage_path="x", status=DocumentStatus.PROCESSING.value,
        )
        db.add(doc)
        db.flush()
        db.add(Chunk(
            document_id=doc.id, owner_id=owner, document_name="half.txt", chunk_index=0,
            text="unfinishedtoken only exists in a half processed document", page_start=1, page_end=1, extra={},
        ))
        db.commit()
    assert search(client, alice, "unfinishedtoken", mode="keyword").json()["results"] == []


# -------------------------------------------------------------------- filters
@pytest.mark.parametrize("mode", MODES)
def test_document_filter_restricts_results(client, alice, library, mode):
    body = search(client, alice, "policy employees", mode=mode, top_k=20, document_ids=[library["expense"]]).json()
    assert body["results"]
    assert {r["document_id"] for r in body["results"]} == {library["expense"]}
    assert body["retrieval"]["searched_documents"] == 1


@pytest.mark.parametrize("mode", MODES)
def test_document_filter_is_applied_before_the_top_k_cut(client, alice, library, mode):
    # "employees" appears in both documents, but "leave annual sick" only in leave.txt, so leave.txt
    # outranks the expense policy. With top_k=1 and a filter on the expense document the single
    # result must still be an expense chunk: the filter is applied before the cut, not after it.
    query = "employees leave annual sick"
    unfiltered = search(client, alice, query, mode=mode, top_k=1).json()["results"]
    assert unfiltered[0]["document_id"] == library["leave"]
    body = search(client, alice, query, mode=mode, top_k=1, document_ids=[library["expense"]]).json()
    assert [r["document_id"] for r in body["results"]] == [library["expense"]]


@pytest.mark.parametrize("mode", MODES)
def test_empty_document_selection_returns_nothing(client, alice, library, mode):
    res = search(client, alice, "annual leave", mode=mode, document_ids=[])
    assert res.status_code == 200
    assert res.json()["results"] == []


def test_duplicate_filter_ids_are_accepted(client, alice, library):
    res = search(client, alice, "annual leave", document_ids=[library["leave"], library["leave"]])
    assert res.status_code == 200 and res.json()["retrieval"]["searched_documents"] == 1


@pytest.mark.parametrize("mode", MODES)
def test_deleted_documents_disappear_from_results(client, alice, library, mode):
    assert client.delete(f"/api/admin/documents/{library['leave']}", headers=alice).status_code == 204
    names = {r["document_name"] for r in search(client, alice, "annual leave sick maternity", mode=mode).json()["results"]}
    assert "leave.txt" not in names


# ----------------------------------------------------------------- validation
@pytest.mark.parametrize(
    "payload",
    [
        {"query": ""},
        {"query": "   "},
        {"query": "ok", "mode": "telepathy"},
        {"query": "ok", "top_k": 0},
        {"query": "ok", "top_k": -3},
        {"query": "ok", "document_ids": ["not-a-uuid"]},
        {},
    ],
)
def test_invalid_requests_are_rejected_with_422(client, alice, payload):
    assert client.post("/api/search", headers=alice, json=payload).status_code == 422


def test_top_k_above_the_server_cap_is_rejected(client, alice, settings):
    res = search(client, alice, "leave", top_k=settings.max_search_top_k + 1)
    assert res.status_code == 422 and str(settings.max_search_top_k) in res.json()["detail"]


def test_overlong_query_is_rejected(client, alice, settings):
    assert search(client, alice, "a" * (settings.max_query_chars + 1)).status_code == 422
    assert search(client, alice, "a" * settings.max_query_chars).status_code == 200


# --------------------------------------------------------------------- caching
def test_bm25_index_is_built_once_and_reused(client, alice, library, keyword_searcher):
    search(client, alice, "annual leave", mode="keyword")
    search(client, alice, "sick leave", mode="keyword")
    search(client, alice, "laptop", mode="keyword", document_ids=[library["expense"]])
    assert keyword_searcher.builds == 1


def test_bm25_cache_is_invalidated_by_upload_and_delete(client, alice, library, keyword_searcher):
    search(client, alice, "annual", mode="keyword")
    assert keyword_searcher.builds == 1

    new_id = upload_text(client, alice, "new.txt", "A brand new zeppelin policy.")
    assert [r["document_name"] for r in search(client, alice, "zeppelin", mode="keyword").json()["results"]] == ["new.txt"]
    assert keyword_searcher.builds == 2

    client.delete(f"/api/admin/documents/{new_id}", headers=alice)
    assert search(client, alice, "zeppelin", mode="keyword").json()["results"] == []
    assert keyword_searcher.builds == 3


def test_bm25_cache_is_invalidated_when_a_document_is_reprocessed(
    client, alice, library, keyword_searcher, session_factory, settings, embedder, vector_store
):
    search(client, alice, "annual", mode="keyword")
    process_document(
        uuid.UUID(library["leave"]), session_factory, settings, embedder, vector_store, bump_version=True
    )
    search(client, alice, "annual", mode="keyword")
    assert keyword_searcher.builds == 2  # the document's version changed, so the cached index was stale


def test_a_restricted_document_in_the_shared_index_is_not_returned_to_employees(client, alice, bob, library):
    grant(client, alice, library["leave"], visibility="company")
    search(client, bob, "annual", mode="keyword")  # the shared keyword index is built
    upload_text(client, alice, "restricted.txt", "restricted only content")
    assert search(client, bob, "restricted only content", mode="keyword").json()["results"] == []
    assert search(client, alice, "restricted only content", mode="keyword").json()["results"]  # the index is current


# ------------------------------------------------------------------ resilience
def test_vector_store_outage_gives_503_for_semantic_but_keyword_still_works(client, alice, library):
    class Broken:
        def search(self, *a, **k):
            raise VectorStoreError("down")

    client.app.dependency_overrides[provide_vector_store] = lambda: Broken()
    semantic = search(client, alice, "annual leave", mode="semantic")
    assert semantic.status_code == 503
    assert "down" not in semantic.text  # internal detail is not echoed
    assert search(client, alice, "annual leave", mode="keyword").status_code == 200


# --------------------------------------------------------------------- logging
@pytest.mark.parametrize("mode", MODES)
def test_logs_contain_no_query_or_document_text(client, alice, library, caplog, mode):
    secret_query = "confidential-merger-codename-zephyr"
    with caplog.at_level(logging.DEBUG):
        search(client, alice, f"{secret_query} annual leave", mode=mode)
    assert secret_query not in caplog.text
    assert "24 days of paid annual leave" not in caplog.text
    assert any("search mode=" in r.getMessage() for r in caplog.records)  # but the shape is logged


def test_response_reports_per_stage_timings(client, alice, library):
    semantic = search(client, alice, "annual leave", mode="semantic").json()["retrieval"]["timings"]
    assert set(semantic) == {"embed_ms", "vector_search_ms"} and all(v >= 0 for v in semantic.values())
    keyword = search(client, alice, "annual leave", mode="keyword").json()["retrieval"]["timings"]
    assert set(keyword) == {"keyword_search_ms"}
