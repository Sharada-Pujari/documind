/** Incremental parser for server-sent events (the format of `text/event-stream`).
 *
 * Network chunks can end anywhere: in the middle of a line, between `\r` and `\n`, or between the
 * two newlines that terminate an event. `push` therefore buffers, and only returns events that
 * are complete. */

export interface SseEvent {
  event: string;
  data: string;
}

export class SseParser {
  private buffer = "";

  push(chunk: string): SseEvent[] {
    this.buffer += chunk;
    const events: SseEvent[] = [];
    // An event ends at a blank line. Normalise \r\n and lone \r first (a \r at the very end may be
    // half of a \r\n, so it is held back until the next chunk).
    let text = this.buffer.replace(/\r\n/g, "\n");
    const heldBack = text.endsWith("\r") ? "\r" : "";
    if (heldBack) text = text.slice(0, -1);
    text = text.replace(/\r/g, "\n");
    const blocks = text.split("\n\n");
    this.buffer = (blocks.pop() ?? "") + heldBack;
    for (const block of blocks) {
      const parsed = parseBlock(block);
      if (parsed) events.push(parsed);
    }
    return events;
  }
}

function parseBlock(block: string): SseEvent | null {
  let event = "message";
  const data: string[] = [];
  for (const line of block.split("\n")) {
    if (!line || line.startsWith(":")) continue; // blank or comment (keep-alive)
    const colon = line.indexOf(":");
    const field = colon === -1 ? line : line.slice(0, colon);
    let value = colon === -1 ? "" : line.slice(colon + 1);
    if (value.startsWith(" ")) value = value.slice(1);
    if (field === "event") event = value;
    else if (field === "data") data.push(value);
  }
  return data.length ? { event, data: data.join("\n") } : null;
}
