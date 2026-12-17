import { useEffect, useState } from "react";

import { errorMessage, fetchEmployeeDashboard } from "../../api/client";
import type { EmployeeDashboard, User } from "../../api/types";
import { Banner, Card, EmptyState, formatNumber, PageTitle, SectionTitle, Spinner, StatCard, timeAgo } from "../../components/ui";
import { hrefFor } from "../../lib/routes";

export function EmployeeOverviewPage({ user }: { user: User }) {
  const [data, setData] = useState<EmployeeDashboard | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetchEmployeeDashboard()
      .then(setData)
      .catch((err) => setError(errorMessage(err)));
  }, []);

  const firstName = user.name.split(" ")[0];

  return (
    <div>
      <PageTitle
        title={`Welcome, ${firstName}`}
        subtitle={user.department ? `${user.department} · ask questions about the documents shared with you.` : "Ask questions about the documents shared with you."}
      />
      {error && <Banner tone="error">{error}</Banner>}
      {!data && !error && <Spinner label="Loading..." />}
      {data && (
        <div className="space-y-5">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
            <StatCard label="Documents you can read" value={formatNumber(data.accessible_documents)} icon="documents" hint="processed and shared with you" />
            <StatCard label="Questions asked" value={formatNumber(data.questions_asked)} icon="chat" />
            <StatCard label="Conversations" value={formatNumber(data.conversations_total)} icon="history" />
          </div>

          {data.accessible_documents === 0 ? (
            <Card>
              <EmptyState title="No documents have been shared with you yet" icon="lock">
                An administrator decides which documents you can read. Once one is shared, you can ask questions about it here.
              </EmptyState>
            </Card>
          ) : (
            <Card className="flex flex-wrap items-center justify-between gap-4">
              <div>
                <p className="font-medium text-ink">Ask the AI about your documents</p>
                <p className="text-sm text-muted">Answers cite the document and page they came from.</p>
              </div>
              <a
                href={hrefFor("/employee/chat")}
                className="inline-flex items-center gap-2 rounded-lg bg-gradient-to-r from-accent-2 to-accent px-4 py-2 text-sm font-medium text-white shadow-[0_0_20px_-6px] shadow-accent/60 hover:brightness-110"
              >
                Open AI Document Chat
              </a>
            </Card>
          )}

          <Card>
            <SectionTitle action={<a href={hrefFor("/employee/history")} className="text-xs font-medium text-accent hover:underline">All conversations</a>}>
              Recent conversations
            </SectionTitle>
            {data.recent_conversations.length === 0 ? (
              <EmptyState title="No conversations yet" icon="chat">
                Your questions and the answers you received will be listed here.
              </EmptyState>
            ) : (
              <ul className="divide-y divide-line">
                {data.recent_conversations.map((c) => (
                  <li key={c.id}>
                    <a href={hrefFor("/employee/chat", { c: c.id })} className="flex items-center justify-between gap-3 py-2.5 text-sm hover:text-accent">
                      <span className="min-w-0 truncate font-medium text-ink">{c.title}</span>
                      <span className="shrink-0 text-xs text-muted">
                        {c.message_count} {c.message_count === 1 ? "message" : "messages"} · {timeAgo(c.updated_at)}
                      </span>
                    </a>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </div>
      )}
    </div>
  );
}
