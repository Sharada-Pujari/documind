import { useEffect, useState } from "react";

import { fetchReadiness } from "../api/client";
import type { Readiness } from "../api/types";

function Dot({ ok, label }: { ok: boolean; label: string }) {
  return (
    <span className="inline-flex items-center gap-1.5 text-xs text-muted" title={`${label}: ${ok ? "connected" : "unavailable"}`}>
      <span
        className={`h-2 w-2 rounded-full ${ok ? "bg-emerald-400 shadow-[0_0_8px] shadow-emerald-400/70" : "bg-rose-400"}`}
        aria-hidden
      />
      {label}
    </span>
  );
}

/** Small readiness indicator for the header: tells you at a glance whether the backend's stores are up. */
export function StatusBar() {
  const [state, setState] = useState<Readiness | "down" | null>(null);

  useEffect(() => {
    let cancelled = false;
    const check = () =>
      fetchReadiness()
        .then((r) => !cancelled && setState(r))
        .catch(() => !cancelled && setState("down"));
    void check();
    const timer = window.setInterval(check, 30_000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, []);

  if (state === null) return null;
  if (state === "down") return <Dot ok={false} label="API" />;
  return (
    <span className="flex flex-col gap-1" aria-label="System status">
      <Dot ok label="API" />
      <Dot ok={state.postgres.ok} label="Postgres" />
      <Dot ok={state.qdrant.ok} label="Qdrant" />
    </span>
  );
}
