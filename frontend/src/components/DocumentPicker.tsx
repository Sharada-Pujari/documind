import type { PickableDocument } from "../api/types";

interface Props {
  /** Only documents that can be searched (processed ones). */
  documents: PickableDocument[];
  /** `null` means "all of the documents"; an array is an explicit selection (empty = none). */
  selected: string[] | null;
  onChange: (selected: string[] | null) => void;
  /** Comparison needs an explicit selection, so "all" is not offered. */
  allowAll?: boolean;
  /** While the list is still loading, say so instead of claiming there are no documents. */
  loading?: boolean;
}

export function DocumentPicker({ documents, selected, onChange, allowAll = true, loading = false }: Props) {
  const ready = documents;
  const isSelected = (id: string) => (selected === null ? true : selected.includes(id));

  const toggle = (id: string) => {
    const current = selected ?? ready.map((d) => d.id);
    const next = current.includes(id) ? current.filter((x) => x !== id) : [...current, id];
    onChange(allowAll && next.length === ready.length ? null : next);
  };

  if (loading) {
    return <p className="text-sm text-muted">Loading documents...</p>;
  }
  if (ready.length === 0) {
    return <p className="text-sm text-muted">No documents are ready yet. Upload some on the Documents page.</p>;
  }
  return (
    <div className="space-y-1.5">
      {allowAll && (
        <label className="flex cursor-pointer items-center gap-2 text-sm font-medium text-ink-2">
          <input
            type="checkbox"
            className="h-4 w-4 rounded border-line-strong accent-[var(--color-accent)]"
            checked={selected === null}
            onChange={(e) => onChange(e.target.checked ? null : [])}
          />
          All documents ({ready.length})
        </label>
      )}
      <ul className="max-h-48 space-y-1 overflow-y-auto pr-1">
        {ready.map((doc) => (
          <li key={doc.id}>
            <label className="flex cursor-pointer items-center gap-2 text-sm text-ink-2">
              <input
                type="checkbox"
                className="h-4 w-4 rounded border-line-strong accent-[var(--color-accent)]"
                checked={isSelected(doc.id)}
                onChange={() => toggle(doc.id)}
              />
              <span className="truncate" title={doc.filename}>
                {doc.filename}
              </span>
            </label>
          </li>
        ))}
      </ul>
    </div>
  );
}
