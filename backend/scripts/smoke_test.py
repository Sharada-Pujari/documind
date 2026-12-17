"""End-to-end smoke test against a *running* backend (real PostgreSQL, real files).

Creates a throw-away ADMINISTRATOR (directly in the database, like ``scripts.create_admin``) and a throw-away
EMPLOYEE (through public registration), uploads the sample documents as the administrator, waits for background
processing, prints how each was chunked, verifies the vectors in the real Qdrant (counts, semantic search), then
checks duplicate detection, that an employee with no grants can reach nothing, sharing, and deletion.

It needs the same .env as the backend (it talks to Postgres and Qdrant and loads the embedding model itself) and
an otherwise EMPTY library: documents are de-duplicated across the workspace, so files that are already uploaded
would be reported as duplicates.

Run (backend must be up):  python -m scripts.smoke_test [http://127.0.0.1:8000]
"""

from __future__ import annotations

import sys
import time
import uuid
from pathlib import Path

import httpx

from app.core.workspace import WORKSPACE_ID
from app.database.postgres import get_session_factory
from app.models.user import Role
from app.services import user_service
from app.services.embedding_service import get_embedder
from app.services.vector_store_service import get_vector_store

SAMPLES = Path(__file__).resolve().parents[2] / "sample_docs"
NAMES = ["hr_leave_policy_2023.pdf", "hr_leave_policy_2024.pdf", "hr_leave_policy_2024.docx", "hr_leave_policy_2023.txt"]
PASSWORD = "a-long-smoke-test-password"


def login(client: httpx.Client, role: Role = Role.EMPLOYEE) -> dict[str, str]:
    email = f"smoke-{uuid.uuid4().hex[:8]}@example.com"
    if role is Role.ADMIN:  # there is no public way to make an administrator: go through the database
        with get_session_factory()() as db:
            user_service.create_user(db, email, PASSWORD, name="Smoke Admin", role=Role.ADMIN)
    else:
        client.post(
            "/auth/register", json={"name": "Smoke Employee", "email": email, "password": PASSWORD}
        ).raise_for_status()
    token = client.post("/auth/login", data={"username": email, "password": PASSWORD}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def main(base: str) -> int:
    failures: list[str] = []

    def check(label: str, ok: bool) -> None:
        print(f"  [{'PASS' if ok else 'FAIL'}] {label}")
        if not ok:
            failures.append(label)

    client = httpx.Client(base_url=f"{base}/api", timeout=60)
    me = login(client, Role.ADMIN)  # the administrator who uploads
    other = login(client)  # an employee who has been granted nothing

    print("Uploading sample documents...")
    files = [("files", (n, (SAMPLES / n).read_bytes())) for n in NAMES]
    res = client.post("/admin/documents/upload", headers=me, files=files)
    check("upload returns 202", res.status_code == 202)
    results = res.json()["results"]
    check("all four files accepted", [r["outcome"] for r in results] == ["accepted"] * 4)
    ids = {r["filename"]: r["document"]["id"] for r in results}

    print("Waiting for background processing...")
    docs = []
    for _ in range(360):  # up to ~3 min: the first run also loads the embedding model
        docs = client.get("/admin/documents", headers=me).json()["items"]
        if all(d["status"] in ("ready", "failed") for d in docs):
            break
        time.sleep(0.5)
    for d in sorted(docs, key=lambda d: d["filename"]):
        print(f"    {d['filename']:28} {d['status']:6} pages={d['page_count']} chunks={d['chunk_count']} pages={d['page_basis']}")
    check("every document reached 'ready'", all(d["status"] == "ready" for d in docs))

    pdf_id = ids["hr_leave_policy_2024.pdf"]
    chunks = client.get(f"/admin/documents/{pdf_id}/chunks", headers=me).json()["items"]
    print("Chunks of hr_leave_policy_2024.pdf:")
    for c in chunks:
        print(f"    #{c['chunk_index']} pages {c['page_start']}-{c['page_end']} len={len(c['text']):4} section={c['extra']['section']!r}")
    text = " ".join(c["text"] for c in chunks)
    check("PDF facts present (24 days annual leave)", "24 days" in text)
    check("running header/footer removed", "Acme Corp - HR Leave Policy" not in text and "Page 1 of" not in text)
    check("PDF has native page numbers", {c["page_start"] for c in chunks} >= {1})

    # ---- Phase 3: vectors in the real Qdrant, searched with the real embedding model
    print("Verifying vectors in Qdrant...")
    store, embedder = get_vector_store(), get_embedder()
    my_id = WORKSPACE_ID  # every document is indexed under the workspace key; access is decided per request
    expected = sum(d["chunk_count"] for d in docs)
    check(
        f"Qdrant holds one vector per chunk ({expected})",
        sum(store.count(my_id, uuid.UUID(i)) for i in ids.values()) == expected,
    )

    pdf_uuid = uuid.UUID(pdf_id)
    query = embedder.embed_query("How many vacation days do employees get each year?")
    hits = store.search(query, my_id, limit=2, document_ids=[pdf_uuid])
    for h in hits:
        print(f"    hit score={h.score:.3f} pages {h.payload['page_start']}-{h.payload['page_end']} has '24 days': {'24 days' in h.payload['text']}")
    # Dense retrieval is a *candidate generator*: the two annual-leave chunks score within ~0.01 of each
    # other, so we assert the answer is among the top candidates, not that it is rank 1. Choosing the
    # best one is the job of BM25 fusion and the cross-encoder reranker (Phases 4-5).
    check("answer chunk (24 days) is in the top-2 semantic candidates", any("24 days" in h.payload["text"] for h in hits))
    check("hit carries citation metadata", hits[0].payload["document_name"] == "hr_leave_policy_2024.pdf")
    check("selecting no documents returns nothing", store.search(query, my_id, limit=5, document_ids=[]) == [])

    # ---- Phase 4: the search endpoint, semantic vs keyword, on the live stack
    print("Searching through POST /api/search...")

    def run_search(headers, query, mode, **extra):
        return client.post("/search", headers=headers, json={"query": query, "mode": mode, **extra})

    def show(query: str) -> dict[str, list[dict]]:
        found = {}
        for mode in ("semantic", "keyword", "hybrid"):
            body = run_search(me, query, mode, top_k=3).json()
            found[mode] = body["results"]
            print(f"    [{mode:8}] {query!r} ({body['retrieval']['took_ms']} ms: {body['retrieval']['timings']})")
            for r in body["results"]:
                origin = f"  dense#{r['dense_rank']} kw#{r['keyword_rank']}" if mode == "hybrid" else ""
                print(f"        #{r['rank']} {r['score']:7.3f}  {r['document_name']} p.{r['page_start']}-{r['page_end']}  {r['text'][:40]!r}{origin}")
            if not body["results"]:
                print("        (no results)")
        return found

    synonym = show("How many vacation days do employees get?")
    check("keyword search has nothing for a synonym ('vacation' is not in any document)", run_search(me, "vacation", "keyword").json()["results"] == [])
    # Capability check, scoped to one document: embeddings bridge "vacation" -> "annual leave".
    one_doc = run_search(me, "How many vacation days do employees get?", "semantic", top_k=2, document_ids=[pdf_id]).json()["results"]
    check("semantic search answers the synonym question (within one document, top-2)", any("24 days" in r["text"] for r in one_doc))
    # Phase 5 measurement across the whole library. Near-duplicate files (2023/2024, pdf/docx) fill the
    # top-K with copies of one chunk, which pushed the answer chunk of the 2024 files down to 5th/7th
    # with semantic search alone. Where does it land with fusion and with the cross-encoder?
    question = "How many vacation days do employees get?"
    print(f"    Rank of the 2024 'annual leave: 24 days' chunk (of 12 candidates) for {question!r}:")
    best_rank = {}
    for label, mode, extra in (
        ("semantic only", "semantic", {}),
        ("keyword only", "keyword", {}),
        ("hybrid, RRF only", "hybrid", {"rerank": False}),
        ("hybrid + cross-encoder", "hybrid", {"rerank": True}),
    ):
        listed = run_search(me, question, mode, top_k=12, **extra).json()["results"]
        ranks = [r["rank"] for r in listed if "24 days" in r["text"] and r["document_name"].startswith("hr_leave_policy_2024")]
        best_rank[label] = min(ranks) if ranks else None
        print(f"      {label:24} -> ranks {ranks or 'not found'}")
    # A claim we can actually stand behind: fusing the two lists lifted the answer from 5th (semantic) into the top 3.
    check("RRF fusion lifts the answer chunk into the top 3 (semantic alone had it 5th)",
          best_rank["hybrid, RRF only"] is not None and best_rank["hybrid, RRF only"] <= 3)
    if (best_rank["hybrid + cross-encoder"] or 99) > (best_rank["hybrid, RRF only"] or 99):
        print("    (note) the cross-encoder moved the answer DOWN from rank "
              f"{best_rank['hybrid, RRF only']} to {best_rank['hybrid + cross-encoder']} on this corpus. "
              "It prefers the 'carry-forward' chunk, which repeats the words 'annual leave days'. "
              "Phase 9 evaluates this on a labelled set instead of anecdotes.")
    exact = show("26 weeks maternity")
    check("keyword search pins the exact number", "26 weeks" in exact["keyword"][0]["text"])
    show("sick leave medical certificate")
    check("semantic results are only the uploaded documents", {r["document_id"] for r in synonym["semantic"]} <= set(ids.values()))
    check("search filter by one document works", {r["document_id"] for r in run_search(me, "annual leave", "keyword", document_ids=[pdf_id]).json()["results"]} == {pdf_id})
    hyb = run_search(me, "annual leave", "hybrid", top_k=3).json()
    check("hybrid reports that the cross-encoder ran", hyb["retrieval"]["reranked"] is True and hyb["retrieval"]["score_type"] == "cross_encoder")
    check("hybrid with rerank=false is plain RRF", run_search(me, "annual leave", "hybrid", rerank=False).json()["retrieval"]["score_type"] == "rrf")
    print(f"    hybrid timings: {hyb['retrieval']['timings']}  candidates: {hyb['retrieval']['candidates']}")
    for mode in ("semantic", "keyword", "hybrid"):
        check(f"employee without grants finds nothing ({mode})", run_search(other, "annual leave", mode).json()["results"] == [])
        check(f"foreign document id in a filter is 404 ({mode})", run_search(other, "annual leave", mode, document_ids=[pdf_id]).status_code == 404)
    check("search without a token is 401", client.post("/search", json={"query": "leave"}).status_code == 401)

    # ---- Phase 6: grounded answers. No API key is assumed: the refusal path must work without one, and
    # the answer path is only checked when the server has a key (otherwise it must say so with a 503).
    print("Asking through POST /api/chat...")

    def chat(headers, question, **extra):
        return client.post("/chat", headers=headers, json={"question": question, **extra})

    refusal = chat(me, "What is the capital of France?")
    check("unrelated question is refused (200, insufficient evidence, no model call)",
          refusal.status_code == 200 and refusal.json()["sufficient_evidence"] is False
          and refusal.json()["insufficient_reason"] == "low_relevance" and refusal.json()["generation"] is None
          and refusal.json()["sources"] == [])
    print(f"    refused with top rerank score {refusal.json()['retrieval']['top_rerank_score']:.2f} "
          f"(threshold {refusal.json()['retrieval']['min_rerank_score']})")
    check("employee without grants asking about the documents gets no_evidence",
          chat(other, "How many days of annual leave do employees get?").json()["insufficient_reason"] == "no_evidence")
    check("foreign document id in a chat filter is 404", chat(other, "annual leave", document_ids=[pdf_id]).status_code == 404)
    check("chat without a token is 401", client.post("/chat", json={"question": "leave"}).status_code == 401)
    answer = chat(me, "How many days of annual leave do employees get?")
    if answer.status_code == 503:
        print(f"    (skipped) no language model configured on the server: {answer.json()['detail']}")
    else:
        check("answerable question returns 200", answer.status_code == 200)
        body = answer.json()
        print(f"    answer: {body['answer']!r}  ({body['generation']['provider']}/{body['generation']['model']}, {body['generation']['llm_ms']} ms)")
        check("answer cites at least one supplied source",
              body["sufficient_evidence"] and any(s["cited"] for s in body["sources"]))
        check("cited sources are the uploaded documents", {s["document_id"] for s in body["sources"]} <= set(ids.values()))

    # ---- Phase 7: conversations, follow-ups, streaming and comparison.
    print("Conversations, streaming and comparison...")
    conversation = client.post("/conversations", headers=me, json={}).json()
    cid = conversation["id"]
    check("other user cannot read my conversation (404)", client.get(f"/conversations/{cid}", headers=other).status_code == 404)
    check("other user cannot post into it (404)",
          client.post(f"/conversations/{cid}/messages", headers=other, json={"question": "annual leave"}).status_code == 404)
    check("comparing someone else's documents is 404",
          client.post("/compare", headers=other, json={"document_ids": [pdf_id, ids[NAMES[0]]], "topic": "annual leave"}).status_code == 404)
    first = client.post(f"/conversations/{cid}/messages", headers=me, json={"question": "How many days of annual leave do employees get?"})
    answered_turns = False
    if first.status_code == 503:
        print(f"    (skipped) no language model configured on the server: {first.json()['detail']}")
    else:
        check("conversation message answered (200)", first.status_code == 200)
        check("answer cites a source", first.json()["sufficient_evidence"] and any(s["cited"] for s in first.json()["sources"]))
        follow = client.post(f"/conversations/{cid}/messages", headers=me, json={"question": "And what about sick leave?"})
        check("follow-up is rewritten into a standalone question", follow.status_code == 200 and follow.json()["retrieval"]["standalone_question"])
        print(f"    follow-up rewritten as: {follow.json()['retrieval']['standalone_question']!r}")
        events, tokens = [], []
        with client.stream("POST", f"/conversations/{cid}/messages/stream", headers=me, json={"question": "How long is maternity leave?"}) as res:
            check("stream responds with text/event-stream", res.headers["content-type"].startswith("text/event-stream"))
            name = None
            for line in res.iter_lines():
                if line.startswith("event: "):
                    name = line[7:]
                    events.append(name)
                elif line.startswith("data: ") and name == "token":
                    tokens.append(__import__("json").loads(line[6:])["text"])
                elif line.startswith("data: ") and name == "final":
                    final = __import__("json").loads(line[6:])
        check("stream sends meta, tokens, then final", events[0] == "meta" and events[-1] == "final" and "token" in events)
        print(f"    streamed {len(tokens)} chunks; final cites {[s['id'] for s in final['sources'] if s['cited']]}")
        saved = client.get(f"/conversations/{cid}", headers=me).json()
        check("three turns (six messages) were saved in order", [m["position"] for m in saved["messages"]] == [1, 2, 3, 4, 5, 6])
        answered_turns = True
    cmp = client.post("/compare", headers=me, json={"document_ids": [ids[NAMES[0]], pdf_id], "topic": "annual leave days"})
    if cmp.status_code == 503:
        print("    (skipped) comparison needs the language model")
    else:
        check("comparison returns 200 and includes both documents", cmp.status_code == 200 and all(d["included"] for d in cmp.json()["documents"]))
        print(f"    compare: cited documents={cmp.json()['documents_cited']} answer={cmp.json()['answer'][:100]!r}")
    unrelated = client.post("/compare", headers=me, json={"document_ids": [ids[NAMES[0]], pdf_id], "topic": "quarterly cloud hosting invoices"})
    check("comparing on an unrelated topic is refused without a model call",
          unrelated.status_code == 200 and unrelated.json()["sufficient_evidence"] is False and unrelated.json()["generation"] is None)

    dup = client.post("/admin/documents/upload", headers=me, files=[("files", ("copy.pdf", (SAMPLES / NAMES[1]).read_bytes()))])
    check("duplicate content detected", dup.json()["results"][0]["outcome"] == "duplicate")

    check("employee sees no documents", client.get("/employee/documents", headers=other).json()["total"] == 0)
    check("employee gets 404 for an unshared document", client.get(f"/employee/documents/{pdf_id}", headers=other).status_code == 404)
    check("employee cannot reach the admin API (403)", client.get(f"/admin/documents/{pdf_id}", headers=other).status_code == 403)
    check("employee cannot delete it (403)", client.delete(f"/admin/documents/{pdf_id}", headers=other).status_code == 403)
    check("anonymous request gets 401", client.get("/admin/documents").status_code == 401)
    employee_id = client.get("/auth/me", headers=other).json()["id"]
    shared = client.post(
        f"/admin/documents/{pdf_id}/permissions", headers=me,
        json={"visibility": "restricted", "user_ids": [employee_id], "departments": []},
    )
    check("administrator can share one document with the employee", shared.status_code == 200)
    check("employee now sees exactly that document",
          [d["id"] for d in client.get("/employee/documents", headers=other).json()["items"]] == [pdf_id])
    shared_search = run_search(other, "annual leave", "hybrid")
    check("employee search is limited to the shared document",
          {r["document_id"] for r in shared_search.json()["results"]} <= {pdf_id})
    client.post(
        f"/admin/documents/{pdf_id}/permissions", headers=me,
        json={"visibility": "restricted", "user_ids": [], "departments": []},
    )

    check("administrator can delete (204)", client.delete(f"/admin/documents/{pdf_id}", headers=me).status_code == 204)
    check("deleting removed that document's vectors", store.count(my_id, pdf_uuid) == 0)
    if answered_turns:
        history = client.get(f"/conversations/{cid}", headers=me).json()["messages"]
        deleted = [s for m in history for s in m["sources"] if s["document_id"] == pdf_id]
        check("deleting the document scrubbed its excerpts from saved answers",
              all(s["excerpt"] == "" and s["document_deleted"] for s in deleted))
        print(f"    {len(deleted)} saved source(s) from the deleted document were scrubbed")
    check("owner can delete the conversation", client.delete(f"/conversations/{cid}", headers=me).status_code == 204)
    pdf_chunks = next(d["chunk_count"] for d in docs if d["id"] == pdf_id)
    check("other documents' vectors are untouched",
          sum(store.count(my_id, uuid.UUID(i)) for i in ids.values()) == expected - pdf_chunks)
    check("deleted document is gone (404)", client.get(f"/admin/documents/{pdf_id}", headers=me).status_code == 404)

    for doc_id in ids.values():  # tidy up the uploaded documents (also removes their vectors)
        client.delete(f"/admin/documents/{doc_id}", headers=me)
    check("cleanup left no vectors behind", sum(store.count(my_id, uuid.UUID(i)) for i in ids.values()) == 0)

    print("\nSMOKE TEST", "FAILED" if failures else "PASSED")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"))
