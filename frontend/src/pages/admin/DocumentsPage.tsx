import { useCallback, useEffect, useRef, useState, type DragEvent, type FormEvent } from "react";

import {
  adminDeleteDocument,
  adminGetDocument,
  adminListChunks,
  adminListDocuments,
  adminReprocessDocument,
  adminUploadDocuments,
  errorMessage,
  getPermissions,
  listEmployees,
  setPermissions,
} from "../../api/client";
import type { AdminDocument, AdminDocumentDetail, AdminUploadResult, ChunkOut, Employee, Visibility } from "../../api/types";
import { ConfirmDialog, Drawer } from "../../components/dialogs";
import { Badge, Banner, Button, Card, EmptyState, formatBytes, formatDate, INPUT_CLASS, Icon, PageTitle, SectionTitle, Spinner, TH } from "../../components/ui";
import { addDepartment, describeAccess, toggle } from "../../lib/access";
import { formatPages } from "../../lib/citations";

const ACCEPT = ".pdf,.docx,.txt";
const STATUSES = ["", "ready", "processing", "pending", "failed"];

export function AdminDocumentsPage() {
  const [documents, setDocuments] = useState<AdminDocument[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("");
  const [visibility, setVisibility] = useState<Visibility>("restricted");
  const [uploading, setUploading] = useState(false);
  const [results, setResults] = useState<AdminUploadResult[]>([]);
  const [dragging, setDragging] = useState(false);
  const [open, setOpen] = useState<AdminDocument | null>(null);
  const [toDelete, setToDelete] = useState<AdminDocument | null>(null);
  const [deleting, setDeleting] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  const refresh = useCallback(async () => {
    try {
      setDocuments(await adminListDocuments({ q: search.trim(), status }));
      setError(null);
    } catch (err) {
      setError(errorMessage(err));
    }
  }, [search, status]);

  // Search as you type, but not on every keystroke.
  useEffect(() => {
    const timer = window.setTimeout(() => void refresh(), 250);
    return () => window.clearTimeout(timer);
  }, [refresh]);

  // Documents are processed in the background: poll while any is still being worked on.
  const busy = documents?.some((d) => d.status === "pending" || d.status === "processing") ?? false;
  useEffect(() => {
    if (!busy) return;
    const timer = window.setInterval(() => void refresh(), 2000);
    return () => window.clearInterval(timer);
  }, [busy, refresh]);

  const upload = async (files: File[]) => {
    if (files.length === 0) return;
    setUploading(true);
    setResults([]);
    try {
      setResults(await adminUploadDocuments(files, visibility));
      await refresh();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setUploading(false);
      if (input.current) input.current.value = "";
    }
  };

  const onDrop = (event: DragEvent) => {
    event.preventDefault();
    setDragging(false);
    void upload(Array.from(event.dataTransfer.files));
  };

  const reprocess = async (doc: AdminDocument) => {
    try {
      await adminReprocessDocument(doc.id);
      await refresh();
    } catch (err) {
      setError(errorMessage(err));
    }
  };

  const confirmDelete = async () => {
    if (!toDelete) return;
    setDeleting(true);
    try {
      await adminDeleteDocument(toDelete.id);
      if (open?.id === toDelete.id) setOpen(null);
      setToDelete(null);
      await refresh();
    } catch (err) {
      setError(errorMessage(err));
      setToDelete(null);
    } finally {
      setDeleting(false);
    }
  };

  return (
    <div>
      <PageTitle
        title="Documents"
        subtitle="Upload PDF, DOCX or TXT files into the shared knowledge base. Employees only see the documents you share with them."
      />

      <div
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
        className={`rounded-xl border-2 border-dashed p-6 text-center transition ${
          dragging ? "border-accent bg-accent/10" : "border-line-strong bg-panel"
        }`}
      >
        <span className="mx-auto mb-2 flex h-10 w-10 items-center justify-center rounded-xl bg-accent/10 text-accent">
          <Icon name="upload" className="h-5 w-5" />
        </span>
        <p className="text-sm text-ink-2">Drag one or more files here, or</p>
        <input
          ref={input}
          id="file-input"
          type="file"
          multiple
          accept={ACCEPT}
          className="sr-only"
          onChange={(e) => void upload(Array.from(e.target.files ?? []))}
        />
        <div className="mt-2 flex flex-wrap items-center justify-center gap-3">
          <label
            htmlFor="file-input"
            className="inline-flex cursor-pointer items-center rounded-lg bg-gradient-to-r from-accent-2 to-accent px-4 py-2 text-sm font-medium text-white shadow-[0_0_20px_-6px] shadow-accent/60 hover:brightness-110 focus-within:ring-2 focus-within:ring-accent"
          >
            Choose files
          </label>
          <label className="flex items-center gap-2 text-sm text-ink-2">
            Who can read new uploads
            <select value={visibility} onChange={(e) => setVisibility(e.target.value as Visibility)} className={INPUT_CLASS}>
              <option value="restricted">Admins only until I share them</option>
              <option value="company">The whole company</option>
            </select>
          </label>
        </div>
        <p className="mt-2 text-xs text-muted">.pdf, .docx, .txt · up to 25 MB each · uploading the same file twice is detected</p>
        {uploading && (
          <div className="mt-3">
            <Spinner label="Uploading..." />
          </div>
        )}
      </div>

      {results.length > 0 && (
        <ul className="mt-4 space-y-2" aria-label="Upload results">
          {results.map((r, i) => (
            <li key={`${r.filename}-${i}`}>
              {r.outcome === "accepted" && (
                <Banner tone="success">
                  <strong>{r.filename}</strong> uploaded. It is being processed.
                </Banner>
              )}
              {r.outcome === "duplicate" && (
                <Banner tone="info">
                  <strong>{r.filename}</strong>: this exact file is already in the library.
                </Banner>
              )}
              {r.outcome === "rejected" && (
                <Banner tone="error">
                  <strong>{r.filename}</strong> was rejected: {r.error}
                </Banner>
              )}
            </li>
          ))}
        </ul>
      )}

      {error && (
        <div className="mt-4">
          <Banner tone="error">{error}</Banner>
        </div>
      )}

      <Card className="mt-6 overflow-x-auto">
        <SectionTitle>Library</SectionTitle>
        <div className="mb-4 flex flex-wrap gap-2">
          <label className="relative min-w-52 flex-1">
            <span className="sr-only">Search documents</span>
            <Icon name="search" className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-faint" />
            <input
              type="search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search by file name"
              className={`w-full pl-9 ${INPUT_CLASS}`}
            />
          </label>
          <label>
            <span className="sr-only">Filter by status</span>
            <select value={status} onChange={(e) => setStatus(e.target.value)} className={INPUT_CLASS}>
              {STATUSES.map((s) => (
                <option key={s} value={s}>
                  {s ? `Status: ${s}` : "All statuses"}
                </option>
              ))}
            </select>
          </label>
        </div>
        {documents === null && <Spinner label="Loading..." />}
        {documents?.length === 0 && (
          <EmptyState title={search || status ? "No documents match" : "No documents yet"}>
            {search || status ? "Try a different search or filter." : "Upload a document above to start building the knowledge base."}
          </EmptyState>
        )}
        {documents && documents.length > 0 && (
          <table className="w-full min-w-[820px] text-left text-sm">
            <thead>
              <tr>
                <th className={TH}>Name</th>
                <th className={TH}>Status</th>
                <th className={TH}>Pages</th>
                <th className={TH}>Chunks</th>
                <th className={TH}>Access</th>
                <th className={TH}>Uploaded</th>
                <th />
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {documents.map((doc) => (
                <tr key={doc.id}>
                  <td className="max-w-64 py-2.5 pr-3">
                    <button type="button" onClick={() => setOpen(doc)} className="block max-w-full truncate text-left font-medium text-ink hover:text-accent" title={doc.filename}>
                      {doc.filename}
                    </button>
                    <span className="text-xs text-muted">
                      {formatBytes(doc.size_bytes)} · v{doc.version}
                    </span>
                  </td>
                  <td className="py-2.5 pr-3">
                    <Badge kind={doc.status}>{doc.status}</Badge>
                    {doc.status === "failed" && doc.error_message && <p className="mt-1 max-w-56 text-xs text-rose-700">{doc.error_message}</p>}
                  </td>
                  <td className="py-2.5 pr-3 text-muted">
                    {doc.page_count ?? "-"}
                    {doc.page_basis === "estimated" && <span className="text-xs text-faint"> (est.)</span>}
                  </td>
                  <td className="py-2.5 pr-3 text-muted">{doc.chunk_count}</td>
                  <td className="py-2.5 pr-3 text-ink-2">{describeAccess(doc)}</td>
                  <td className="whitespace-nowrap py-2.5 pr-3 text-muted">
                    {formatDate(doc.created_at)}
                    {doc.uploaded_by_name && <p className="text-xs">by {doc.uploaded_by_name}</p>}
                  </td>
                  <td className="whitespace-nowrap py-2.5 text-right">
                    <Button variant="ghost" onClick={() => setOpen(doc)}>
                      Details
                    </Button>
                    <Button
                      variant="ghost"
                      onClick={() => void reprocess(doc)}
                      disabled={doc.status === "pending" || doc.status === "processing"}
                      title="Read and index the file again"
                    >
                      Reprocess
                    </Button>
                    <Button variant="danger" onClick={() => setToDelete(doc)}>
                      Delete
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>

      {open && <DocumentDrawer summary={open} onClose={() => setOpen(null)} onChanged={() => void refresh()} />}
      {toDelete && (
        <ConfirmDialog
          title="Delete this document?"
          confirmLabel="Delete document"
          busy={deleting}
          onCancel={() => setToDelete(null)}
          onConfirm={() => void confirmDelete()}
          message={
            <>
              <p>
                <strong>{toDelete.filename}</strong> will be removed for everyone.
              </p>
              <p className="mt-2 text-muted">
                Its text and search vectors are deleted, and its excerpts are removed from saved conversations. This cannot be undone.
              </p>
            </>
          }
        />
      )}
    </div>
  );
}

// ----------------------------------------------------------------------------- drawer
type Tab = "details" | "access" | "chunks";

function DocumentDrawer({ summary, onClose, onChanged }: { summary: AdminDocument; onClose: () => void; onChanged: () => void }) {
  const [tab, setTab] = useState<Tab>("details");
  const [detail, setDetail] = useState<AdminDocumentDetail | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    adminGetDocument(summary.id)
      .then(setDetail)
      .catch((err) => setError(errorMessage(err)));
  }, [summary.id]);
  useEffect(load, [load]);

  const tabs: [Tab, string][] = [
    ["details", "Details"],
    ["access", "Who can read it"],
    ["chunks", "Chunks"],
  ];

  return (
    <Drawer title={summary.filename} subtitle={<Badge kind={summary.status}>{summary.status}</Badge>} onClose={onClose}>
      <div role="tablist" aria-label="Document sections" className="mb-4 flex gap-1 border-b border-line">
        {tabs.map(([id, label]) => (
          <button
            key={id}
            role="tab"
            type="button"
            aria-selected={tab === id}
            onClick={() => setTab(id)}
            className={`-mb-px border-b-2 px-3 py-2 text-sm font-medium ${tab === id ? "border-accent text-accent" : "border-transparent text-muted hover:text-ink"}`}
          >
            {label}
          </button>
        ))}
      </div>
      {error && <Banner tone="error">{error}</Banner>}
      {tab === "details" && (detail ? <Details doc={detail} /> : !error && <Spinner label="Loading..." />)}
      {tab === "access" && (
        <AccessEditor
          documentId={summary.id}
          onSaved={() => {
            load();
            onChanged();
          }}
        />
      )}
      {tab === "chunks" && <ChunkList id={summary.id} basis={summary.page_basis} ready={summary.status === "ready"} />}
    </Drawer>
  );
}

function Details({ doc }: { doc: AdminDocumentDetail }) {
  const rows: [string, string][] = [
    ["File type", doc.file_type.toUpperCase()],
    ["Size", formatBytes(doc.size_bytes)],
    ["Pages", doc.page_count === null ? "-" : `${doc.page_count}${doc.page_basis === "estimated" ? " (estimated)" : ""}`],
    ["Chunks", String(doc.chunk_count)],
    ["Version", String(doc.version)],
    ["Uploaded", `${formatDate(doc.created_at)}${doc.uploaded_by_name ? ` by ${doc.uploaded_by_name}` : ""}`],
    ["Processed", doc.processed_at ? formatDate(doc.processed_at) : "-"],
    ["Times cited in answers", String(doc.times_cited)],
    ["Access", describeAccess(doc)],
  ];
  return (
    <div className="space-y-4">
      {doc.status === "failed" && (
        <Banner tone="error" title="Processing failed">
          {doc.error_message ?? "No further detail was recorded."} You can try again with Reprocess.
        </Banner>
      )}
      <dl className="grid grid-cols-[auto_1fr] gap-x-6 gap-y-2 text-sm">
        {rows.map(([label, value]) => (
          <div key={label} className="contents">
            <dt className="text-muted">{label}</dt>
            <dd className="text-ink">{value}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

function ChunkList({ id, basis, ready }: { id: string; basis: AdminDocument["page_basis"]; ready: boolean }) {
  const [chunks, setChunks] = useState<ChunkOut[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!ready) return;
    adminListChunks(id)
      .then(setChunks)
      .catch((err) => setError(errorMessage(err)));
  }, [id, ready]);

  if (!ready) return <p className="text-sm text-muted">Chunks exist once the document has been processed.</p>;
  return (
    <div>
      <p className="mb-3 text-sm text-muted">
        The text is split into overlapping chunks. Each chunk is embedded and searched on its own, and is what gets cited.
      </p>
      {error && <Banner tone="error">{error}</Banner>}
      {!chunks && !error && <Spinner label="Loading chunks..." />}
      <ol className="space-y-3">
        {chunks?.map((chunk) => (
          <li key={chunk.id} className="rounded-lg border border-line p-3 text-sm">
            <p className="mb-1 text-xs text-muted">
              #{chunk.chunk_index} · {formatPages(chunk.page_start, chunk.page_end, basis)}
              {typeof chunk.extra.section === "string" && ` · ${chunk.extra.section}`} · {chunk.text.length} chars
            </p>
            <p className="whitespace-pre-line text-ink-2">{chunk.text}</p>
          </li>
        ))}
      </ol>
    </div>
  );
}

// ----------------------------------------------------------------------------- permissions
function AccessEditor({ documentId, onSaved }: { documentId: string; onSaved: () => void }) {
  const [employees, setEmployees] = useState<Employee[] | null>(null);
  const [knownDepartments, setKnownDepartments] = useState<string[]>([]);
  const [visibility, setVisibility] = useState<Visibility>("restricted");
  const [userIds, setUserIds] = useState<string[]>([]);
  const [departments, setDepartments] = useState<string[]>([]);
  const [newDepartment, setNewDepartment] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    Promise.all([getPermissions(documentId), listEmployees({})])
      .then(([perm, list]) => {
        setVisibility(perm.visibility);
        setUserIds(perm.users.map((u) => u.id));
        setDepartments(perm.departments);
        setEmployees(list.items);
        setKnownDepartments(list.departments);
      })
      .catch((err) => setError(errorMessage(err)));
  }, [documentId]);

  const save = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setSaved(false);
    try {
      await setPermissions(documentId, { visibility, user_ids: userIds, departments });
      setSaved(true);
      onSaved();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  if (!employees) return error ? <Banner tone="error">{error}</Banner> : <Spinner label="Loading..." />;

  const departmentChoices = [...departments];
  for (const d of knownDepartments) if (!departmentChoices.some((x) => x.toLowerCase() === d.toLowerCase())) departmentChoices.push(d);

  return (
    <form onSubmit={save} className="space-y-5">
      {error && <Banner tone="error">{error}</Banner>}
      {saved && <Banner tone="success">Access saved. It applies to the very next question.</Banner>}

      <fieldset className="space-y-2">
        <legend className="mb-1 text-sm font-medium text-ink">Who can read this document</legend>
        {(
          [
            ["restricted", "Only the people and departments I choose", "Administrators can always read it."],
            ["company", "Every employee", "Anyone with an employee account can ask questions about it."],
          ] as const
        ).map(([value, label, hint]) => (
          <label key={value} className="flex cursor-pointer items-start gap-2.5 rounded-lg border border-line p-3 text-sm has-[:checked]:border-accent/50 has-[:checked]:bg-accent/5">
            <input type="radio" name="visibility" value={value} checked={visibility === value} onChange={() => setVisibility(value)} className="mt-1 accent-[var(--color-accent)]" />
            <span>
              <span className="font-medium text-ink">{label}</span>
              <span className="block text-xs text-muted">{hint}</span>
            </span>
          </label>
        ))}
      </fieldset>

      {visibility === "restricted" && (
        <>
          <fieldset>
            <legend className="mb-1 text-sm font-medium text-ink">Departments</legend>
            <p className="mb-2 text-xs text-muted">Everyone in a chosen department can read it, including people who join later.</p>
            <div className="flex flex-wrap gap-2">
              {departmentChoices.map((d) => {
                const on = departments.some((x) => x.toLowerCase() === d.toLowerCase());
                return (
                  <button
                    key={d}
                    type="button"
                    aria-pressed={on}
                    onClick={() => setDepartments((list) => (on ? list.filter((x) => x.toLowerCase() !== d.toLowerCase()) : addDepartment(list, d)))}
                    className={`rounded-full border px-3 py-1 text-xs font-medium ${on ? "border-accent bg-accent/10 text-accent" : "border-line-strong text-ink-2 hover:border-accent/50"}`}
                  >
                    {d}
                  </button>
                );
              })}
              {departmentChoices.length === 0 && <p className="text-xs text-muted">No department exists yet. Add one below or set it on an employee.</p>}
            </div>
            <div className="mt-2 flex gap-2">
              <input
                value={newDepartment}
                onChange={(e) => setNewDepartment(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    setDepartments((l) => addDepartment(l, newDepartment));
                    setNewDepartment("");
                  }
                }}
                maxLength={60}
                placeholder="Add a department"
                aria-label="Add a department"
                className={`flex-1 ${INPUT_CLASS}`}
              />
              <Button
                type="button"
                variant="secondary"
                onClick={() => {
                  setDepartments((l) => addDepartment(l, newDepartment));
                  setNewDepartment("");
                }}
              >
                Add
              </Button>
            </div>
          </fieldset>

          <fieldset>
            <legend className="mb-1 text-sm font-medium text-ink">People</legend>
            {employees.length === 0 ? (
              <p className="text-sm text-muted">There are no employees yet. Create one on the Employees page.</p>
            ) : (
              <ul className="max-h-56 space-y-1 overflow-y-auto rounded-lg border border-line p-2">
                {employees.map((e) => (
                  <li key={e.id}>
                    <label className="flex cursor-pointer items-center gap-2 rounded px-1.5 py-1 text-sm hover:bg-ink/5">
                      <input
                        type="checkbox"
                        checked={userIds.includes(e.id)}
                        onChange={() => setUserIds((l) => toggle(l, e.id))}
                        className="h-4 w-4 accent-[var(--color-accent)]"
                      />
                      <span className="min-w-0 flex-1 truncate">
                        {e.name} <span className="text-muted">· {e.email}</span>
                      </span>
                      {e.department && <span className="text-xs text-muted">{e.department}</span>}
                      {!e.is_active && <Badge kind="neutral">inactive</Badge>}
                    </label>
                  </li>
                ))}
              </ul>
            )}
          </fieldset>
        </>
      )}

      <Button type="submit" disabled={busy}>
        {busy ? "Saving..." : "Save access"}
      </Button>
    </form>
  );
}
