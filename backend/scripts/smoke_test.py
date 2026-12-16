"""End-to-end smoke test against a *running* backend (real PostgreSQL, real files).

Registers a throw-away user, uploads the sample documents, waits for background processing,
prints how each was chunked, verifies the vectors in the real Qdrant (counts, semantic search,
owner isolation), then checks duplicate detection, per-user isolation and deletion.

It needs the same .env as the backend (it talks to Qdrant and loads the embedding model itself).

Run (backend must be up):  python -m scripts.smoke_test [http://127.0.0.1:8000]
"""

from __future__ import annotations

import sys
import time
import uuid
from pathlib import Path

import httpx

from app.services.embedding_service import get_embedder
from app.services.vector_store_service import get_vector_store

SAMPLES = Path(__file__).resolve().parents[2] / "sample_docs"
NAMES = ["hr_leave_policy_2023.pdf", "hr_leave_policy_2024.pdf", "hr_leave_policy_2024.docx", "hr_leave_policy_2023.txt"]
PASSWORD = "a-long-smoke-test-password"


def login(client: httpx.Client) -> dict[str, str]:
    email = f"smoke-{uuid.uuid4().hex[:8]}@example.com"
    client.post("/auth/register", json={"email": email, "password": PASSWORD}).raise_for_status()
    token = client.post("/auth/login", data={"username": email, "password": PASSWORD}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def main(base: str) -> int:
    failures: list[str] = []

    def check(label: str, ok: bool) -> None:
        print(f"  [{'PASS' if ok else 'FAIL'}] {label}")
        if not ok:
            failures.append(label)

    client = httpx.Client(base_url=f"{base}/api", timeout=60)
    me = login(client)
    other = login(client)

    print("Uploading sample documents...")
    files = [("files", (n, (SAMPLES / n).read_bytes())) for n in NAMES]
    res = client.post("/documents/upload", headers=me, files=files)
    check("upload returns 202", res.status_code == 202)
    results = res.json()["results"]
    check("all four files accepted", [r["outcome"] for r in results] == ["accepted"] * 4)
    ids = {r["filename"]: r["document"]["id"] for r in results}

    print("Waiting for background processing...")
    docs = []
    for _ in range(360):  # up to ~3 min: the first run also loads the embedding model
        docs = client.get("/documents", headers=me).json()["items"]
        if all(d["status"] in ("ready", "failed") for d in docs):
            break
        time.sleep(0.5)
    for d in sorted(docs, key=lambda d: d["filename"]):
        print(f"    {d['filename']:28} {d['status']:6} pages={d['page_count']} chunks={d['chunk_count']} pages={d['page_basis']}")
    check("every document reached 'ready'", all(d["status"] == "ready" for d in docs))

    pdf_id = ids["hr_leave_policy_2024.pdf"]
    chunks = client.get(f"/documents/{pdf_id}/chunks", headers=me).json()["items"]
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
    my_id = uuid.UUID(client.get("/auth/me", headers=me).json()["id"])
    other_id = uuid.UUID(client.get("/auth/me", headers=other).json()["id"])
    expected = sum(d["chunk_count"] for d in docs)
    check(f"Qdrant holds one vector per chunk ({expected})", store.count(my_id) == expected)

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
    check("other user's search finds nothing of mine", store.search(query, other_id, limit=5) == [])
    check("selecting no documents returns nothing", store.search(query, my_id, limit=5, document_ids=[]) == [])

    # ---- Phase 4: the search endpoint, semantic vs keyword, on the live stack
    print("Searching through POST /api/search...")

    def run_search(headers, query, mode, **extra):
        return client.post("/search", headers=headers, json={"query": query, "mode": mode, **extra})

    def show(query: str) -> dict[str, list[dict]]:
        found = {}
        for mode in ("semantic", "keyword"):
            body = run_search(me, query, mode, top_k=3).json()
            found[mode] = body["results"]
            print(f"    [{mode:8}] {query!r} ({body['retrieval']['took_ms']} ms: {body['retrieval']['timings']})")
            for r in body["results"]:
                print(f"        #{r['rank']} {r['score']:7.3f}  {r['document_name']} p.{r['page_start']}-{r['page_end']}  {r['text'][:50]!r}")
            if not body["results"]:
                print("        (no results)")
        return found

    synonym = show("How many vacation days do employees get?")
    check("keyword search has nothing for a synonym ('vacation' is not in any document)", run_search(me, "vacation", "keyword").json()["results"] == [])
    # Capability check, scoped to one document: embeddings bridge "vacation" -> "annual leave".
    one_doc = run_search(me, "How many vacation days do employees get?", "semantic", top_k=2, document_ids=[pdf_id]).json()["results"]
    check("semantic search answers the synonym question (within one document, top-2)", any("24 days" in r["text"] for r in one_doc))
    # Honest diagnostics across the whole library: near-duplicate files (2023/2024, pdf/docx) can fill
    # the top-K with copies of one chunk and push the answer down. Rerank/dedup in Phase 5 address this.
    everything = run_search(me, "How many vacation days do employees get?", "semantic", top_k=12).json()["results"]
    answer_ranks = [r["rank"] for r in everything if "24 days" in r["text"] and r["document_name"].startswith("hr_leave_policy_2024")]
    print(f"    (info) answer chunk of the 2024 files ranks {answer_ranks} of 12 across all four documents")
    exact = show("26 weeks maternity")
    check("keyword search pins the exact number", "26 weeks" in exact["keyword"][0]["text"])
    show("sick leave medical certificate")
    check("semantic results are only my documents", {r["document_id"] for r in synonym["semantic"]} <= set(ids.values()))
    check("search filter by one document works", {r["document_id"] for r in run_search(me, "annual leave", "keyword", document_ids=[pdf_id]).json()["results"]} == {pdf_id})
    for mode in ("semantic", "keyword"):
        check(f"other user finds nothing ({mode})", run_search(other, "annual leave", mode).json()["results"] == [])
        check(f"foreign document id in a filter is 404 ({mode})", run_search(other, "annual leave", mode, document_ids=[pdf_id]).status_code == 404)
    check("search without a token is 401", client.post("/search", json={"query": "leave"}).status_code == 401)

    dup = client.post("/documents/upload", headers=me, files=[("files", ("copy.pdf", (SAMPLES / NAMES[1]).read_bytes()))])
    check("duplicate content detected", dup.json()["results"][0]["outcome"] == "duplicate")

    check("other user sees no documents", client.get("/documents", headers=other).json()["total"] == 0)
    check("other user gets 404 for my document", client.get(f"/documents/{pdf_id}", headers=other).status_code == 404)
    check("other user cannot delete it", client.delete(f"/documents/{pdf_id}", headers=other).status_code == 404)
    check("anonymous request gets 401", client.get("/documents").status_code == 401)

    check("owner can delete (204)", client.delete(f"/documents/{pdf_id}", headers=me).status_code == 204)
    check("deleting removed that document's vectors", store.count(my_id, pdf_uuid) == 0)
    pdf_chunks = next(d["chunk_count"] for d in docs if d["id"] == pdf_id)
    check("other documents' vectors are untouched", store.count(my_id) == expected - pdf_chunks)
    check("deleted document is gone (404)", client.get(f"/documents/{pdf_id}", headers=me).status_code == 404)

    for doc_id in ids.values():  # tidy up the throw-away user's data (also removes their vectors)
        client.delete(f"/documents/{doc_id}", headers=me)
    check("cleanup left no vectors behind", store.count(my_id) == 0)

    print("\nSMOKE TEST", "FAILED" if failures else "PASSED")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"))
