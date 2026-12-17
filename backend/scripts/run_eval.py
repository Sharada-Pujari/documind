"""Run the evaluation against a *running* backend and print the measured numbers.

Creates a throw-away user, uploads the four sample documents (``sample_docs/``), starts an evaluation run through
the API, waits for it and prints retrieval, context and evidence-gate metrics (and, with ``--generation``,
the model-judged ones). Every figure comes from the API response: this script computes nothing itself.

    python -m scripts.run_eval [--url http://127.0.0.1:8000] [--generation] [--files distinct|all] [--json out.json]

``--files distinct`` uploads one copy of each policy (2023 PDF, 2024 DOCX), ``all`` uploads all four sample files.
The four files contain near-duplicates (the same text as PDF/TXT/DOCX), which makes retrieval look easier: report
which one you used.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from pathlib import Path

import httpx

SAMPLES = Path(__file__).resolve().parents[2] / "sample_docs"
FILES = {
    "all": ["hr_leave_policy_2023.pdf", "hr_leave_policy_2024.pdf", "hr_leave_policy_2024.docx", "hr_leave_policy_2023.txt"],
    "distinct": ["hr_leave_policy_2023.pdf", "hr_leave_policy_2024.docx"],
}
PASSWORD = "a-long-eval-run-password"


def pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.3f}"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--generation", action="store_true", help="also judge faithfulness / answer relevancy (needs a real model)")
    parser.add_argument("--files", choices=sorted(FILES), default="all")
    parser.add_argument("--top-k", type=int, default=None)
    parser.add_argument("--json", type=Path, default=None, help="write the full run (with per-question detail) here")
    args = parser.parse_args()

    client = httpx.Client(base_url=f"{args.url}/api", timeout=120)
    email = f"eval-{uuid.uuid4().hex[:8]}@example.com"
    client.post("/auth/register", json={"email": email, "password": PASSWORD}).raise_for_status()
    token = client.post("/auth/login", data={"username": email, "password": PASSWORD}).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    names = FILES[args.files]
    files = [("files", (n, (SAMPLES / n).read_bytes())) for n in names]
    client.post("/documents/upload", headers=headers, files=files).raise_for_status()
    for _ in range(360):
        docs = client.get("/documents", headers=headers).json()["items"]
        if all(d["status"] in ("ready", "failed") for d in docs):
            break
        time.sleep(0.5)
    if any(d["status"] != "ready" for d in docs):
        print("document processing failed:", [(d["filename"], d["status"], d["error_message"]) for d in docs])
        return 1

    body: dict = {"include_generation": args.generation}
    if args.top_k:
        body["top_k"] = args.top_k
    run = client.post("/evaluation/runs", headers=headers, json=body)
    run.raise_for_status()
    run_id = run.json()["id"]
    for _ in range(1800):
        run = client.get(f"/evaluation/runs/{run_id}", headers=headers).json()
        if run["status"] in ("completed", "failed"):
            break
        time.sleep(1)
    if run["status"] != "completed":
        print("run did not complete:", run["status"], run.get("error_message"))
        return 1
    if args.json:
        args.json.write_text(json.dumps(run, indent=2), encoding="utf-8")

    s, m, cfg = run["summary"], run["metrics"], run["config"]
    print(f"\nFiles: {', '.join(names)}  ({s['chunks']} chunks)")
    print(f"Dataset: {s['dataset']}  scored {s['questions_scored']}/{s['questions_total']}  "
          f"(answerable {s['answerable']}, unanswerable {s['unanswerable']}, skipped {len(s['skipped'])})")
    print(f"Config: top_k={cfg['top_k']} gate={cfg['min_rerank_score']} embedder={cfg['embedding_model']} reranker={cfg['reranker_model']}\n")

    print(f"{'retrieval mode':46} {'P@1':>6} {'P@3':>6} {'P@5':>6} {'R@1':>6} {'R@3':>6} {'R@5':>6} {'MRR':>6} {'ms':>7}")
    for mode, row in m["retrieval"].items():
        if "not_computed" in row:
            print(f"{row['label']:46} not computed: {row['not_computed']}")
            continue
        print(f"{row['label']:46} {pct(row['precision@1']):>6} {pct(row['precision@3']):>6} {pct(row['precision@5']):>6} "
              f"{pct(row['recall@1']):>6} {pct(row['recall@3']):>6} {pct(row['recall@5']):>6} {pct(row['mrr']):>6} "
              f"{row['mean_latency_ms']:>7.1f}")

    c = m["context"]
    print(f"\nContext (top {c['top_k']} reranked chunks, {c['n_questions']} answerable questions): "
          f"precision {pct(c['precision'])}  recall {pct(c['recall'])}")

    g = m["gate"]
    print(f"\nEvidence gate at {g['threshold']}: refusal precision {pct(g['refusal_precision'])}  recall {pct(g['refusal_recall'])}  "
          f"false-refusal rate {pct(g['false_refusal_rate'])}")
    print(f"  true refusals {g['true_refusals']}  missed {g['missed_refusals']}  false refusals {g['false_refusals']}  "
          f"true answers {g['true_answers']}")
    print(f"  lowest answerable score {g['lowest_answerable_score']}  highest unanswerable score {g['highest_unanswerable_score']}"
          f"  margin {g.get('margin')}")

    gen = m["generation"]
    if gen["status"] == "computed":
        print(f"\nGeneration ({gen['provider']}/{gen['model']}): faithfulness {pct(gen['faithfulness'])} (n={gen['faithfulness_n']}, "
              f"judge failures {gen['faithfulness_judge_failures']}), answer relevancy {pct(gen['answer_relevancy'])} "
              f"(n={gen['answer_relevancy_n']})")
        print(f"  answered {gen['answerable_answered']}/{gen['answerable_total']} answerable, "
              f"refused {gen['unanswerable_refused']}/{gen['unanswerable_total']} unanswerable")
    else:
        print(f"\nGeneration metrics NOT COMPUTED: {gen['reason']}")
    for note in run["notes"] or []:
        print("NOTE:", note)
    if s["skipped"]:
        print("Skipped questions:", s["skipped"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
