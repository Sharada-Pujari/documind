"""End-to-end smoke test against a *running* backend (real PostgreSQL, real files).

Registers a throw-away user, uploads the sample documents, waits for background processing,
prints how each was chunked, then checks duplicate detection, per-user isolation and deletion.

Run (backend must be up):  python -m scripts.smoke_test [http://127.0.0.1:8000]
"""

from __future__ import annotations

import sys
import time
import uuid
from pathlib import Path

import httpx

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
    for _ in range(60):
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

    dup = client.post("/documents/upload", headers=me, files=[("files", ("copy.pdf", (SAMPLES / NAMES[1]).read_bytes()))])
    check("duplicate content detected", dup.json()["results"][0]["outcome"] == "duplicate")

    check("other user sees no documents", client.get("/documents", headers=other).json()["total"] == 0)
    check("other user gets 404 for my document", client.get(f"/documents/{pdf_id}", headers=other).status_code == 404)
    check("other user cannot delete it", client.delete(f"/documents/{pdf_id}", headers=other).status_code == 404)
    check("anonymous request gets 401", client.get("/documents").status_code == 401)

    check("owner can delete (204)", client.delete(f"/documents/{pdf_id}", headers=me).status_code == 204)
    check("deleted document is gone (404)", client.get(f"/documents/{pdf_id}", headers=me).status_code == 404)

    for doc_id in ids.values():  # tidy up the throw-away user's data
        client.delete(f"/documents/{doc_id}", headers=me)

    print("\nSMOKE TEST", "FAILED" if failures else "PASSED")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"))
