import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent, type KeyboardEvent } from "react";

import { createConversation, errorMessage, getConversation, listMyDocuments } from "../../api/client";
import { streamMessage, StreamError } from "../../api/stream";
import type { AnswerSource, ConversationReply, EmployeeDocument, GenerationInfo, MessageOut, RetrievalInfo } from "../../api/types";
import { Answer } from "../../components/Answer";
import { RetrievalDetails, SourceList } from "../../components/Sources";
import { Banner, Button, INPUT_CLASS, Icon, Spinner } from "../../components/ui";
import { explainReason, formatPages } from "../../lib/citations";
import { hrefFor, type ParsedHash } from "../../lib/routes";

/** What the message list shows. A `pending` message is an answer that is still being written. */
type UiMessage =
  | { kind: "user"; id: string; text: string }
  | {
      kind: "assistant";
      id: string;
      answer: string;
      sufficient: boolean;
      reason: string | null;
      sources: AnswerSource[];
      retrieval: RetrievalInfo | null;
      generation: GenerationInfo | null;
    }
  | { kind: "pending"; id: string; text: string; sources: AnswerSource[]; standalone: string | null }
  | { kind: "error"; id: string; text: string };

/** Generic starter questions. They only fill the box for you to edit; nothing is sent automatically. */
const STARTERS = ["Summarise the key points", "What are the main obligations or deadlines?", "What changed between versions?"];

let counter = 0;
const nextId = (prefix: string) => `${prefix}-${++counter}`;

function fromHistory(message: MessageOut): UiMessage {
  if (message.role === "user") return { kind: "user", id: message.id, text: message.content };
  return {
    kind: "assistant",
    id: message.id,
    answer: message.content,
    sufficient: message.sufficient_evidence ?? true,
    reason: message.insufficient_reason,
    sources: message.sources,
    retrieval: message.retrieval,
    generation: message.generation,
  };
}

function fromReply(reply: ConversationReply): UiMessage {
  return {
    kind: "assistant",
    id: reply.message_id,
    answer: reply.answer,
    sufficient: reply.sufficient_evidence,
    reason: reply.insufficient_reason,
    sources: reply.sources,
    retrieval: reply.retrieval,
    generation: reply.generation,
  };
}

/** AI Document Chat. Three areas: the documents you may read (left), the conversation (middle), and the
 *  excerpt behind whichever citation you clicked (right). */
export function EmployeeChatPage({ params }: { params: ParsedHash["params"] }) {
  const [activeId, setActiveId] = useState<string | null>(null);
  const [title, setTitle] = useState<string | null>(null);
  const [messages, setMessages] = useState<UiMessage[]>([]);
  const [documents, setDocuments] = useState<EmployeeDocument[] | null>(null);
  const [selected, setSelected] = useState<string[] | null>(null); // null = every document I can read
  const [docSearch, setDocSearch] = useState("");
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [activeSource, setActiveSource] = useState<{ message: string; id: number } | null>(null);
  const abort = useRef<AbortController | null>(null);
  const bottom = useRef<HTMLDivElement>(null);
  const busyRef = useRef(false);
  busyRef.current = busy;

  const openId = params.get("c");
  const preselect = params.get("doc");

  useEffect(() => {
    listMyDocuments()
      .then((docs) => {
        setDocuments(docs);
        if (preselect && docs.some((d) => d.id === preselect)) setSelected([preselect]);
      })
      .catch((err) => setError(errorMessage(err)));
  }, []);

  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages]);

  // Leaving the page while an answer is streaming should stop it, not leave it running.
  useEffect(() => () => abort.current?.abort(), []);

  const open = useCallback(async (id: string) => {
    if (busyRef.current) return;
    setLoading(true);
    setError(null);
    setActiveSource(null);
    try {
      const detail = await getConversation(id);
      setActiveId(id);
      setTitle(detail.title);
      setMessages(detail.messages.map(fromHistory));
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  }, []);

  // A link from History or the overview carries the conversation to open.
  useEffect(() => {
    if (openId && openId !== activeId) void open(openId);
  }, [openId, open]);

  const startNew = () => {
    if (busy) return;
    setActiveId(null);
    setTitle(null);
    setMessages([]);
    setError(null);
    setActiveSource(null);
    if (openId) window.location.hash = hrefFor("/employee/chat");
  };

  const send = async (event?: FormEvent) => {
    event?.preventDefault();
    const question = input.trim();
    if (!question || busy) return;
    if (selected !== null && selected.length === 0) {
      setError("Select at least one document, or choose all documents.");
      return;
    }
    setError(null);
    setBusy(true);
    setInput("");
    const pendingId = nextId("pending");
    setMessages((m) => [
      ...m,
      { kind: "user", id: nextId("user"), text: question },
      { kind: "pending", id: pendingId, text: "", sources: [], standalone: null },
    ]);
    const controller = new AbortController();
    abort.current = controller;
    const updatePending = (change: (p: Extract<UiMessage, { kind: "pending" }>) => UiMessage) =>
      setMessages((all) => all.map((msg) => (msg.id === pendingId && msg.kind === "pending" ? change(msg) : msg)));

    try {
      let conversationId = activeId;
      if (!conversationId) {
        conversationId = (await createConversation()).id;
        setActiveId(conversationId);
      }
      await streamMessage(
        conversationId,
        { question, document_ids: selected },
        {
          onMeta: (meta) => updatePending((p) => ({ ...p, sources: meta.sources, standalone: meta.standalone_question })),
          onToken: (text) => updatePending((p) => ({ ...p, text: p.text + text })),
          // The validated answer REPLACES whatever was streamed: citations are only checked at the end.
          onFinal: (reply) => {
            setMessages((all) => all.map((msg) => (msg.id === pendingId ? fromReply(reply) : msg)));
            setTitle(reply.conversation_title);
          },
        },
        controller.signal,
      );
    } catch (err) {
      const aborted = err instanceof DOMException && err.name === "AbortError";
      const text = aborted
        ? "Stopped. Nothing from this answer was saved."
        : err instanceof StreamError
          ? err.message
          : errorMessage(err);
      setMessages((all) => all.map((msg) => (msg.id === pendingId ? { kind: "error", id: pendingId, text } : msg)));
    } finally {
      abort.current = null;
      setBusy(false);
    }
  };

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void send();
    }
  };

  const total = documents?.length ?? 0;
  const noDocuments = documents !== null && total === 0;
  const visibleDocs = useMemo(
    () => (documents ?? []).filter((d) => d.filename.toLowerCase().includes(docSearch.trim().toLowerCase())),
    [documents, docSearch],
  );
  const isSelected = (id: string) => selected === null || selected.includes(id);
  const toggleDoc = (id: string) => {
    const current = selected ?? (documents ?? []).map((d) => d.id);
    const next = current.includes(id) ? current.filter((x) => x !== id) : [...current, id];
    setSelected(next.length === total ? null : next);
  };

  // The right-hand panel shows the sources of the answer you are looking at: the one you clicked a citation in,
  // otherwise the latest answer.
  const latest = [...messages].reverse().find((m): m is Extract<UiMessage, { kind: "assistant" }> => m.kind === "assistant" && m.sufficient);
  const panelMessage = messages.find((m) => m.id === (activeSource?.message ?? latest?.id));
  const panelSources = panelMessage?.kind === "assistant" ? panelMessage.sources : [];

  return (
    <div className="grid h-[calc(100vh-9rem)] min-h-[520px] grid-cols-1 gap-4 md:h-[calc(100vh-3rem)] lg:grid-cols-[230px_minmax(0,1fr)] xl:grid-cols-[240px_minmax(0,1fr)_340px]">
      {/* ------------------------------------------------------------ knowledge base */}
      <aside aria-label="Knowledge base" className="hidden min-h-0 flex-col rounded-xl border border-line bg-panel p-3 shadow-[0_8px_30px_-12px_rgb(15_26_51/0.10)] lg:flex">
        <Button onClick={startNew} disabled={busy} className="mb-3 w-full">
          <Icon name="plus" />
          New conversation
        </Button>
        <div className="mb-2 flex items-center justify-between px-1">
          <p className="text-[11px] font-medium uppercase tracking-wider text-faint">Knowledge base</p>
          <button
            type="button"
            onClick={() => setSelected(null)}
            className={`text-[11px] font-medium ${selected === null ? "text-faint" : "text-accent hover:underline"}`}
            disabled={selected === null}
          >
            Use all
          </button>
        </div>
        <label className="relative mb-2">
          <span className="sr-only">Search documents</span>
          <Icon name="search" className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-faint" />
          <input value={docSearch} onChange={(e) => setDocSearch(e.target.value)} placeholder="Filter documents" className={`w-full pl-8 !py-1.5 ${INPUT_CLASS}`} />
        </label>
        {documents === null && <Spinner label="Loading..." />}
        {noDocuments && <p className="px-1 text-sm text-muted">No documents have been shared with you yet.</p>}
        <ul className="min-h-0 flex-1 space-y-0.5 overflow-y-auto" aria-label="Documents you can ask about">
          {visibleDocs.map((doc) => (
            <li key={doc.id}>
              <label className="flex cursor-pointer items-start gap-2 rounded-lg px-1.5 py-1.5 text-sm hover:bg-ink/5">
                <input type="checkbox" checked={isSelected(doc.id)} onChange={() => toggleDoc(doc.id)} className="mt-0.5 h-4 w-4 shrink-0 accent-[var(--color-accent)]" />
                <span className="min-w-0">
                  <span className="block truncate text-ink-2" title={doc.filename}>
                    {doc.filename}
                  </span>
                  <span className="text-[11px] text-muted">
                    {doc.file_type.toUpperCase()}
                    {doc.page_count ? ` · ${doc.page_count} p.` : ""}
                  </span>
                </span>
              </label>
            </li>
          ))}
        </ul>
        <p className="mt-2 border-t border-line pt-2 text-xs text-muted">
          {selected === null ? `Asking across all ${total} documents` : `Asking in ${selected.length} of ${total} documents`}
        </p>
      </aside>

      {/* ------------------------------------------------------------ thread */}
      <section className="flex min-h-0 flex-col rounded-xl border border-line bg-panel shadow-[0_8px_30px_-12px_rgb(15_26_51/0.10)]">
        <div className="flex items-center gap-2 border-b border-line px-5 py-3">
          <span className="flex h-6 w-6 items-center justify-center rounded-md bg-accent/10 text-accent">
            <Icon name="spark" className="h-3.5 w-3.5" />
          </span>
          <h1 className="min-w-0 truncate text-sm font-semibold text-ink">{title ?? "AI Document Chat"}</h1>
          <span className="ml-auto flex shrink-0 items-center gap-3 whitespace-nowrap text-xs text-muted">
            {total} {total === 1 ? "document" : "documents"} available
            <Button variant="secondary" className="!px-2.5 !py-1 text-xs lg:hidden" onClick={startNew} disabled={busy}>
              <Icon name="plus" className="h-3.5 w-3.5" />
              New
            </Button>
          </span>
        </div>
        <div className="min-h-0 flex-1 space-y-5 overflow-y-auto p-5" aria-live="polite">
          {loading && <Spinner label="Loading conversation..." />}
          {!loading && messages.length === 0 && (
            <div className="mx-auto mt-10 max-w-lg text-center text-muted">
              <span className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-gradient-to-br from-accent-2/30 to-accent/30 text-accent shadow-[0_0_30px_-8px] shadow-accent/60">
                <Icon name="spark" className="h-6 w-6" />
              </span>
              <p className="mt-4 text-lg font-medium text-ink">Ask anything about your company documents</p>
              <p className="mt-1 text-sm">Answers use only the documents shared with you, cite the exact page, and say so when the evidence is not there.</p>
              {total > 0 && (
                <div className="mt-5 flex flex-wrap justify-center gap-2">
                  {STARTERS.map((text) => (
                    <button
                      key={text}
                      type="button"
                      onClick={() => setInput(text)}
                      className="rounded-full border border-line-strong bg-panel-2 px-3 py-1.5 text-xs text-ink-2 transition hover:border-accent/50 hover:text-accent"
                    >
                      {text}
                    </button>
                  ))}
                </div>
              )}
              {noDocuments && <p className="mt-3 text-sm text-amber-700">No documents have been shared with you yet. Ask your administrator for access.</p>}
            </div>
          )}
          {messages.map((message) => (
            <MessageView
              key={message.id}
              message={message}
              activeSource={activeSource?.message === message.id ? activeSource.id : null}
              onCite={(id) => setActiveSource({ message: message.id, id })}
            />
          ))}
          <div ref={bottom} />
        </div>

        {error && (
          <div className="px-5 pb-2">
            <Banner tone="error">{error}</Banner>
          </div>
        )}

        {/* ---------------------------------------------------------- composer */}
        <form onSubmit={send} className="border-t border-line p-3">
          <div className="flex items-end gap-2">
            <textarea
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={onKeyDown}
              rows={2}
              maxLength={1000}
              disabled={noDocuments}
              placeholder={noDocuments ? "You have no documents to ask about yet." : "Ask a question about your documents... (Enter to send, Shift+Enter for a new line)"}
              aria-label="Your question"
              className={`min-h-[3rem] flex-1 resize-none ${INPUT_CLASS}`}
            />
            {busy ? (
              <Button type="button" variant="secondary" onClick={() => abort.current?.abort()}>
                <Icon name="stop" className="h-3.5 w-3.5" />
                Stop
              </Button>
            ) : (
              <Button type="submit" disabled={!input.trim() || noDocuments}>
                Send
                <Icon name="send" className="h-3.5 w-3.5" />
              </Button>
            )}
          </div>
        </form>
      </section>

      {/* ------------------------------------------------------------ source excerpts */}
      <aside aria-label="Sources" className="hidden min-h-0 flex-col rounded-xl border border-line bg-panel p-4 shadow-[0_8px_30px_-12px_rgb(15_26_51/0.10)] xl:flex">
        <p className="mb-3 text-[11px] font-medium uppercase tracking-wider text-faint">Sources</p>
        {panelSources.length === 0 ? (
          <p className="text-sm text-muted">
            The passages behind an answer appear here. Click a citation number, such as <span className="rounded bg-accent/10 px-1 text-accent">1</span>, in an answer to see the exact excerpt.
          </p>
        ) : (
          <div className="min-h-0 flex-1 overflow-y-auto pr-1">
            <SourceList sources={panelSources} activeId={activeSource && activeSource.message === panelMessage?.id ? activeSource.id : null} />
          </div>
        )}
      </aside>
    </div>
  );
}

function MessageView({ message, activeSource, onCite }: { message: UiMessage; activeSource: number | null; onCite: (id: number) => void }) {
  const [details, setDetails] = useState(false);

  if (message.kind === "user") {
    return (
      <div className="flex justify-end">
        <p className="max-w-[80%] whitespace-pre-wrap rounded-2xl rounded-br-sm bg-gradient-to-br from-accent-2 to-accent px-4 py-2.5 text-sm text-white shadow-md shadow-accent/25">
          {message.text}
        </p>
      </div>
    );
  }

  if (message.kind === "error") return <Banner tone="error">{message.text}</Banner>;

  if (message.kind === "pending") {
    return (
      <div className="max-w-[90%] space-y-2 2xl:max-w-4xl">
        {message.standalone && <p className="text-xs text-muted">Searching for: {message.standalone}</p>}
        {message.text ? (
          <div className="rounded-2xl rounded-bl-sm border border-line bg-panel-2 px-4 py-3">
            <Answer text={message.text} sourceIds={message.sources.map((s) => s.id)} />
            <span className="ml-0.5 inline-block h-4 w-1.5 animate-pulse bg-muted align-middle" aria-hidden />
          </div>
        ) : (
          <Spinner label={message.sources.length ? `Reading ${message.sources.length} excerpts...` : "Searching your documents..."} />
        )}
        {message.text && <p className="text-xs text-muted">Draft: citations are checked when the answer is finished.</p>}
      </div>
    );
  }

  const cited = message.sources.filter((s) => s.cited);
  return (
    <div className="max-w-[92%] space-y-3 2xl:max-w-4xl">
      {message.retrieval?.standalone_question && <p className="text-xs text-muted">Searched for: {message.retrieval.standalone_question}</p>}
      {message.sufficient ? (
        <div className="rounded-2xl rounded-bl-sm border border-line bg-panel-2 px-4 py-3">
          <Answer text={message.answer} sourceIds={message.sources.map((s) => s.id)} activeId={activeSource} onCite={onCite} />
        </div>
      ) : (
        <Banner tone="warning" title="Not enough evidence in your documents">
          {explainReason(message.reason)} I would rather say so than guess.
        </Banner>
      )}
      {cited.length > 0 && (
        <div className="flex flex-wrap gap-1.5" aria-label="Cited sources">
          {cited.map((s) => (
            <button
              key={s.id}
              type="button"
              onClick={() => onCite(s.id)}
              className={`inline-flex max-w-full items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs transition ${
                activeSource === s.id ? "border-accent bg-accent/10 text-accent" : "border-line-strong bg-panel text-ink-2 hover:border-accent/50"
              }`}
            >
              <span className="font-semibold text-accent">{s.id}</span>
              <Icon name="file" className="h-3 w-3 shrink-0" />
              <span className="truncate">{s.document_name}</span>
              <span className="shrink-0 text-muted">{formatPages(s.page_start, s.page_end, s.page_basis)}</span>
            </button>
          ))}
        </div>
      )}
      {message.sources.length > 0 && (
        <details open={false} className="rounded-lg border border-line bg-panel px-3 py-2 xl:hidden">
          <summary className="cursor-pointer select-none text-sm font-medium text-ink-2">
            Sources ({cited.length} cited, {message.sources.length} retrieved)
          </summary>
          <div className="mt-2">
            <SourceList sources={message.sources} activeId={activeSource} />
          </div>
        </details>
      )}
      {message.retrieval && (
        <div>
          <button type="button" onClick={() => setDetails((v) => !v)} className="text-xs text-muted hover:text-ink">
            {details ? "Hide details" : "How was this found?"}
          </button>
          {details && (
            <div className="mt-1">
              <RetrievalDetails retrieval={message.retrieval} generation={message.generation} />
            </div>
          )}
        </div>
      )}
    </div>
  );
}
