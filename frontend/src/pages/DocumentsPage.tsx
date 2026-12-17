import { useCallback, useEffect, useRef, useState, type DragEvent } from "react";

import { deleteDocument, errorMessage, listChunks, listDocuments, uploadDocuments } from "../api/client";
import type { ChunkOut, DocumentOut, UploadResult } from "../api/types";
import { Badge, Banner, Button, Card, formatBytes, formatDate, PageTitle, Spinner } from "../components/ui";
import { formatPages } from "../lib/citations";

const ACCEPT = ".pdf,.docx,.txt";

export function DocumentsPage() {
  const [documents, setDocuments] = useState<DocumentOut[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const [results, setResults] = useState<UploadResult[]>([]);
  const [dragging, setDragging] = useState(false);
  const [inspecting, setInspecting] = useState<DocumentOut | null>(null);
  const input = useRef<HTMLInputElement>(null);

  const refresh = useCallback(async () => {
    try {
      setDocuments(await listDocuments());
      setError(null);
    } catch (err) {
      setError(errorMessage(err));
    }
  }, []);

  useEffect(() => {
    void refresh();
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
      setResults(await uploadDocuments(files));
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

  const remove = async (doc: DocumentOut) => {
    if (!window.confirm(`Delete "${doc.filename}"? Its text, vectors and its excerpts in saved answers are removed.`)) return;
    try {
      await deleteDocument(doc.id);
      await refresh();
    } catch (err) {
      setError(errorMessage(err));
    }
  };

  return (
    <div>
      <PageTitle title="Documents" subtitle="Upload PDF, DOCX or TXT files. Only you can see them or search them." />

      <div
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
        className={`rounded-xl border-2 border-dashed p-8 text-center transition ${
          dragging ? "border-indigo-500 bg-indigo-50" : "border-slate-300 bg-white"
        }`}
      >
        <p className="text-slate-700">Drag files here, or</p>
        <input
          ref={input}
          id="file-input"
          type="file"
          multiple
          accept={ACCEPT}
          className="sr-only"
          onChange={(e) => void upload(Array.from(e.target.files ?? []))}
        />
        <label
          htmlFor="file-input"
          className="mt-2 inline-flex cursor-pointer items-center rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 focus-within:ring-2"
        >
          Choose files
        </label>
        <p className="mt-2 text-xs text-slate-500">.pdf, .docx, .txt · up to 25 MB each</p>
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
                  <strong>{r.filename}</strong>: you already uploaded this exact file.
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
        <h2 className="mb-3 text-sm font-semibold uppercase tracking-wide text-slate-500">Your documents</h2>
        {documents === null && <Spinner label="Loading..." />}
        {documents?.length === 0 && <p className="text-slate-500">No documents yet. Upload one above to get started.</p>}
        {documents && documents.length > 0 && (
          <table className="w-full min-w-[640px] text-left text-sm">
            <thead className="text-xs uppercase text-slate-500">
              <tr>
                <th className="pb-2 font-medium">Name</th>
                <th className="pb-2 font-medium">Status</th>
                <th className="pb-2 font-medium">Pages</th>
                <th className="pb-2 font-medium">Chunks</th>
                <th className="pb-2 font-medium">Size</th>
                <th className="pb-2 font-medium">Uploaded</th>
                <th />
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {documents.map((doc) => (
                <tr key={doc.id}>
                  <td className="py-2 pr-3 font-medium text-slate-900">{doc.filename}</td>
                  <td className="py-2 pr-3">
                    <Badge kind={doc.status}>{doc.status}</Badge>
                    {doc.status === "failed" && doc.error_message && (
                      <span className="ml-2 text-xs text-rose-700">{doc.error_message}</span>
                    )}
                  </td>
                  <td className="py-2 pr-3 text-slate-600">
                    {doc.page_count ?? "-"}
                    {doc.page_basis === "estimated" && <span className="text-xs text-slate-400"> (est.)</span>}
                  </td>
                  <td className="py-2 pr-3 text-slate-600">{doc.chunk_count}</td>
                  <td className="py-2 pr-3 text-slate-600">{formatBytes(doc.size_bytes)}</td>
                  <td className="py-2 pr-3 text-slate-600">{formatDate(doc.created_at)}</td>
                  <td className="py-2 text-right whitespace-nowrap">
                    <Button variant="ghost" disabled={doc.status !== "ready"} onClick={() => setInspecting(doc)}>
                      Chunks
                    </Button>
                    <Button variant="danger" onClick={() => void remove(doc)}>
                      Delete
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>

      {inspecting && <ChunkViewer document={inspecting} onClose={() => setInspecting(null)} />}
    </div>
  );
}

/** Shows how a document was split. Useful for understanding why a search found (or missed) something. */
function ChunkViewer({ document, onClose }: { document: DocumentOut; onClose: () => void }) {
  const [chunks, setChunks] = useState<ChunkOut[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    listChunks(document.id)
      .then(setChunks)
      .catch((err) => setError(errorMessage(err)));
  }, [document.id]);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4"
      role="dialog"
      aria-modal="true"
      aria-label={`Chunks of ${document.filename}`}
      onClick={onClose}
    >
      <div className="max-h-[85vh] w-full max-w-3xl overflow-y-auto rounded-xl bg-white p-5 shadow-xl" onClick={(e) => e.stopPropagation()}>
        <div className="mb-3 flex items-center justify-between">
          <h2 className="text-lg font-semibold">{document.filename}</h2>
          <Button variant="secondary" onClick={onClose}>
            Close
          </Button>
        </div>
        <p className="mb-3 text-sm text-slate-600">
          The text is split into overlapping chunks. Each chunk is embedded and searched on its own, and is what gets cited.
        </p>
        {error && <Banner tone="error">{error}</Banner>}
        {!chunks && !error && <Spinner label="Loading chunks..." />}
        <ol className="space-y-3">
          {chunks?.map((chunk) => (
            <li key={chunk.id} className="rounded-lg border border-slate-200 p-3 text-sm">
              <p className="mb-1 text-xs text-slate-500">
                #{chunk.chunk_index} · {formatPages(chunk.page_start, chunk.page_end, document.page_basis)}
                {typeof chunk.extra.section === "string" && ` · ${chunk.extra.section}`} · {chunk.text.length} chars
              </p>
              <p className="whitespace-pre-line text-slate-700">{chunk.text}</p>
            </li>
          ))}
        </ol>
      </div>
    </div>
  );
}
