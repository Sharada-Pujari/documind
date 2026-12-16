"""Heading detection shared by the cleaner (keeps headings on their own line) and the chunker."""

from __future__ import annotations

import re

# Leading numbering such as "1.", "4.2", "4.2.1)", "IV.", "A)".
_NUMBERING = re.compile(r"^\s*(?:\d+(?:\.\d+)*[.)]?|[IVXLC]+\.|[A-Z][.)])\s+")
_SMALL_WORDS = {"a", "an", "and", "as", "at", "by", "for", "in", "of", "on", "or", "the", "to", "vs", "with"}
_HEADING_MAX_CHARS = 80
_HEADING_MAX_WORDS = 10

def looks_like_heading(paragraph: str) -> bool:
    """Heuristic: short, no sentence punctuation, and ALL CAPS or Title Case."""
    if "\n" in paragraph or len(paragraph) > _HEADING_MAX_CHARS or paragraph[-1] in ".!?,;":
        return False
    body = _NUMBERING.sub("", paragraph, count=1)
    words = body.split()
    if not words or len(words) > _HEADING_MAX_WORDS or not any(c.isalpha() for c in body):
        return False
    if body.isupper():
        return True
    significant = [w for w in words if w.lower() not in _SMALL_WORDS]
    if not significant:
        return False
    capitalised = sum(1 for w in significant if w[0].isupper())
    return capitalised / len(significant) >= 0.8
