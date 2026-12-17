import { useEffect, useState } from "react";

import { fetchHealth, fetchReadiness } from "../../api/client";
import type { Health, Readiness } from "../../api/types";
import { Badge, Card, PageTitle, SectionTitle, Spinner } from "../../components/ui";
import { ProfileCards } from "../ProfilePage";

/** Account and system status. The status rows are live checks against the running API, not stored values. */
export function AdminSettingsPage() {
  const [health, setHealth] = useState<Health | null>(null);
  const [ready, setReady] = useState<Readiness | "down" | null>(null);

  useEffect(() => {
    fetchHealth().then(setHealth).catch(() => setHealth(null));
    fetchReadiness().then(setReady).catch(() => setReady("down"));
  }, []);

  const rows: [string, boolean | null][] =
    ready === null
      ? []
      : ready === "down"
        ? [["API", false]]
        : [
            ["API", true],
            ["PostgreSQL", ready.postgres.ok],
            ["Qdrant (vector store)", ready.qdrant.ok],
          ];

  return (
    <div className="space-y-6">
      <PageTitle title="Settings" subtitle="Your administrator account and the state of the system." />
      <ProfileCards />
      <Card>
        <SectionTitle>System status</SectionTitle>
        {ready === null && <Spinner label="Checking..." />}
        <ul className="divide-y divide-line text-sm">
          {rows.map(([label, ok]) => (
            <li key={label} className="flex items-center justify-between py-2">
              <span className="text-ink-2">{label}</span>
              <Badge kind={ok ? "good" : "failed"}>{ok ? "connected" : "unavailable"}</Badge>
            </li>
          ))}
        </ul>
        {health && (
          <p className="mt-3 text-xs text-muted">
            {health.app} v{health.version}
          </p>
        )}
        <p className="mt-3 text-xs text-muted">
          More administrators are created on the server with <code className="rounded bg-ink/10 px-1">python -m scripts.create_admin</code>. They
          cannot be created from this website on purpose.
        </p>
      </Card>
    </div>
  );
}
