"""Measure the cross-encoder score of the best retrieved chunk for answerable vs unanswerable questions.

The evidence gate refuses to call the language model when the best chunk scores below
``MIN_RERANK_SCORE``. That threshold has to come from data, not intuition. This script produces the
data: it uploads the sample documents as a throw-away administrator, asks a fixed set of questions through
``POST /api/search`` (hybrid + cross-encoder; no language model or API key needed) and prints the top
score of each, then how well one threshold separates the two groups.

It is a *calibration aid on a tiny corpus*, not an evaluation: 4 near-duplicate files and ~20
hand-written questions cannot establish a production threshold. Phase 9 measures this properly.

Run (backend must be up):  python -m scripts.calibrate_gate [http://127.0.0.1:8000]
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import httpx

from app.models.user import Role
from scripts.smoke_test import NAMES, SAMPLES, login

# (question, text that the top-ranked chunk must contain for the question to count as answered)
ANSWERABLE = [
    ("How many days of annual leave do employees get?", "days of paid annual leave"),
    ("How many vacation days do employees get?", "annual leave"),
    ("How many sick leave days are there per year?", "sick leave"),
    ("When is a medical certificate required?", "medical certificate"),
    ("How long is maternity leave?", "maternity leave"),
    ("How much notice must be given before maternity leave?", "eight weeks"),
    ("How many unused days can be carried forward?", "carry forward"),
    ("By when must carried-forward days be used?", "31 March"),
    ("Who approves leave requests and how fast?", "approve"),
    ("How long is paternity leave?", "aternity"),
    ("What happens to leave of someone who joins mid-year?", "pro-rated"),
    ("How much unpaid leave can be granted?", "npaid"),
]
UNANSWERABLE = [
    "What is the capital of France?",
    "How do I sort a list in Python?",
    "What is the CEO's salary?",
    "What is the company dress code?",
    "How do I submit an expense claim?",
    "What is the password for the VPN?",
    "How much is the annual bonus?",
    "What is the pension contribution rate?",
    "Who won the football world cup in 2018?",
    "Explain how photosynthesis works.",
    "What are the office opening hours?",
    "How do I reset my laptop?",
]


def top_score(client: httpx.Client, headers: dict[str, str], question: str) -> tuple[float | None, str]:
    body = client.post(
        "/search", headers=headers, json={"query": question, "mode": "hybrid", "top_k": 5, "rerank": True}
    ).json()
    results = body["results"]
    if not results:
        return None, ""
    return max(r["score"] for r in results), results[0]["text"]


def main(base: str) -> int:
    client = httpx.Client(base_url=f"{base}/api", timeout=120)
    headers = login(client, Role.ADMIN)  # a throw-away administrator, created in the database
    ids = []
    try:
        files = [("files", (n, (SAMPLES / n).read_bytes())) for n in NAMES]
        for r in client.post("/admin/documents/upload", headers=headers, files=files).json()["results"]:
            ids.append(r["document"]["id"])
        for _ in range(360):
            docs = client.get("/admin/documents", headers=headers).json()["items"]
            if all(d["status"] in ("ready", "failed") for d in docs):
                break
            time.sleep(0.5)

        print(f"{'ANSWERABLE':<62} {'top score':>9}  top chunk contains expected text?")
        yes: list[float] = []
        for question, expected in ANSWERABLE:
            score, text = top_score(client, headers, question)
            ok = expected.lower() in text.lower()
            yes.append(score if score is not None else float("-inf"))
            print(f"  {question:<60} {score:9.2f}  {'yes' if ok else 'NO (retrieval missed)'}")
        print(f"\n{'UNANSWERABLE':<62} {'top score':>9}")
        no: list[float] = []
        for question in UNANSWERABLE:
            score, _ = top_score(client, headers, question)
            no.append(score if score is not None else float("-inf"))
            print(f"  {question:<60} {score:9.2f}")

        lowest_yes, highest_no = min(yes), max(no)
        print(f"\nlowest answerable score : {lowest_yes:7.2f}")
        print(f"highest unanswerable    : {highest_no:7.2f}")
        if lowest_yes > highest_no:
            print(f"-> separable on this set; any threshold in ({highest_no:.2f}, {lowest_yes:.2f}) splits it perfectly.")
        else:
            print("-> the groups OVERLAP: no threshold is both safe and complete on this set.")
        print(f"\n{'threshold':>10} {'answerable passed':>19} {'unanswerable refused':>22}")
        for threshold in (-11, -10, -9, -8, -7, -6, -5, -4, -3, -2, 0):
            passed = sum(s >= threshold for s in yes)
            refused = sum(s < threshold for s in no)
            print(f"{threshold:>10} {passed:>13}/{len(yes):<5} {refused:>16}/{len(no):<5}")
        print("\nPick the threshold by the cost you accept: a low one lets junk reach the model (which can still")
        print("decline, rule 2); a high one refuses answerable questions. The model's own check is the backstop.")
        return 0
    finally:
        for doc_id in ids:
            client.delete(f"/admin/documents/{doc_id}", headers=headers)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"))
