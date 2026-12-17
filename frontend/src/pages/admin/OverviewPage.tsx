import { useCallback, useEffect, useState } from "react";

import { errorMessage, fetchAnalytics, fetchDashboard } from "../../api/client";
import type { Analytics, Dashboard } from "../../api/types";
import { DayBars, ShareBar } from "../../components/charts";
import { Banner, Button, Card, EmptyState, formatNumber, PageTitle, SectionTitle, Spinner, StatCard, timeAgo } from "../../components/ui";
import { hrefFor } from "../../lib/routes";

export function ActivityList({ items }: { items: Dashboard["recent_activity"] }) {
  if (items.length === 0) {
    return <EmptyState title="No activity yet" icon="history">Uploads, sign-ins and questions will appear here as they happen.</EmptyState>;
  }
  return (
    <ul className="divide-y divide-line">
      {items.map((item) => (
        <li key={item.id} className="flex items-start justify-between gap-3 py-2.5 text-sm">
          <span className="min-w-0 text-ink-2">
            <span className="break-words">{item.message}</span>
            {item.actor_role === "admin" && <span className="ml-2 rounded bg-accent/10 px-1.5 py-0.5 text-[10px] font-medium uppercase text-accent">admin</span>}
          </span>
          <time className="shrink-0 text-xs text-muted" dateTime={item.created_at} title={new Date(item.created_at).toLocaleString()}>
            {timeAgo(item.created_at)}
          </time>
        </li>
      ))}
    </ul>
  );
}

export function AdminOverviewPage() {
  const [dashboard, setDashboard] = useState<Dashboard | null>(null);
  const [analytics, setAnalytics] = useState<Analytics | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      const [d, a] = await Promise.all([fetchDashboard(), fetchAnalytics(14)]);
      setDashboard(d);
      setAnalytics(a);
    } catch (err) {
      setError(errorMessage(err));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  // Documents are processed in the background: keep the numbers fresh while any is still in progress.
  const busy = (dashboard?.documents_processing ?? 0) > 0;
  useEffect(() => {
    if (!busy) return;
    const timer = window.setInterval(() => void load(), 4000);
    return () => window.clearInterval(timer);
  }, [busy, load]);

  return (
    <div>
      <PageTitle title="Overview" subtitle="What is in the knowledge base and how it is being used. Every number comes from the database." />
      {error && (
        <div className="mb-4">
          <Banner tone="error" title="The dashboard could not be loaded">
            {error}{" "}
            <Button variant="secondary" className="ml-2 !px-2 !py-0.5 text-xs" onClick={() => void load()}>
              Retry
            </Button>
          </Banner>
        </div>
      )}
      {!dashboard && !error && <Spinner label="Loading dashboard..." />}
      {dashboard && (
        <div className="space-y-5">
          <div className="grid grid-cols-2 gap-4 lg:grid-cols-3 2xl:grid-cols-6">
            <StatCard label="Documents" value={formatNumber(dashboard.documents_total)} icon="documents" hint={`${dashboard.documents_processing} processing`} />
            <StatCard label="Processed" value={formatNumber(dashboard.documents_ready)} icon="check" tone="good" hint="ready to answer from" />
            <StatCard
              label="Failed"
              value={formatNumber(dashboard.documents_failed)}
              icon="stop"
              tone={dashboard.documents_failed > 0 ? "bad" : "neutral"}
              hint={dashboard.documents_failed > 0 ? "need attention" : "none"}
            />
            <StatCard label="Chunks" value={formatNumber(dashboard.chunks_total)} icon="file" hint="searchable passages" />
            <StatCard label="Employees" value={formatNumber(dashboard.employees_total)} icon="users" hint={`${dashboard.employees_active} active`} />
            <StatCard label="Employee questions" value={formatNumber(dashboard.questions_total)} icon="chat" hint={`${dashboard.questions_last_7_days} in the last 7 days`} />
          </div>

          <div className="grid gap-5 xl:grid-cols-3">
            <Card className="xl:col-span-2">
              <SectionTitle action={<a href={hrefFor("/admin/analytics")} className="text-xs font-medium text-accent hover:underline">Full analytics</a>}>
                Questions per day (last 14 days)
              </SectionTitle>
              {analytics && analytics.questions_total === 0 ? (
                <EmptyState title="No employee questions yet" icon="chat">
                  The chart fills in as employees use the AI Document Chat.
                </EmptyState>
              ) : (
                analytics && <DayBars data={analytics.questions_per_day} />
              )}
            </Card>
            <Card>
              <SectionTitle>Document status</SectionTitle>
              <ShareBar
                parts={[
                  { label: "Ready", value: dashboard.documents_ready, className: "bg-emerald-400" },
                  { label: "Processing", value: dashboard.documents_processing, className: "bg-sky-400" },
                  { label: "Failed", value: dashboard.documents_failed, className: "bg-rose-400" },
                ]}
              />
              <div className="mt-5 flex flex-wrap gap-2">
                <a
                  href={hrefFor("/admin/documents")}
                  className="inline-flex items-center rounded-lg border border-line-strong bg-panel-2 px-3 py-1.5 text-sm font-medium text-ink-2 hover:border-accent/50 hover:text-ink"
                >
                  Manage documents
                </a>
                <a
                  href={hrefFor("/admin/employees")}
                  className="inline-flex items-center rounded-lg border border-line-strong bg-panel-2 px-3 py-1.5 text-sm font-medium text-ink-2 hover:border-accent/50 hover:text-ink"
                >
                  Manage employees
                </a>
              </div>
            </Card>
          </div>

          <Card>
            <SectionTitle>Recent activity</SectionTitle>
            <ActivityList items={dashboard.recent_activity} />
            <p className="mt-2 text-xs text-muted">Question text is never recorded here, only that a question was asked.</p>
          </Card>
        </div>
      )}
    </div>
  );
}
