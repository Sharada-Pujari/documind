import { useEffect, useState } from "react";

import { errorMessage, listMyDocuments } from "../../api/client";
import type { EmployeeDocument } from "../../api/types";
import { Modal } from "../../components/dialogs";
import { Badge, Banner, Button, Card, EmptyState, formatBytes, formatDate, INPUT_CLASS, Icon, PageTitle, Spinner, TH } from "../../components/ui";
import { hrefFor } from "../../lib/routes";

/** The documents this employee may read. Read-only: no upload, edit or delete exists for employees. */
export function EmployeeDocumentsPage() {
  const [documents, setDocuments] = useState<EmployeeDocument[] | null>(null);
  const [search, setSearch] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState<EmployeeDocument | null>(null);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      listMyDocuments(search.trim())
        .then((docs) => {
          setDocuments(docs);
          setError(null);
        })
        .catch((err) => setError(errorMessage(err)));
    }, 250);
    return () => window.clearTimeout(timer);
  }, [search]);

  return (
    <div>
      <PageTitle title="My Documents" subtitle="The documents your company has shared with you. You can read and ask about them, but not change them." />
      {error && (
        <div className="mb-4">
          <Banner tone="error">{error}</Banner>
        </div>
      )}
      <Card className="overflow-x-auto">
        <label className="relative mb-4 block max-w-md">
          <span className="sr-only">Search documents</span>
          <Icon name="search" className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-faint" />
          <input type="search" value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search by file name" className={`w-full pl-9 ${INPUT_CLASS}`} />
        </label>
        {documents === null && !error && <Spinner label="Loading..." />}
        {documents?.length === 0 && (
          <EmptyState title={search ? "No documents match your search" : "Nothing has been shared with you yet"} icon={search ? "search" : "lock"}>
            {search ? "Try a different word." : "An administrator decides which documents you can read. Ask them if you expected to see one here."}
          </EmptyState>
        )}
        {documents && documents.length > 0 && (
          <table className="w-full min-w-[640px] text-left text-sm">
            <thead>
              <tr>
                <th className={TH}>Name</th>
                <th className={TH}>Type</th>
                <th className={TH}>Pages</th>
                <th className={TH}>Updated</th>
                <th />
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {documents.map((doc) => (
                <tr key={doc.id}>
                  <td className="max-w-72 py-2.5 pr-3">
                    <button type="button" onClick={() => setOpen(doc)} className="block max-w-full truncate text-left font-medium text-ink hover:text-accent" title={doc.filename}>
                      {doc.filename}
                    </button>
                  </td>
                  <td className="py-2.5 pr-3 text-muted">{doc.file_type.toUpperCase()}</td>
                  <td className="py-2.5 pr-3 text-muted">{doc.page_count ?? "-"}</td>
                  <td className="whitespace-nowrap py-2.5 pr-3 text-muted">{formatDate(doc.updated_at)}</td>
                  <td className="whitespace-nowrap py-2.5 text-right">
                    <Button variant="ghost" onClick={() => setOpen(doc)}>
                      Details
                    </Button>
                    <a
                      href={hrefFor("/employee/chat", { doc: doc.id })}
                      className="inline-flex items-center rounded-lg px-3.5 py-2 text-sm font-medium text-accent hover:bg-accent/10"
                    >
                      Ask about it
                    </a>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>

      {open && (
        <Modal
          title={open.filename}
          onClose={() => setOpen(null)}
          footer={
            <>
              <Button variant="secondary" onClick={() => setOpen(null)}>
                Close
              </Button>
              <a
                href={hrefFor("/employee/chat", { doc: open.id })}
                className="inline-flex items-center rounded-lg bg-gradient-to-r from-accent-2 to-accent px-3.5 py-2 text-sm font-medium text-white hover:brightness-110"
              >
                Ask about this document
              </a>
            </>
          }
        >
          <dl className="grid grid-cols-[auto_1fr] gap-x-6 gap-y-2 text-sm">
            {(
              [
                ["Type", open.file_type.toUpperCase()],
                ["Size", formatBytes(open.size_bytes)],
                ["Pages", open.page_count === null ? "-" : String(open.page_count)],
                ["Version", String(open.version)],
                ["Last updated", formatDate(open.updated_at)],
              ] as [string, string][]
            ).map(([label, value]) => (
              <div key={label} className="contents">
                <dt className="text-muted">{label}</dt>
                <dd className="text-ink">{value}</dd>
              </div>
            ))}
            <dt className="text-muted">Shared</dt>
            <dd>{open.shared_with_you ? <Badge kind="processing">shared with you</Badge> : <Badge kind="good">whole company</Badge>}</dd>
          </dl>
        </Modal>
      )}
    </div>
  );
}
