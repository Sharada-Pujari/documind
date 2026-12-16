import { useEffect, useState } from "react";

import { fetchHealth, fetchReadiness, type Health, type Readiness } from "./api/client";

type State =
  | { phase: "loading" }
  | { phase: "error"; message: string }
  | { phase: "done"; health: Health; readiness: Readiness };

function StatusPill({ ok, label }: { ok: boolean; label: string }) {
  return (
    <span
      className={`inline-flex items-center gap-2 rounded-full px-3 py-1 text-sm font-medium ${
        ok ? "bg-emerald-100 text-emerald-800" : "bg-rose-100 text-rose-800"
      }`}
    >
      <span className={`h-2 w-2 rounded-full ${ok ? "bg-emerald-500" : "bg-rose-500"}`} aria-hidden />
      {label}: {ok ? "connected" : "unavailable"}
    </span>
  );
}

export default function App() {
  const [state, setState] = useState<State>({ phase: "loading" });

  useEffect(() => {
    let cancelled = false;
    Promise.all([fetchHealth(), fetchReadiness()])
      .then(([health, readiness]) => !cancelled && setState({ phase: "done", health, readiness }))
      .catch(() => !cancelled && setState({ phase: "error", message: "Cannot reach the backend API." }));
    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <main className="mx-auto flex min-h-screen max-w-2xl flex-col justify-center gap-6 px-6">
      <header>
        <h1 className="text-3xl font-semibold tracking-tight">DocuMind AI</h1>
        <p className="mt-1 text-slate-600">
          Grounded, cited answers from your own documents.
        </p>
      </header>

      <section aria-live="polite" className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
        <h2 className="mb-3 text-sm font-semibold uppercase tracking-wide text-slate-500">System status</h2>
        {state.phase === "loading" && <p className="text-slate-500">Checking services...</p>}
        {state.phase === "error" && (
          <p role="alert" className="text-rose-700">
            {state.message} Start it with <code>uvicorn app.main:app --reload</code> in <code>backend/</code>.
          </p>
        )}
        {state.phase === "done" && (
          <div className="flex flex-col gap-3">
            <p className="text-slate-700">
              API <strong>{state.health.app}</strong> v{state.health.version} is {state.health.status}.
            </p>
            <div className="flex flex-wrap gap-2">
              <StatusPill ok={state.readiness.postgres.ok} label="PostgreSQL" />
              <StatusPill ok={state.readiness.qdrant.ok} label="Qdrant" />
            </div>
          </div>
        )}
      </section>
    </main>
  );
}
