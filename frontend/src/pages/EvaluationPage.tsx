import { useCallback, useEffect, useState } from "react";

import { errorMessage, getEvaluation, listEvaluations, startEvaluation } from "../api/client";
import type { EvaluationQuestionResult, EvaluationRun, GateMetrics, RetrievalModeMetrics } from "../api/types";
import { Badge, Banner, Button, Card, PageTitle, Spinner, formatDate } from "../components/ui";

const ACTIVE = new Set(["pending", "running"]);

function num(value: number | null | undefined, digits = 3): string {
  return value === null || value === undefined ? "n/a" : value.toFixed(digits);
}

/** A bar for a 0..1 metric. The number is always printed next to it: the bar is only a visual cue. */
function Bar({ value }: { value: number | null | undefined }) {
  const pct = value === null || value === undefined ? 0 : Math.max(0, Math.min(1, value)) * 100;
  return (
    <div className="flex items-center gap-2">
      <div className="h-2 w-20 overflow-hidden rounded bg-slate-100" aria-hidden>
        <div className="h-full bg-indigo-500" style={{ width: `${pct}%` }} />
      </div>
      <span className="tabular-nums">{num(value)}</span>
    </div>
  );
}

const MODE_ORDER = ["keyword", "semantic", "hybrid", "hybrid_rerank"];

function RetrievalTable({ retrieval }: { retrieval: Record<string, RetrievalModeMetrics> }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-sm">
        <thead className="text-xs uppercase tracking-wide text-slate-500">
          <tr>
            <th className="py-2 pr-4">Retrieval mode</th>
            <th className="pr-4">Precision@3</th>
            <th className="pr-4">Recall@1</th>
            <th className="pr-4">Recall@3</th>
            <th className="pr-4">Recall@5</th>
            <th className="pr-4">MRR</th>
            <th>Latency</th>
          </tr>
        </thead>
        <tbody>
          {MODE_ORDER.filter((m) => m in retrieval).map((mode) => {
            const row = retrieval[mode];
            const production = mode === "hybrid_rerank";
            if (row.not_computed) {
              return (
                <tr key={mode} className="border-t border-slate-100">
                  <td className="py-2 pr-4 font-medium">{row.label}</td>
                  <td colSpan={6} className="text-amber-800">
                    Not computed: {row.not_computed}
                  </td>
                </tr>
              );
            }
            return (
              <tr key={mode} className={`border-t border-slate-100 ${production ? "bg-indigo-50/40" : ""}`}>
                <td className="py-2 pr-4 font-medium">{row.label}</td>
                <td className="pr-4"><Bar value={row["precision@3"]} /></td>
                <td className="pr-4"><Bar value={row["recall@1"]} /></td>
                <td className="pr-4"><Bar value={row["recall@3"]} /></td>
                <td className="pr-4"><Bar value={row["recall@5"]} /></td>
                <td className="pr-4"><Bar value={row.mrr} /></td>
                <td className="tabular-nums">{num(row.mean_latency_ms, 0)} ms</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function GateCard({ gate }: { gate: GateMetrics }) {
  return (
    <div className="space-y-3 text-sm">
      <p className="text-slate-600">
        The gate refuses a question, without calling the model, when the best reranker score is below{" "}
        <strong>{gate.threshold}</strong>. Here a refusal is the correct outcome for an unanswerable question.
      </p>
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <Stat label="Refusal precision" value={num(gate.refusal_precision)} hint="of refusals, how many were deserved" />
        <Stat label="Refusal recall" value={num(gate.refusal_recall)} hint="of unanswerable, how many were refused" />
        <Stat label="False-refusal rate" value={num(gate.false_refusal_rate)} hint="answerable questions wrongly refused" />
        <Stat
          label="Score margin"
          value={gate.margin === undefined ? "n/a" : num(gate.margin, 2)}
          hint={`lowest answerable ${num(gate.lowest_answerable_score, 2)} vs highest unanswerable ${num(gate.highest_unanswerable_score, 2)}`}
        />
      </div>
      <p className="text-slate-600">
        Refused correctly {gate.true_refusals}, missed {gate.missed_refusals} (these would reach the model), refused wrongly{" "}
        {gate.false_refusals}, answered correctly {gate.true_answers}.
      </p>
      <details>
        <summary className="cursor-pointer font-medium text-indigo-700">What if the threshold were different?</summary>
        <table className="mt-2 w-full text-left text-xs">
          <thead className="uppercase tracking-wide text-slate-500">
            <tr>
              <th className="py-1">Threshold</th>
              <th>Refusal precision</th>
              <th>Refusal recall</th>
              <th>False-refusal rate</th>
            </tr>
          </thead>
          <tbody>
            {gate.sweep.map((row) => (
              <tr
                key={row.threshold}
                className={`border-t border-slate-100 tabular-nums ${row.threshold === gate.threshold ? "bg-indigo-50 font-semibold" : ""}`}
              >
                <td className="py-1">{row.threshold}{row.threshold === gate.threshold ? " (current)" : ""}</td>
                <td>{num(row.refusal_precision, 2)}</td>
                <td>{num(row.refusal_recall, 2)}</td>
                <td>{num(row.false_refusal_rate, 2)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </div>
  );
}

function Stat({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="rounded-lg border border-slate-200 p-3">
      <p className="text-xs uppercase tracking-wide text-slate-500">{label}</p>
      <p className="text-xl font-semibold tabular-nums">{value}</p>
      {hint && <p className="mt-0.5 text-xs text-slate-500">{hint}</p>}
    </div>
  );
}

function QuestionRow({ q }: { q: EvaluationQuestionResult }) {
  const production = q.modes.hybrid_rerank;
  return (
    <details className="border-t border-slate-100 py-2 text-sm">
      <summary className="flex cursor-pointer flex-wrap items-center gap-2">
        <span className="min-w-0 flex-1">{q.question}</span>
        {q.answerable ? <Badge kind="good">answerable</Badge> : <Badge kind="warn">unanswerable</Badge>}
        <Badge kind={q.gate.refused ? "failed" : "neutral"}>{q.gate.refused ? "gate: refused" : "gate: passed"}</Badge>
        <span className="tabular-nums text-xs text-slate-500">best score {num(q.gate.best_rerank_score, 2)}</span>
      </summary>
      <div className="mt-2 space-y-2 pl-2">
        {q.answerable &&
          MODE_ORDER.filter((m) => m in q.modes).map((mode) => {
            const m = q.modes[mode];
            if (m.not_computed) return <p key={mode} className="text-xs text-amber-800">{mode}: not computed ({m.not_computed})</p>;
            return (
              <div key={mode} className="text-xs">
                <span className="font-medium">{mode}</span> (reciprocal rank {num(m.reciprocal_rank, 2)}):{" "}
                {(m.retrieved ?? []).map((r, i) => (
                  <span key={i} className={`mr-1 inline-block rounded px-1.5 py-0.5 ${r.relevant ? "bg-emerald-100 text-emerald-900" : "bg-slate-100 text-slate-600"}`}>
                    {i + 1}. {r.document.replace(/\.\w+$/, "")} p.{r.pages[0]}
                  </span>
                ))}
              </div>
            );
          })}
        {!q.answerable && production && !production.not_computed && (
          <p className="text-xs text-slate-600">No document answers this question, so retrieval cannot be scored. Only the gate decision matters.</p>
        )}
        {q.generation && (
          <p className="text-xs text-slate-700">
            {q.generation.error
              ? `Model call failed (${q.generation.error}).`
              : q.generation.answered
                ? `Answered. Faithfulness ${num(q.generation.faithfulness, 2)}, relevancy ${num(q.generation.answer_relevancy, 2)}${
                    q.generation.faithfulness_error ? ` (faithfulness not computed: ${q.generation.faithfulness_error})` : ""
                  }`
                : "The model declined to answer (insufficient evidence)."}
          </p>
        )}
      </div>
    </details>
  );
}

function RunView({ run }: { run: EvaluationRun }) {
  if (ACTIVE.has(run.status)) {
    return (
      <Card>
        <Spinner label={`Running... ${run.progress_done} of ${run.progress_total || "?"} questions`} />
      </Card>
    );
  }
  if (run.status === "failed" || !run.metrics || !run.summary) {
    return <Banner tone="error" title="This run failed">{run.error_message ?? "No details were recorded."}</Banner>;
  }
  const { metrics: m, summary: s } = run;
  const gen = m.generation;
  return (
    <div className="space-y-4">
      <Card>
        <h2 className="mb-2 text-sm font-semibold uppercase tracking-wide text-slate-500">What was measured</h2>
        <p className="text-sm text-slate-700">
          {s.questions_scored} questions ({s.answerable} answerable, {s.unanswerable} unanswerable) on {s.documents.length} documents ({s.chunks} chunks).
          Top-K {String(run.config.top_k)}, gate {String(run.config.min_rerank_score)}, embeddings {String(run.config.embedding_model)}, reranker {String(run.config.reranker_model)}.
        </p>
        {s.skipped.length > 0 && (
          <p className="mt-1 text-sm text-amber-800">
            Skipped {s.skipped.length} question(s) whose evidence is not in your documents: {s.skipped.map((x) => x.id).join(", ")}.
          </p>
        )}
        <p className="mt-1 text-xs text-slate-500">
          With only {s.answerable} answerable questions, differences of a few points are noise. Treat the numbers as a sanity check, not a benchmark.
        </p>
      </Card>

      {(run.notes ?? []).map((note) => (
        <Banner key={note} tone="warning">{note}</Banner>
      ))}

      <Card>
        <h2 className="mb-2 text-sm font-semibold uppercase tracking-wide text-slate-500">Retrieval quality (no model needed)</h2>
        <RetrievalTable retrieval={m.retrieval} />
        <p className="mt-2 text-xs text-slate-500">
          Precision@K divides by K, so a question with one correct passage can score at most 1/K at K&gt;1. Recall and MRR are the fairer comparison here.
        </p>
      </Card>

      <Card>
        <h2 className="mb-2 text-sm font-semibold uppercase tracking-wide text-slate-500">Context given to the model</h2>
        <div className="grid grid-cols-2 gap-3 sm:max-w-md">
          <Stat label="Context precision" value={num(m.context.precision)} hint="relevant passages first?" />
          <Stat label="Context recall" value={num(m.context.recall)} hint={`evidence present in the top ${m.context.top_k}`} />
        </div>
      </Card>

      <Card>
        <h2 className="mb-2 text-sm font-semibold uppercase tracking-wide text-slate-500">Evidence gate</h2>
        <GateCard gate={m.gate} />
      </Card>

      <Card>
        <h2 className="mb-2 text-sm font-semibold uppercase tracking-wide text-slate-500">Answer quality (needs a real model)</h2>
        {gen.status === "computed" ? (
          <div className="space-y-2 text-sm">
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              <Stat label="Faithfulness" value={num(gen.faithfulness)} hint={`n=${gen.faithfulness_n}, judge failures ${gen.faithfulness_judge_failures}`} />
              <Stat label="Answer relevancy" value={num(gen.answer_relevancy)} hint={`n=${gen.answer_relevancy_n}, judge failures ${gen.answer_relevancy_judge_failures}`} />
              <Stat label="Answered" value={`${gen.answerable_answered}/${gen.answerable_total}`} hint="answerable questions" />
              <Stat label="Refused" value={`${gen.unanswerable_refused}/${gen.unanswerable_total}`} hint="unanswerable questions" />
            </div>
            <p className="text-xs text-slate-500">
              Model {gen.provider}/{gen.model}. Judge: {gen.judge}.
            </p>
          </div>
        ) : (
          <Banner tone="info" title="Not computed">{gen.reason}</Banner>
        )}
      </Card>

      {run.per_question && (
        <Card>
          <h2 className="mb-2 text-sm font-semibold uppercase tracking-wide text-slate-500">Per question</h2>
          {run.per_question.map((q) => (
            <QuestionRow key={q.id} q={q} />
          ))}
        </Card>
      )}
    </div>
  );
}

export function EvaluationPage() {
  const [runs, setRuns] = useState<EvaluationRun[]>([]);
  const [selected, setSelected] = useState<EvaluationRun | null>(null);
  const [withGeneration, setWithGeneration] = useState(false);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const open = useCallback(async (id: string) => {
    try {
      setSelected(await getEvaluation(id));
    } catch (err) {
      setError(errorMessage(err));
    }
  }, []);

  const refreshList = useCallback(async () => {
    try {
      setRuns(await listEvaluations());
    } catch (err) {
      setError(errorMessage(err));
    }
  }, []);

  useEffect(() => {
    listEvaluations()
      .then((items) => {
        setRuns(items);
        if (items[0]) return open(items[0].id);
      })
      .catch((err) => setError(errorMessage(err)))
      .finally(() => setLoading(false));
  }, [open]);

  // Poll while the open run is still working.
  const activeId = selected && ACTIVE.has(selected.status) ? selected.id : null;
  useEffect(() => {
    if (!activeId) return;
    const timer = window.setInterval(() => {
      getEvaluation(activeId)
        .then((run) => {
          setSelected(run);
          if (!ACTIVE.has(run.status)) void refreshList();
        })
        .catch((err) => setError(errorMessage(err)));
    }, 1500);
    return () => window.clearInterval(timer);
  }, [activeId, refreshList]);

  const start = async () => {
    setStarting(true);
    setError(null);
    try {
      const run = await startEvaluation(withGeneration);
      setSelected(run);
      void refreshList();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setStarting(false);
    }
  };

  return (
    <div>
      <PageTitle
        title="Evaluation"
        subtitle="Measure the pipeline on your own documents with a labelled question set. Every number below comes from an actual run; metrics that cannot be computed say so."
      />
      <Card>
        <div className="flex flex-wrap items-center gap-4">
          <Button type="button" onClick={start} disabled={starting || activeId !== null}>
            Run evaluation
          </Button>
          <label className="flex items-center gap-2 text-sm text-slate-700">
            <input type="checkbox" checked={withGeneration} onChange={(e) => setWithGeneration(e.target.checked)} />
            Also generate answers and judge faithfulness / relevancy (needs a real model, uses API credits)
          </label>
          {runs.length > 0 && (
            <label className="ml-auto flex items-center gap-2 text-sm text-slate-700">
              Past runs
              <select
                className="rounded-lg border border-slate-300 px-2 py-1.5 text-sm"
                value={selected?.id ?? ""}
                onChange={(e) => void open(e.target.value)}
              >
                {runs.map((r) => (
                  <option key={r.id} value={r.id}>
                    {formatDate(r.created_at)} - {r.status}
                  </option>
                ))}
              </select>
            </label>
          )}
        </div>
        <p className="mt-2 text-xs text-slate-500">
          The bundled question set is written for the files in <code>sample_docs/</code>. Upload them on the Documents page first.
        </p>
      </Card>

      {error && (
        <div className="mt-4">
          <Banner tone="error">{error}</Banner>
        </div>
      )}
      <div className="mt-4">
        {loading ? <Spinner label="Loading..." /> : selected ? <RunView run={selected} /> : <p className="text-sm text-slate-500">No runs yet.</p>}
      </div>
    </div>
  );
}
