import { authHeaders } from "./client";
import type { AnswerSource, ConversationReply } from "./types";
import { SseParser } from "../lib/sse";

export interface StreamMeta {
  conversation_id: string;
  standalone_question: string | null;
  sources: AnswerSource[];
}

export interface StreamHandlers {
  onMeta: (meta: StreamMeta) => void;
  onToken: (text: string) => void;
  /** The validated answer. It REPLACES the streamed text: citations are checked only at the end. */
  onFinal: (reply: ConversationReply) => void;
}

export class StreamError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

async function detailOf(res: Response): Promise<string> {
  try {
    const body = (await res.json()) as { detail?: unknown };
    if (typeof body.detail === "string") return body.detail;
    if (Array.isArray(body.detail) && body.detail.length > 0) {
      return String((body.detail[0] as { msg?: string }).msg ?? "").replace(/^Value error, /, "") || "Invalid request.";
    }
  } catch {
    /* not JSON */
  }
  return `The request failed (${res.status}).`;
}

/** POST a question and consume the server-sent events. Axios cannot stream in a browser, so `fetch`. */
export async function streamMessage(
  conversationId: string,
  body: { question: string; document_ids: string[] | null },
  handlers: StreamHandlers,
  signal: AbortSignal,
): Promise<void> {
  const res = await fetch(`/api/conversations/${conversationId}/messages/stream`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "text/event-stream", ...authHeaders() },
    body: JSON.stringify(body),
    signal,
  });
  if (!res.ok) throw new StreamError(await detailOf(res), res.status);
  if (!res.body) throw new StreamError("The browser does not support streaming responses.", 0);

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  const parser = new SseParser();
  let finished = false;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    for (const event of parser.push(decoder.decode(value, { stream: true }))) {
      const data = JSON.parse(event.data) as Record<string, unknown>;
      if (event.event === "meta") handlers.onMeta(data as unknown as StreamMeta);
      else if (event.event === "token") handlers.onToken(String(data.text ?? ""));
      else if (event.event === "final") {
        finished = true;
        handlers.onFinal(data as unknown as ConversationReply);
      } else if (event.event === "error") {
        throw new StreamError(String(data.detail ?? "The answer could not be completed."), Number(data.status ?? 500));
      }
    }
  }
  if (!finished) throw new StreamError("The connection closed before the answer was complete.", 0);
}
