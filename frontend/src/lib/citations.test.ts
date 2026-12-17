import { describe, expect, it } from "vitest";

import { citationId, explainReason, formatPages, linkCitations } from "./citations";

describe("linkCitations", () => {
  it("links only markers that match a real source", () => {
    expect(linkCitations("24 days [1] and a made-up one [7].", [1, 2])).toBe("24 days [1](#cite-1) and a made-up one [7].");
  });

  it("links adjacent and repeated markers", () => {
    expect(linkCitations("Fact [1][2]. Again [1].", [1, 2])).toBe("Fact [1](#cite-1)[2](#cite-2). Again [1](#cite-1).");
  });

  it("leaves text without markers alone", () => {
    expect(linkCitations("No citations, but an array a[0] and [text].", [1])).toBe("No citations, but an array a[0] and [text].");
  });
});

describe("citationId", () => {
  it("reads our own links and nothing else", () => {
    expect(citationId("#cite-3")).toBe(3);
    expect(citationId("https://example.com")).toBeNull();
    expect(citationId("javascript:alert(1)")).toBeNull();
    expect(citationId("#cite-0")).toBeNull();
    expect(citationId("#cite-x")).toBeNull();
    expect(citationId(undefined)).toBeNull();
  });
});

describe("formatPages", () => {
  it("formats single pages, ranges and estimated pages", () => {
    expect(formatPages(2, 2, "native")).toBe("p. 2");
    expect(formatPages(2, 3, "native")).toBe("pp. 2-3");
    expect(formatPages(1, 1, "estimated")).toBe("p. 1 (est.)");
  });
});

describe("explainReason", () => {
  it("has a plain-language explanation for every reason the backend can give", () => {
    for (const reason of ["no_evidence", "low_relevance", "model_declined", "uncited_answer", "too_few_documents"]) {
      expect(explainReason(reason)).not.toBe(explainReason(null));
    }
  });
});
