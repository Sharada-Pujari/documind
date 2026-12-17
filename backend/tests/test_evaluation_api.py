"""POST/GET /api/evaluation/runs and the runner behind them.

The retrieval components here are fakes, so these tests verify the *measurement machinery* (that the numbers
come from the retrieved chunks, that nothing is defaulted, that failures are reported honestly), not how good
the real retrieval is. Real numbers come from running the endpoint against the real models (see README).
"""

from __future__ import annotations

import json
import logging

import pytest

from app.api.deps import get_settings, provide_embedder, provide_llm_factory, provide_reranker
from app.evaluation import judge
from app.models.evaluation import EvaluationRun
from app.services.llm_service import LLMNotConfigured
from tests.fakes import ExplodingReranker, FakeEmbedder, FakeLLM
from app.models.user import Role
from tests.helpers import upload_text

POLICY_2023 = """Acme Corp HR Leave Policy 2023

1. Purpose and Scope
This policy describes the leave entitlements of all full-time employees of Acme Corp.

2. Annual Leave
Every full-time employee is entitled to 18 days of paid annual leave per calendar year.

3. Carry Forward
Employees may carry forward up to 5 unused annual leave days into the next year. Carried-forward days must be used by 31 March or they expire without payment.

4. Sick Leave
Employees receive 8 days of paid sick leave per year. A medical certificate is required for any absence longer than 3 consecutive days.

5. Maternity and Paternity Leave
Eligible employees receive 12 weeks of paid maternity leave. Paternity leave is 5 working days, to be taken within three months of the birth.

6. Leave Approval
The line manager must approve or decline a request within 5 working days.

7. Unpaid Leave
Unpaid leave of up to 30 days may be granted at the discretion of the department head for exceptional personal circumstances.
"""
POLICY_2024 = (
    POLICY_2023.replace("2023", "2024").replace("18 days", "24 days").replace("up to 5 unused", "up to 10 unused")
    .replace("31 March", "30 June").replace("8 days of paid sick", "12 days of paid sick")
    .replace("12 weeks", "26 weeks").replace("within 5 working days", "within 3 working days")
)
UNRELATED = "Expense claims must be filed within 30 days with receipts attached. Taxis need manager approval."


def with_settings(client, settings, **update):
    client.app.dependency_overrides[get_settings] = lambda: settings.model_copy(update=update)


def start(client, headers, **body):
    return client.post("/api/evaluation/runs", headers=headers, json=body)


def result(client, headers, run_id):
    res = client.get(f"/api/evaluation/runs/{run_id}", headers=headers)
    assert res.status_code == 200, res.text
    return res.json()


@pytest.fixture
def library(client, alice):
    upload_text(client, alice, "hr_leave_policy_2023.txt", POLICY_2023)
    upload_text(client, alice, "hr_leave_policy_2024.txt", POLICY_2024)


class TestRetrievalRun:
    def test_run_completes_and_records_what_was_measured(self, client, alice, library, settings):
        res = start(client, alice)
        assert res.status_code == 202, res.text
        run = result(client, alice, res.json()["id"])

        assert run["status"] == "completed" and run["error_message"] is None
        assert run["progress_done"] == run["progress_total"] > 0
        cfg = run["config"]
        assert cfg["top_k"] == settings.retrieval_top_k and cfg["min_rerank_score"] == settings.min_rerank_score
        assert cfg["include_generation"] is False and cfg["llm_model"] is None

        s = run["summary"]
        assert s["questions_scored"] + len(s["skipped"]) == s["questions_total"]
        assert s["answerable"] >= 1 and s["unanswerable"] >= 1
        assert {"hr_leave_policy_2023.txt", "hr_leave_policy_2024.txt"} <= set(s["documents"])
        assert all(item["reason"] == "evidence_not_in_library" for item in s["skipped"])

        retrieval = run["metrics"]["retrieval"]
        assert set(retrieval) == {"semantic", "keyword", "hybrid", "hybrid_rerank"}
        for mode, row in retrieval.items():
            assert row["n_questions"] == s["answerable"], mode
            for key in ("precision@1", "precision@3", "precision@5", "recall@1", "recall@3", "recall@5", "mrr"):
                assert 0.0 <= row[key] <= 1.0, (mode, key)
            assert row["recall@1"] <= row["recall@3"] <= row["recall@5"]
            assert row["mean_latency_ms"] >= 0

    def test_numbers_are_recomputable_from_the_recorded_retrieved_chunks(self, client, alice, library):
        run = result(client, alice, start(client, alice).json()["id"])
        checked = 0
        for q in run["per_question"]:
            if not q["answerable"]:
                assert "precision@1" not in q["modes"].get("keyword", {})
                continue
            for mode, row in q["modes"].items():
                flags = [r["relevant"] for r in row["retrieved"]]
                assert row["precision@3"] == pytest.approx(sum(flags[:3]) / 3)
                first = next((i for i, f in enumerate(flags, 1) if f), None)
                assert row["reciprocal_rank"] == (1 / first if first else 0.0)
                checked += 1
        assert checked >= 4

    def test_relevance_flags_follow_the_labelled_phrase_and_document(self, client, alice, library):
        run = result(client, alice, start(client, alice).json()["id"])
        q = next(q for q in run["per_question"] if q["id"] == "annual-2023")
        for r in q["modes"]["keyword"]["retrieved"]:
            if r["relevant"]:
                assert "2023" in r["document"]  # the 2024 file has the same words but 24 days: never relevant
        assert any(r["relevant"] for r in q["modes"]["keyword"]["retrieved"])

    def test_gate_and_context_metrics_are_computed_without_a_model(self, client, settings, alice, library, llm):
        with_settings(client, settings, min_rerank_score=2.0)
        run = result(client, alice, start(client, alice).json()["id"])
        gate = run["metrics"]["gate"]
        assert gate["threshold"] == 2.0
        assert gate["n_answerable"] == run["summary"]["answerable"]
        assert gate["n_unanswerable"] == run["summary"]["unanswerable"]
        assert gate["true_refusals"] + gate["missed_refusals"] == gate["n_unanswerable"]
        assert gate["true_answers"] + gate["false_refusals"] == gate["n_answerable"]
        assert any(row["threshold"] == 2.0 for row in gate["sweep"])  # the configured value is always in the sweep
        ctx = run["metrics"]["context"]
        assert ctx["n_questions"] > 0 and 0.0 <= ctx["precision"] <= 1.0 and 0.0 <= ctx["recall"] <= 1.0
        assert llm.calls == []  # no model needed, none called

    def test_a_stricter_threshold_never_refuses_less(self, client, settings, alice, library):
        rates = []
        for t in (-50.0, 0.5, 100.0):
            with_settings(client, settings, min_rerank_score=t)
            gate = result(client, alice, start(client, alice).json()["id"])["metrics"]["gate"]
            rates.append((gate["true_refusals"] + gate["false_refusals"]))
        assert rates == sorted(rates) and rates[-1] > rates[0]

    def test_top_k_is_respected_and_validated(self, client, alice, library):
        assert result(client, alice, start(client, alice, top_k=2).json()["id"])["config"]["top_k"] == 2
        for bad in (0, 11, -1):
            assert start(client, alice, top_k=bad).status_code == 422

    def test_generation_is_not_computed_unless_asked(self, client, alice, library):
        gen = result(client, alice, start(client, alice).json()["id"])["metrics"]["generation"]
        assert gen == {"status": "not_computed", "reason": "Not requested for this run."}

    def test_reranker_failure_is_reported_not_hidden(self, client, alice, library):
        client.app.dependency_overrides[provide_reranker] = lambda: ExplodingReranker()
        run = result(client, alice, start(client, alice).json()["id"])
        assert run["status"] == "completed"
        row = run["metrics"]["retrieval"]["hybrid_rerank"]
        assert "not_computed" in row and "precision@1" not in row  # never a made-up number
        assert run["metrics"]["gate"]["n_answerable"] == 0
        assert run["metrics"]["retrieval"]["hybrid"]["precision@1"] is not None


class TestRunPreconditions:
    def test_no_documents_fails_with_an_instruction(self, client, alice):
        run = result(client, alice, start(client, alice).json()["id"])
        assert run["status"] == "failed" and "Upload" in run["error_message"] and run["metrics"] is None

    def test_documents_unrelated_to_the_dataset_fail_instead_of_scoring_zero(self, client, alice):
        upload_text(client, alice, "expenses.txt", UNRELATED)
        run = result(client, alice, start(client, alice).json()["id"])
        assert run["status"] == "failed" and "evidence" in run["error_message"]

    def test_unknown_dataset_and_unknown_fields_are_rejected(self, client, alice):
        assert start(client, alice, dataset="../../etc/passwd").status_code == 422
        assert start(client, alice, dataset="nope").status_code == 422
        assert start(client, alice, surprise=1).status_code == 422

    def test_a_second_run_is_refused_while_one_is_active(self, client, alice, library, session_factory):
        run_id = start(client, alice).json()["id"]
        with session_factory() as db:
            row = db.get(EvaluationRun, __import__("uuid").UUID(run_id))
            row.status = "running"
            db.commit()
        assert start(client, alice).status_code == 409

    def test_a_stale_active_run_does_not_block_forever(self, client, alice, library, session_factory):
        from datetime import timedelta

        from app.utils.time import utcnow

        run_id = start(client, alice).json()["id"]
        with session_factory() as db:
            row = db.get(EvaluationRun, __import__("uuid").UUID(run_id))
            row.status, row.created_at = "running", utcnow() - timedelta(hours=2)
            db.commit()
        assert start(client, alice).status_code == 202

    def test_requires_login(self, client):
        assert client.post("/api/evaluation/runs", json={}).status_code == 401
        assert client.get("/api/evaluation/runs").status_code == 401


class TestIsolation:
    def test_employees_cannot_use_the_evaluation_api(self, client, alice, bob, library):
        run_id = start(client, alice).json()["id"]
        assert start(client, bob).status_code == 403
        assert client.get("/api/evaluation/runs", headers=bob).status_code == 403
        assert client.get(f"/api/evaluation/runs/{run_id}", headers=bob).status_code == 403

    def test_other_admins_cannot_see_or_open_a_run(self, client, alice, make_user, library):
        run_id = start(client, alice).json()["id"]
        bob = make_user("second-admin@example.com", Role.ADMIN)
        assert client.get(f"/api/evaluation/runs/{run_id}", headers=bob).status_code == 404
        assert client.get("/api/evaluation/runs", headers=bob).json()["items"] == []
        assert [r["id"] for r in client.get("/api/evaluation/runs", headers=alice).json()["items"]] == [run_id]
        missing = "00000000-0000-0000-0000-000000000000"
        assert client.get(f"/api/evaluation/runs/{missing}", headers=bob).json() == client.get(
            f"/api/evaluation/runs/{run_id}", headers=bob
        ).json()  # unknown and foreign look identical

    def test_a_run_with_an_empty_library_fails_clearly(self, client, alice):
        run = result(client, alice, start(client, alice).json()["id"])
        assert run["status"] == "failed"  # nothing has been uploaded to measure against

    def test_the_list_omits_per_question_detail(self, client, alice, library):
        start(client, alice)
        item = client.get("/api/evaluation/runs", headers=alice).json()["items"][0]
        assert "per_question" not in item and item["metrics"] is not None


class TestGenerationMetrics:
    @staticmethod
    def judge_model(answer="You get 24 days [1]."):
        def reply(system: str, user: str) -> str:
            if system == judge.CLAIMS_SYSTEM:
                return json.dumps({"claims": ["a", "b"]})
            if system == judge.VERIFY_SYSTEM:
                return json.dumps({"verdicts": [{"claim": 1, "supported": True}, {"claim": 2, "supported": False}]})
            if system.startswith("You write the questions"):
                return json.dumps({"questions": ["How many leave days do I get?"]})
            return answer

        return FakeLLM(reply)

    def test_computed_with_a_real_looking_model(self, client, settings, alice, library):
        model = self.judge_model()
        client.app.dependency_overrides[provide_llm_factory] = lambda: (lambda: model)
        with_settings(client, settings, llm_model="gemini-2.0-flash")
        run = result(client, alice, start(client, alice, include_generation=True).json()["id"])
        gen = run["metrics"]["generation"]
        assert gen["status"] == "computed" and gen["model"] == "gemini-2.0-flash"
        assert gen["faithfulness"] == 0.5 and gen["faithfulness_n"] > 0  # 1 of 2 claims supported, every time
        assert 0.0 <= gen["answer_relevancy"] <= 1.0
        assert gen["faithfulness_judge_failures"] == 0
        assert run["config"]["llm_model"] == "gemini-2.0-flash"
        answered = [q["generation"] for q in run["per_question"] if q["generation"]["answered"]]
        assert answered and all(g["claims"] == 2 and g["claims_supported"] == 1 for g in answered)

    def test_unparseable_judge_output_is_reported_as_failure_not_a_score(self, client, settings, alice, library):
        model = FakeLLM(lambda s, u: "I am not JSON" if s in (judge.CLAIMS_SYSTEM, judge.VERIFY_SYSTEM) else "An answer [1].")
        client.app.dependency_overrides[provide_llm_factory] = lambda: (lambda: model)
        run = result(client, alice, start(client, alice, include_generation=True).json()["id"])
        gen = run["metrics"]["generation"]
        assert gen["faithfulness"] is None and gen["faithfulness_n"] == 0 and gen["faithfulness_judge_failures"] > 0

    def test_refused_for_the_development_stub_and_the_model_is_never_called(self, client, settings, alice, library, llm):
        with_settings(client, settings, llm_model="stub-extractive")
        run = result(client, alice, start(client, alice, include_generation=True).json()["id"])
        gen = run["metrics"]["generation"]
        assert gen["status"] == "not_computed" and "stub" in gen["reason"]
        assert llm.calls == []
        assert run["status"] == "completed" and run["metrics"]["retrieval"]["hybrid"]["n_questions"] > 0

    def test_not_computed_without_an_api_key(self, client, alice, library):
        def factory():
            raise LLMNotConfigured("not configured")

        client.app.dependency_overrides[provide_llm_factory] = lambda: factory
        gen = result(client, alice, start(client, alice, include_generation=True).json()["id"])["metrics"]["generation"]
        assert gen["status"] == "not_computed" and "LLM_API_KEY" in gen["reason"]

    def test_a_failing_model_does_not_fail_the_whole_run(self, client, alice, library):
        from tests.fakes import FailingLLM

        model = FailingLLM()
        client.app.dependency_overrides[provide_llm_factory] = lambda: (lambda: model)
        run = result(client, alice, start(client, alice, include_generation=True).json()["id"])
        assert run["status"] == "completed"
        gen = run["metrics"]["generation"]
        assert gen["model_errors"] > 0 and gen["answerable_total"] == 0 and gen["faithfulness"] is None

    def test_end_to_end_refusal_counts(self, client, settings, alice, library):
        model = self.judge_model(answer="INSUFFICIENT_EVIDENCE")
        client.app.dependency_overrides[provide_llm_factory] = lambda: (lambda: model)
        gen = result(client, alice, start(client, alice, include_generation=True).json()["id"])["metrics"]["generation"]
        assert gen["answerable_answered"] == 0 and gen["unanswerable_refused"] == gen["unanswerable_total"] > 0


class TestFailureHandling:
    class BrokenEmbedder(FakeEmbedder):
        def embed_query(self, text: str) -> list[float]:
            raise RuntimeError("secret detail from inside the model")

    def test_unexpected_errors_fail_the_run_without_leaking_details(self, client, alice, library, caplog):
        client.app.dependency_overrides[provide_embedder] = lambda: self.BrokenEmbedder()
        with caplog.at_level(logging.DEBUG):
            body = start(client, alice)
            run = result(client, alice, body.json()["id"])
        assert run["status"] == "failed"
        assert "secret detail" not in json.dumps(run)
        assert "secret detail" not in caplog.text

    def test_logs_carry_no_question_or_document_text(self, client, alice, library, caplog):
        with caplog.at_level(logging.DEBUG):
            result(client, alice, start(client, alice).json()["id"])
        assert "sabbatical" not in caplog.text and "18 days" not in caplog.text
