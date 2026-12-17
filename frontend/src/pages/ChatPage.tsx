import { useCallback, useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";

import {
  createConversation,
  deleteConversation,
  errorMessage,
  getConversation,
  listConversations,
  listDocuments,
  renameConversation,
} from "../api/client";
import { streamMessage, StreamError } from "../api/stream";
import type {
  AnswerSource,
  ConversationOut,
  ConversationReply,
  DocumentOut,
  GenerationInfo,
  MessageOut,
  RetrievalInfo,
} from "../api/types";
import { Answer } from "../components/Answer";
import { DocumentPicker } from "../components/DocumentPicker";
import { RetrievalDetails, SourceList } from "../components/Sources";
import { Banner, Button, Spinner } from "../components/ui";
import { explainReason } from "../lib/citations";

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

export function ChatPage() {
  const [conversations, setConversations] = useState<ConversationOut[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [messages, setMessages] = useState<UiMessage[]>([]);
  const [documents, setDocuments] = useState<DocumentOut[]>([]);
  const [selected, setSelected] = useState<string[] | null>(null); // null = all documents
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showFilter, setShowFilter] = useState(false);
  const [activeSource, setActiveSource] = useState<{ message: string; id: number } | null>(null);
  const abort = useRef<AbortController | null>(null);
  const bottom = useRef<HTMLDivElement>(null);

  const refreshConversations = useCallback(async () => {
    try {
      setConversations(await listConversations());
    } catch (err) {
      setError(errorMessage(err));
    }
  }, []);

  useEffect(() => {
    void refreshConversations();
    listDocuments()
      .then(setDocuments)
      .catch((err) => setError(errorMessage(err)));
  }, [refreshConversations]);

  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages]);

  // Leaving the page while an answer is streaming should stop it, not leave it running.
  useEffect(() => () => abort.current?.abort(), []);

  const open = async (id: string) => {
    if (busy) return;
    setLoading(true);
    setError(null);
    setActiveSource(null);
    try {
      const detail = await getConversation(id);
      setActiveId(id);
      setMessages(detail.messages.map(fromHistory));
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  };

  const startNew = () => {
    if (busy) return;
    setActiveId(null);
    setMessages([]);
    setError(null);
    setActiveSource(null);
  };

  const remove = async (conversation: ConversationOut) => {
    if (!window.confirm(`Delete the conversation "${conversation.title}"?`)) return;
    try {
      await deleteConversation(conversation.id);
      if (conversation.id === activeId) startNew();
      await refreshConversations();
    } catch (err) {
      setError(errorMessage(err));
    }
  };

  const rename = async (conversation: ConversationOut) => {
    const title = window.prompt("Rename conversation", conversation.title)?.trim();
    if (!title || title === conversation.title) return;
    try {
      await renameConversation(conversation.id, title);
      await refreshConversations();
    } catch (err) {
      setError(errorMessage(err));
    }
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
            void refreshConversations();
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

  const readyCount = documents.filter((d) => d.status === "ready").length;
  const filterLabel =
    selected === null ? `All documents (${readyCount})` : `${selected.length} of ${readyCount} documents selected`;

  return (
    <div className="grid h-[calc(100vh-9rem)] min-h-[480px] grid-cols-1 gap-4 md:grid-cols-[240px_1fr]">
      {/* ------------------------------------------------------------ conversations */}
      <aside className="flex min-h-0 flex-col rounded-xl border border-slate-200 bg-white p-3 shadow-sm">
        <Button onClick={startNew} disabled={busy} className="mb-3 w-full">
          New conversation
        </Button>
        <ul className="min-h-0 flex-1 space-y-1 overflow-y-auto" aria-label="Conversations">
          {conversations.length === 0 && <li className="px-2 py-1 text-sm text-slate-500">No conversations yet.</li>}
          {conversations.map((c) => (
            <li key={c.id} className="group">
              <div
                className={`flex items-center rounded-lg ${c.id === activeId ? "bg-indigo-50 text-indigo-900" : "hover:bg-slate-100"}`}
              >
                <button
                  type="button"
                  onClick={() => void open(c.id)}
                  className="min-w-0 flex-1 truncate px-2 py-1.5 text-left text-sm"
                  title={c.title}
                >
                  {c.title}
                </button>
                <button
                  type="button"
                  onClick={() => void rename(c)}
                  aria-label={`Rename ${c.title}`}
                  className="hidden px-1 text-xs text-slate-500 hover:text-slate-900 group-hover:block"
                >
                  Edit
                </button>
                <button
                  type="button"
                  onClick={() => void remove(c)}
                  aria-label={`Delete ${c.title}`}
                  className="hidden px-1.5 text-xs text-rose-600 hover:text-rose-800 group-hover:block"
                >
                  Delete
                </button>
              </div>
            </li>
          ))}
        </ul>
      </aside>

      {/* ------------------------------------------------------------ thread */}
      <section className="flex min-h-0 flex-col rounded-xl border border-slate-200 bg-white shadow-sm">
        <div className="min-h-0 flex-1 space-y-5 overflow-y-auto p-5" aria-live="polite">
          {loading && <Spinner label="Loading conversation..." />}
          {!loading && messages.length === 0 && (
            <div className="mx-auto mt-12 max-w-md text-center text-slate-500">
              <p className="text-lg font-medium text-slate-700">Ask anything about your documents</p>
              <p className="mt-1 text-sm">
                Answers use only your documents, cite the exact page, and say so when the evidence is not there.
              </p>
              {readyCount === 0 && (
                <p className="mt-3 text-sm text-amber-800">You have no processed documents yet. Upload some first.</p>
              )}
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
        <form onSubmit={send} className="border-t border-slate-200 p-3">
          <div className="mb-2 flex items-center gap-2">
            <Button type="button" variant="secondary" onClick={() => setShowFilter((v) => !v)} aria-expanded={showFilter}>
              {filterLabel}
            </Button>
          </div>
          {showFilter && (
            <div className="mb-2 rounded-lg border border-slate-200 bg-slate-50 p-3">
              <DocumentPicker documents={documents} selected={selected} onChange={setSelected} />
            </div>
          )}
          <div className="flex items-end gap-2">
            <textarea
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={onKeyDown}
              rows={2}
              maxLength={1000}
              placeholder="Ask a question about your documents... (Enter to send, Shift+Enter for a new line)"
              aria-label="Your question"
              className="min-h-[3rem] flex-1 resize-none rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-200"
            />
            {busy ? (
              <Button type="button" variant="secondary" onClick={() => abort.current?.abort()}>
                Stop
              </Button>
            ) : (
              <Button type="submit" disabled={!input.trim()}>
                Send
              </Button>
            )}
          </div>
        </form>
      </section>
    </div>
  );
}

function MessageView({
  message,
  activeSource,
  onCite,
}: {
  message: UiMessage;
  activeSource: number | null;
  onCite: (id: number) => void;
}) {
  const [details, setDetails] = useState(false);

  if (message.kind === "user") {
    return (
      <div className="flex justify-end">
        <p className="max-w-[80%] whitespace-pre-wrap rounded-2xl rounded-br-sm bg-indigo-600 px-4 py-2 text-sm text-white">
          {message.text}
        </p>
      </div>
    );
  }

  if (message.kind === "error") {
    return <Banner tone="error">{message.text}</Banner>;
  }

  if (message.kind === "pending") {
    return (
      <div className="max-w-[90%] space-y-2">
        {message.standalone && <p className="text-xs text-slate-500">Searching for: {message.standalone}</p>}
        {message.text ? (
          <div className="rounded-2xl rounded-bl-sm bg-slate-100 px-4 py-3">
            <Answer text={message.text} sourceIds={message.sources.map((s) => s.id)} />
            <span className="ml-0.5 inline-block h-4 w-1.5 animate-pulse bg-slate-500 align-middle" aria-hidden />
          </div>
        ) : (
          <Spinner label={message.sources.length ? `Reading ${message.sources.length} excerpts...` : "Searching your documents..."} />
        )}
        {message.text && <p className="text-xs text-slate-500">Draft: citations are checked when the answer is finished.</p>}
      </div>
    );
  }

  return (
    <div className="max-w-[90%] space-y-3">
      {message.retrieval?.standalone_question && (
        <p className="text-xs text-slate-500">Searched for: {message.retrieval.standalone_question}</p>
      )}
      {message.sufficient ? (
        <div className="rounded-2xl rounded-bl-sm bg-slate-100 px-4 py-3">
          <Answer text={message.answer} sourceIds={message.sources.map((s) => s.id)} activeId={activeSource} onCite={onCite} />
        </div>
      ) : (
        <Banner tone="warning" title="Not enough evidence in your documents">
          {explainReason(message.reason)} I would rather say so than guess.
        </Banner>
      )}
      {message.sources.length > 0 && (
        <details open={message.sufficient} className="rounded-lg border border-slate-200 bg-white px-3 py-2">
          <summary className="cursor-pointer select-none text-sm font-medium text-slate-700">
            Sources ({message.sources.filter((s) => s.cited).length} cited, {message.sources.length} retrieved)
          </summary>
          <div className="mt-2">
            <SourceList sources={message.sources} activeId={activeSource} />
          </div>
        </details>
      )}
      {message.retrieval && (
        <div>
          <button type="button" onClick={() => setDetails((v) => !v)} className="text-xs text-slate-500 hover:text-slate-800">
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
