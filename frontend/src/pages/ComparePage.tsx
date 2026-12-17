import { useEffect, useState, type FormEvent } from "react";

import { compareDocuments, errorMessage, listDocuments } from "../api/client";
import type { CompareResponse, DocumentOut } from "../api/types";
import { Answer } from "../components/Answer";
import { DocumentPicker } from "../components/DocumentPicker";
import { SourceList } from "../components/Sources";
import { Badge, Banner, Button, Card, PageTitle, Spinner } from "../components/ui";
import { explainReason } from "../lib/citations";

export function ComparePage() {
  const [documents, setDocuments] = useState<DocumentOut[]>([]);
  const [selected, setSelected] = useState<string[]>([]);
  const [topic, setTopic] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<CompareResponse | null>(null);
  const [activeSource, setActiveSource] = useState<number | null>(null);

  const [loadingDocs, setLoadingDocs] = useState(true);

  useEffect(() => {
    listDocuments()
      .then(setDocuments)
      .catch((err) => setError(errorMessage(err)))
      .finally(() => setLoadingDocs(false));
  }, []);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setResult(null);
    setActiveSource(null);
    try {
      setResult(await compareDocuments(selected, topic.trim()));
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  const canSubmit = selected.length >= 2 && topic.trim().length > 0 && !busy;

  return (
    <div>
      <PageTitle
        title="Compare documents"
        subtitle="Pick two or more documents and a topic, for example two versions of a policy. Each document is searched on its own."
      />
      <Card>
        <form onSubmit={submit} className="space-y-4">
          <fieldset>
            <legend className="mb-2 text-sm font-medium text-slate-700">Documents (choose at least two)</legend>
            <DocumentPicker documents={documents} selected={selected} onChange={(s) => setSelected(s ?? [])} allowAll={false} loading={loadingDocs} />
          </fieldset>
          <label className="block text-sm font-medium text-slate-700">
            Topic
            <input
              type="text"
              value={topic}
              maxLength={1000}
              onChange={(e) => setTopic(e.target.value)}
              placeholder="e.g. annual leave and carry forward"
              className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-slate-900 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-200"
            />
          </label>
          <div className="flex items-center gap-3">
            <Button type="submit" disabled={!canSubmit}>
              Compare
            </Button>
            {busy && <Spinner label="Comparing..." />}
          </div>
        </form>
      </Card>

      {error && (
        <div className="mt-4">
          <Banner tone="error">{error}</Banner>
        </div>
      )}

      {result && (
        <div className="mt-6 space-y-4">
          <Card>
            <h2 className="mb-3 text-sm font-semibold uppercase tracking-wide text-slate-500">What was found in each document</h2>
            <ul className="space-y-1.5 text-sm">
              {result.documents.map((doc) => (
                <li key={doc.document_id} className="flex flex-wrap items-center gap-2">
                  <span className="font-medium">{doc.document_name}</span>
                  {doc.included ? <Badge kind="good">relevant content found</Badge> : <Badge kind="warn">nothing relevant</Badge>}
                  {doc.top_rerank_score !== null && (
                    <span className="text-xs text-slate-500">relevance {doc.top_rerank_score.toFixed(2)}</span>
                  )}
                </li>
              ))}
            </ul>
          </Card>

          {!result.sufficient_evidence ? (
            <Banner tone="warning" title="No comparison could be made">
              {explainReason(result.insufficient_reason)}
            </Banner>
          ) : (
            <Card>
              <h2 className="mb-2 text-sm font-semibold uppercase tracking-wide text-slate-500">Comparison</h2>
              <Answer text={result.answer} sourceIds={result.sources.map((s) => s.id)} activeId={activeSource} onCite={setActiveSource} />
              {result.documents_cited < result.documents.filter((d) => d.included).length && (
                <p className="mt-3 text-xs text-amber-800">
                  The answer cites only {result.documents_cited} of the {result.documents.filter((d) => d.included).length} documents.
                  Check the sources before relying on it.
                </p>
              )}
              {result.generation && (
                <p className="mt-3 text-xs text-slate-500">
                  {result.generation.provider}/{result.generation.model} · {Math.round(result.took_ms)} ms
                </p>
              )}
            </Card>
          )}

          {result.sources.length > 0 && (
            <Card>
              <h2 className="mb-2 text-sm font-semibold uppercase tracking-wide text-slate-500">Sources</h2>
              <SourceList sources={result.sources} activeId={activeSource} />
            </Card>
          )}
        </div>
      )}
    </div>
  );
}
