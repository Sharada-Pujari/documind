import { describe, expect, it } from "vitest";

import { SseParser } from "./sse";

describe("SseParser", () => {
  it("parses complete events", () => {
    const parser = new SseParser();
    const events = parser.push('event: token\ndata: {"text":"Hi"}\n\nevent: final\ndata: {"ok":true}\n\n');
    expect(events).toEqual([
      { event: "token", data: '{"text":"Hi"}' },
      { event: "final", data: '{"ok":true}' },
    ]);
  });

  it("holds back an incomplete event until the rest arrives, wherever the chunk boundary falls", () => {
    const wire = 'event: token\ndata: {"text":"Hello world"}\n\n';
    for (let cut = 1; cut < wire.length; cut++) {
      const parser = new SseParser();
      const first = parser.push(wire.slice(0, cut));
      const second = parser.push(wire.slice(cut));
      expect([...first, ...second], `cut at ${cut}`).toEqual([{ event: "token", data: '{"text":"Hello world"}' }]);
    }
  });

  it("handles CRLF line endings, including a CRLF split across chunks", () => {
    const parser = new SseParser();
    expect(parser.push("event: a\r\ndata: 1\r")).toEqual([]);
    expect(parser.push("\n\r\n")).toEqual([{ event: "a", data: "1" }]);
  });

  it("joins multi-line data and strips the one optional leading space", () => {
    const parser = new SseParser();
    expect(parser.push("data: line one\ndata:line two\n\n")).toEqual([{ event: "message", data: "line one\nline two" }]);
  });

  it("ignores comments and keep-alives, and events without data", () => {
    const parser = new SseParser();
    expect(parser.push(": keep-alive\n\nevent: empty\n\ndata: x\n\n")).toEqual([{ event: "message", data: "x" }]);
  });

  it("keeps non-ASCII text intact", () => {
    const parser = new SseParser();
    expect(parser.push('event: token\ndata: {"text":"café – 日本語"}\n\n')[0].data).toContain("café – 日本語");
  });
});
