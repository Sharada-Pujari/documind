import { useCallback, useEffect, useState } from "react";

import { errorMessage, fetchAnalytics } from "../../api/client";
import type { Analytics } from "../../api/types";
import { DayBars, ShareBar } from "../../components/charts";
import { Banner, Card, EmptyState, formatBytes, formatNumber, INPUT_CLASS, PageTitle, SectionTitle, Spinner, StatCard, TH, timeAgo } from "../../components/ui";
import { ActivityList } from "./OverviewPage";

const WINDOWS = [7, 14, 30, 90];

export function AdminAnalyticsPage() {
  const [days, setDays] = useState(14);
  const [data, setData] = useState<Analytics | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async (window: number) => {
    setError(null);
    setData(null);
    try {
      setData(await fetchAnalytics(window));
    } catch (err) {
      setError(errorMessage(err));
    }
  }, []);

  useEffect(() => {
    void load(days);
  }, [days, load]);

  const answeredShare = data && data.questions_total > 0 ? Math.round((data.answered / data.questions_total) * 100) : null;

  return (
    <div>
      <PageTitle
        title="Analytics"
        subtitle="Computed from the activity log: only what the system actually recorded. Question text is not stored."
      />
      <div className="mb-4 flex items-center gap-2">
        <label className="text-sm text-muted" htmlFor="window">
          Time window
        </label>
        <select id="window" value={days} onChange={(e) => setDays(Number(e.target.value))} className={INPUT_CLASS}>
          {WINDOWS.map((d) => (
            <option key={d} value={d}>
              Last {d} days
            </option>
          ))}
        </select>
      </div>
      {error && <Banner tone="error">{error}</Banner>}
      {!data && !error && <Spinner label="Loading analytics..." />}
      {data && (
        <div className="space-y-5">
          {data.truncated && (
            <Banner tone="warning" title="Partial data">
              There are more events in this window than the {formatNumber(data.events_considered)} newest ones analysed. Choose a shorter window for exact numbers.
            </Banner>
          )}
          <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
            <StatCard label="Questions" value={formatNumber(data.questions_total)} icon="chat" hint={`last ${data.days} days`} />
            <StatCard label="Answered" value={formatNumber(data.answered)} icon="check" tone="good" hint={answeredShare === null ? "no questions yet" : `${answeredShare}% of questions`} />
            <StatCard
              label="Not answered"
              value={formatNumber(data.unanswered)}
              icon="stop"
              tone={data.unanswered > 0 ? "warn" : "neutral"}
              hint="no evidence in the documents"
            />
            <StatCard label="Library" value={formatBytes(data.processing.total_size_bytes)} icon="documents" hint={`${formatNumber(data.processing.total_pages)} pages`} />
          </div>

          <Card>
            <SectionTitle>Questions per day</SectionTitle>
            {data.questions_total === 0 ? (
              <EmptyState title="No questions in this window" icon="chat" />
            ) : (
              <DayBars data={data.questions_per_day} height={160} />
            )}
          </Card>

          <div className="grid gap-5 lg:grid-cols-2">
            <Card className="overflow-x-auto">
              <SectionTitle>Most cited documents</SectionTitle>
              {data.most_used_documents.length === 0 ? (
                <EmptyState title="No document has been cited yet" icon="documents" />
              ) : (
                <table className="w-full text-left text-sm">
                  <thead>
                    <tr>
                      <th className={TH}>Document</th>
                      <th className={`${TH} text-right`}>Citations</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-line">
                    {data.most_used_documents.map((d) => (
                      <tr key={d.document_id}>
                        <td className="py-2 pr-4 text-ink">{d.filename}</td>
                        <td className="py-2 text-right tabular-nums text-ink-2">{d.citations}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </Card>
            <Card className="overflow-x-auto">
              <SectionTitle>Least cited documents</SectionTitle>
              {data.least_used_documents.length === 0 ? (
                <EmptyState title="No processed documents" icon="documents" />
              ) : (
                <table className="w-full text-left text-sm">
                  <thead>
                    <tr>
                      <th className={TH}>Document</th>
                      <th className={`${TH} text-right`}>Citations</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-line">
                    {data.least_used_documents.map((d) => (
                      <tr key={d.document_id}>
                        <td className="py-2 pr-4 text-ink">{d.filename}</td>
                        <td className="py-2 text-right tabular-nums text-ink-2">{d.citations}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </Card>
          </div>

          <div className="grid gap-5 lg:grid-cols-2">
            <Card className="overflow-x-auto">
              <SectionTitle>Most active employees</SectionTitle>
              {data.most_active_employees.length === 0 ? (
                <EmptyState title="No employee has asked a question in this window" icon="users" />
              ) : (
                <table className="w-full text-left text-sm">
                  <thead>
                    <tr>
                      <th className={TH}>Employee</th>
                      <th className={`${TH} text-right`}>Questions</th>
                      <th className={`${TH} text-right`}>Last active</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-line">
                    {data.most_active_employees.map((e) => (
                      <tr key={e.id}>
                        <td className="py-2 pr-4">
                          <p className="font-medium text-ink">{e.name}</p>
                          <p className="text-xs text-muted">{e.email}</p>
                        </td>
                        <td className="py-2 pr-4 text-right tabular-nums text-ink-2">{e.questions}</td>
                        <td className="py-2 text-right text-xs text-muted">{e.last_active ? timeAgo(e.last_active) : "-"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </Card>
            <Card>
              <SectionTitle>Document processing</SectionTitle>
              <ShareBar
                parts={[
                  { label: "Ready", value: data.processing.ready, className: "bg-emerald-400" },
                  { label: "In progress", value: data.processing.in_progress, className: "bg-sky-400" },
                  { label: "Failed", value: data.processing.failed, className: "bg-rose-400" },
                ]}
              />
              <p className="mt-4 text-sm text-ink-2">
                Average chunks per processed document:{" "}
                <strong className="text-ink">{data.processing.avg_chunks_per_document ?? "n/a"}</strong>
              </p>
            </Card>
          </div>

          <Card>
            <SectionTitle>Recent activity</SectionTitle>
            <ActivityList items={data.recent_activity} />
          </Card>
        </div>
      )}
    </div>
  );
}
