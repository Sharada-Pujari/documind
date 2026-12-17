import { useEffect, useRef } from "react";

import type { AnswerSource, GenerationInfo, RetrievalInfo } from "../api/types";
import { formatPages } from "../lib/citations";
import { Badge } from "./ui";

export function SourceCard({ source, active }: { source: AnswerSource; active: boolean }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (active) ref.current?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [active]);

  return (
    <div
      ref={ref}
      id={`source-${source.id}`}
      className={`rounded-lg border p-3 text-sm transition ${
        active ? "border-accent bg-accent/10 ring-2 ring-accent/30" : "border-line bg-panel"
      }`}
    >
      <div className="flex flex-wrap items-center gap-2">
        <span className="inline-flex h-5 min-w-5 items-center justify-center rounded-md bg-accent/10 px-1 text-[11px] font-semibold text-accent">
          {source.id}
        </span>
        <span className="font-medium text-ink">{source.document_name}</span>
        <span className="text-muted">{formatPages(source.page_start, source.page_end, source.page_basis)}</span>
        {source.section && <span className="truncate text-muted">· {source.section}</span>}
        <span className="ml-auto">{source.cited ? <Badge kind="good">cited</Badge> : <Badge>retrieved</Badge>}</span>
      </div>
      {source.document_deleted ? (
        <p className="mt-2 italic text-muted">This document was deleted, so its excerpt was removed.</p>
      ) : source.access_revoked ? (
        <p className="mt-2 italic text-muted">You can no longer read this document, so its excerpt is hidden.</p>
      ) : (
        <p className="mt-2 whitespace-pre-line text-ink-2">{source.excerpt}</p>
      )}
    </div>
  );
}

export function SourceList({ sources, activeId }: { sources: AnswerSource[]; activeId: number | null }) {
  if (sources.length === 0) return null;
  const ordered = [...sources].sort((a, b) => Number(b.cited) - Number(a.cited) || a.id - b.id);
  return (
    <div className="space-y-2">
      {ordered.map((source) => (
        <SourceCard key={source.id} source={source} active={activeId === source.id} />
      ))}
    </div>
  );
}

export function RetrievalDetails({ retrieval, generation }: { retrieval: RetrievalInfo; generation: GenerationInfo | null }) {
  const timings = Object.entries(retrieval.timings);
  return (
    <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 rounded-lg bg-panel-2 p-3 text-xs text-ink-2">
      {retrieval.standalone_question && (
        <>
          <dt className="text-muted">Searched for</dt>
          <dd>{retrieval.standalone_question}</dd>
        </>
      )}
      {retrieval.rewrite_failed && (
        <>
          <dt className="text-muted">Note</dt>
          <dd>The follow-up could not be rewritten, so your exact words were used.</dd>
        </>
      )}
      <dt className="text-muted">Retrieval</dt>
      <dd>
        hybrid (semantic + keyword) · {retrieval.reranked ? "reranked" : "not reranked"} · top {retrieval.top_k} ·{" "}
        {Math.round(retrieval.took_ms)} ms
      </dd>
      <dt className="text-muted">Best relevance</dt>
      <dd>
        {retrieval.top_rerank_score === null ? "n/a" : retrieval.top_rerank_score.toFixed(2)} (answers need at least{" "}
        {retrieval.min_rerank_score})
      </dd>
      {timings.length > 0 && (
        <>
          <dt className="text-muted">Stages</dt>
          <dd>{timings.map(([name, ms]) => `${name.replace(/_ms$/, "")} ${Math.round(ms)} ms`).join(" · ")}</dd>
        </>
      )}
      {generation && (
        <>
          <dt className="text-muted">Model</dt>
          <dd>
            {generation.provider}/{generation.model} · {Math.round(generation.llm_ms)} ms
            {generation.input_tokens !== null && ` · ${generation.input_tokens} in / ${generation.output_tokens ?? "?"} out tokens`}
            {` · ${generation.context_chunks} excerpts`}
          </dd>
        </>
      )}
    </dl>
  );
}
