"""Text cleaning applied between extraction and chunking.

Why this matters for RAG: noise in the chunks (hard line wraps, ``exam-\\nple`` splits,
"Page 3 of 10" footers repeated on every page) pollutes both the embeddings and the BM25
index, and wastes the limited context window sent to the LLM.

Contract: ``clean_pages`` takes raw per-page text and returns per-page text where
paragraphs are separated by a blank line (``"\\n\\n"``) and lines inside a paragraph are
joined with single spaces. The chunker relies on that paragraph structure.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter

from app.utils.headings import looks_like_heading
from app.utils.pages import Page

# A line that starts a list item keeps its own line instead of being merged upwards.
_LIST_ITEM = re.compile(r"^(?:[-*\u2022\u25aa\u25e6\u2013]|\d{1,3}[.)]|\(?[a-zA-Z0-9]{1,3}\))\s+\S")
# "Page 3", "Page 3 of 10", "- 3 -", "3" ... after digits are replaced by "#".
_PAGE_NUMBER_KEY = re.compile(r"^(?:page\s+)?#(?:\s*(?:of|/)\s*#)?$|^-\s*#\s*-$")
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_HYPHEN_LINEBREAK = re.compile(r"(\w)-\n[ \t]*([a-z])")
_SPACES = re.compile(r"[ \t]+")
_BLANK_LINES = re.compile(r"\n\s*\n")

# Boilerplate detection settings.
_EDGE_LINES = 2  # inspect this many lines at the top and bottom of each page
_MIN_PAGES_FOR_BOILERPLATE = 3
_BOILERPLATE_PAGE_RATIO = 0.5
_BOILERPLATE_MAX_LEN = 100


def clean_text(text: str) -> str:
    """Normalise one page of raw text into blank-line separated paragraphs."""
    text = unicodedata.normalize("NFKC", text)  # ligatures (fi), nbsp, full-width forms
    text = text.replace("\u00ad", "")  # soft hyphen
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _CONTROL_CHARS.sub("", text)
    # "exam-\nple" -> "example". Only when the next line continues in lowercase, so that
    # genuine hyphenated compounds and "well-\nKnown" style breaks are left alone.
    text = _HYPHEN_LINEBREAK.sub(r"\1\2", text)

    paragraphs: list[str] = []
    for raw_paragraph in _BLANK_LINES.split(text):
        lines = [_SPACES.sub(" ", line).strip() for line in raw_paragraph.split("\n")]
        lines = [line for line in lines if line]
        if not lines:
            continue
        merged = [lines[0]]
        # A heading that opens a block ("1. Annual Leave" directly above its body, common in
        # plain-text files) must not be glued onto the paragraph below it.
        previous_is_heading = len(lines) > 1 and looks_like_heading(lines[0])
        for line in lines[1:]:
            if _LIST_ITEM.match(line) or previous_is_heading:
                merged.append(line)  # list items / text after a heading start a new line
            else:
                merged[-1] = f"{merged[-1]} {line}"  # soft-wrapped line: join to previous
            previous_is_heading = False
        paragraphs.extend(merged)
    return "\n\n".join(paragraphs)


def _line_key(line: str) -> str:
    """Normalise a line so "Page 3 of 10" and "Page 4 of 10" compare equal."""
    return _SPACES.sub(" ", re.sub(r"\d+", "#", line.strip().lower()))


def remove_boilerplate(pages: list[Page]) -> list[Page]:
    """Strip running headers/footers and bare page numbers.

    A line counts as boilerplate if, after digit normalisation, it appears in the first
    or last couple of lines of at least half of the pages (and at least three). Page
    numbers are removed at page edges regardless. Only *edge* lines are ever removed, so
    body text that happens to repeat is safe.
    """
    if not pages:
        return pages

    # Keep blank lines (they separate paragraphs) but only ever look at non-empty lines
    # when deciding what the "edge" of a page is.
    split = [p.text.replace("\r\n", "\n").split("\n") for p in pages]

    def edge_indexes(lines: list[str]) -> list[int]:
        non_empty = [i for i, ln in enumerate(lines) if ln.strip()]
        n = len(non_empty)
        picks = set(range(min(_EDGE_LINES, n))) | set(range(max(0, n - _EDGE_LINES), n))
        return [non_empty[j] for j in sorted(picks)]

    edge_counts: Counter[str] = Counter()
    for lines in split:
        keys_on_page = {_line_key(lines[i]) for i in edge_indexes(lines)}
        edge_counts.update(keys_on_page)

    threshold = max(_MIN_PAGES_FOR_BOILERPLATE, _BOILERPLATE_PAGE_RATIO * len(pages))
    repeated = (
        {k for k, c in edge_counts.items() if c >= threshold}
        if len(pages) >= _MIN_PAGES_FOR_BOILERPLATE
        else set()
    )

    cleaned: list[Page] = []
    for page, lines in zip(pages, split, strict=True):
        drop = set()
        for i in edge_indexes(lines):
            key = _line_key(lines[i])
            is_page_number = bool(_PAGE_NUMBER_KEY.match(key))
            is_repeated = key in repeated and len(lines[i]) <= _BOILERPLATE_MAX_LEN
            if is_page_number or is_repeated:
                drop.add(i)
        kept = [ln for i, ln in enumerate(lines) if i not in drop]
        cleaned.append(Page(page.number, "\n".join(kept)))
    return cleaned


def clean_pages(pages: list[Page]) -> list[Page]:
    """Full cleaning pipeline: boilerplate removal, then text normalisation.

    Pages that end up empty are dropped, but surviving pages keep their original numbers
    so that citations still point at the right page.
    """
    result = []
    for page in remove_boilerplate(pages):
        text = clean_text(page.text)
        if text:
            result.append(Page(page.number, text))
    return result
