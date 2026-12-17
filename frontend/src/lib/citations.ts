/** Turn the model's `[1]` markers into links the UI can make clickable.
 *
 * Only markers that match a source we actually have are linked; anything else stays plain text. The
 * server has already removed unknown citations from a finished answer, but a streamed (not yet
 * validated) answer can still contain them, and this keeps those from looking like real sources. */

const CITE_PREFIX = "#cite-";

export function linkCitations(text: string, validIds: Iterable<number>): string {
  const valid = new Set(validIds);
  return text.replace(/\[(\d{1,3})\]/g, (whole, digits: string) =>
    valid.has(Number(digits)) ? `[${digits}](${CITE_PREFIX}${digits})` : whole,
  );
}

/** The source number a link target refers to, or null if it is not a citation link. */
export function citationId(href: string | undefined): number | null {
  if (!href || !href.startsWith(CITE_PREFIX)) return null;
  const id = Number(href.slice(CITE_PREFIX.length));
  return Number.isInteger(id) && id > 0 ? id : null;
}

/** "p. 2" or "pp. 2-3", flagged when the page numbers are estimates (DOCX/TXT have no real pages). */
export function formatPages(start: number, end: number, basis: "native" | "estimated" | null): string {
  const label = start === end ? `p. ${start}` : `pp. ${start}-${end}`;
  return basis === "estimated" ? `${label} (est.)` : label;
}

export const INSUFFICIENT_REASONS: Record<string, string> = {
  no_evidence: "None of your selected documents contain anything related to this question.",
  low_relevance: "The documents were searched, but nothing in them is relevant enough to answer this reliably.",
  model_declined: "The model looked at the excerpts and judged that they do not answer the question.",
  uncited_answer: "The model's reply was not backed by the excerpts, so it was discarded.",
  too_few_documents: "Fewer than two of the selected documents contain anything about this topic, so there is nothing to compare.",
};

export function explainReason(reason: string | null): string {
  return (reason && INSUFFICIENT_REASONS[reason]) || "There was not enough evidence in your documents.";
}
