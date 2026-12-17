import { useMemo } from "react";
import Markdown from "react-markdown";

import { citationId, linkCitations } from "../lib/citations";

interface Props {
  text: string;
  /** Source numbers that exist. Only these `[n]` markers become clickable. */
  sourceIds: number[];
  activeId?: number | null;
  onCite?: (id: number) => void;
}

/** Renders model text as Markdown with clickable citation chips.
 *
 * The text comes from a language model that has read untrusted documents, so it is treated as
 * hostile: `react-markdown` never renders raw HTML, and every link that is not one of our own
 * citation links is shown as plain text (no phishing links, no `javascript:` URLs). */
export function Answer({ text, sourceIds, activeId, onCite }: Props) {
  const linked = useMemo(() => linkCitations(text, sourceIds), [text, sourceIds]);
  return (
    <div className="answer">
      <Markdown
        components={{
          a: ({ href, children }) => {
            const id = citationId(href);
            if (id === null) return <span>{children}</span>;
            return (
              <button
                type="button"
                onClick={() => onCite?.(id)}
                aria-label={`Show source ${id}`}
                className={`mx-0.5 inline-flex h-5 min-w-5 -translate-y-px items-center justify-center rounded-md px-1 text-[11px] font-semibold transition ${
                  activeId === id ? "bg-indigo-600 text-white" : "bg-indigo-100 text-indigo-800 hover:bg-indigo-200"
                }`}
              >
                {id}
              </button>
            );
          },
        }}
      >
        {linked}
      </Markdown>
    </div>
  );
}
