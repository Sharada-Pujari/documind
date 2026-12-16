"""Structure-aware chunking with overlap and page tracking.

Goals (in priority order):
1. Never exceed ``chunk_size`` characters, so a chunk always fits the embedding model.
2. Break on natural boundaries: paragraph > sentence > word. A sentence is only split
   when it alone is larger than ``chunk_size``.
3. Do not strand a heading at the end of a chunk: it moves forward to the text it introduces.
4. Overlap adjacent chunks (``chunk_overlap`` characters, made of whole paragraphs or
   sentences where possible) so a fact straddling a boundary is retrievable from either side.
5. Record the page range of every chunk, which later becomes the citation.

Size is measured in characters rather than tokens: it is model-agnostic and predictable.
800 characters is roughly 150-200 tokens, comfortably below bge-small's 512-token limit.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.utils.headings import looks_like_heading
from app.utils.pages import Page

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


@dataclass(frozen=True)
class TextChunk:
    index: int
    text: str
    page_start: int
    page_end: int
    section: str | None  # nearest preceding heading, useful context for citations


@dataclass(frozen=True)
class _Unit:
    """Smallest piece the packer moves around: a paragraph, or a sentence of a long one."""

    text: str
    page: int
    sep: str  # separator inserted *before* this unit when it is not first in a chunk
    heading: bool
    section: str | None


def _split_words(text: str, size: int) -> list[str]:
    """Greedy word-level split; a single token longer than ``size`` is hard-cut."""
    pieces: list[str] = []
    current = ""
    for word in text.split():
        while len(word) > size:  # e.g. a very long URL
            if current:
                pieces.append(current)
                current = ""
            pieces.append(word[:size])
            word = word[size:]
        candidate = f"{current} {word}" if current else word
        if len(candidate) > size:
            pieces.append(current)
            current = word
        else:
            current = candidate
    if current:
        pieces.append(current)
    return pieces


def _split_long_paragraph(paragraph: str, size: int) -> list[str]:
    pieces: list[str] = []
    for sentence in _SENTENCE_END.split(paragraph):
        sentence = sentence.strip()
        if not sentence:
            continue
        pieces.extend([sentence] if len(sentence) <= size else _split_words(sentence, size))
    return pieces


def _build_units(pages: list[Page], chunk_size: int) -> list[_Unit]:
    units: list[_Unit] = []
    section: str | None = None
    for page in pages:
        for paragraph in page.text.split("\n\n"):
            paragraph = paragraph.strip()
            if not paragraph:
                continue
            heading = looks_like_heading(paragraph)
            if heading:
                section = paragraph
            if len(paragraph) <= chunk_size:
                units.append(_Unit(paragraph, page.number, "\n\n", heading, section))
            else:
                for j, piece in enumerate(_split_long_paragraph(paragraph, chunk_size)):
                    units.append(_Unit(piece, page.number, "\n\n" if j == 0 else " ", False, section))
    return units


def _length(units: list[_Unit]) -> int:
    if not units:
        return 0
    return sum(len(u.text) for u in units) + sum(len(u.sep) for u in units[1:])


def _tail_overlap(units: list[_Unit], overlap: int) -> list[_Unit]:
    """Trailing units of the previous chunk to repeat at the start of the next one."""
    if overlap <= 0 or not units:
        return []
    picked: list[_Unit] = []
    total = 0
    for unit in reversed(units):
        cost = len(unit.text) + (len(picked[0].sep) if picked else 0)
        if total + cost > overlap:
            break
        picked.insert(0, unit)
        total += cost
    if picked:
        return picked
    # Even the last unit is bigger than the overlap budget: repeat only its tail,
    # starting at a word boundary.
    last = units[-1]
    tail = last.text[-overlap:]
    space = tail.find(" ")
    if 0 <= space < len(tail) - 1:
        tail = tail[space + 1 :]
    tail = tail.strip()
    return [_Unit(tail, last.page, " ", False, last.section)] if tail else []


def _make_chunk(index: int, units: list[_Unit], fresh_start: int) -> TextChunk:
    text = units[0].text + "".join(u.sep + u.text for u in units[1:])
    pages = [u.page for u in units]
    # Label with the section of the first *new* unit; overlap units may belong to the previous section.
    return TextChunk(index, text, min(pages), max(pages), units[fresh_start].section)


def chunk_pages(pages: list[Page], chunk_size: int, chunk_overlap: int) -> list[TextChunk]:
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")
    if not 0 <= chunk_overlap < chunk_size:
        raise ValueError("chunk_overlap must be >= 0 and smaller than chunk_size")

    chunks: list[TextChunk] = []
    current: list[_Unit] = []
    fresh_start = 0  # index in `current` where units not yet emitted in any chunk begin

    for unit in _build_units(pages, chunk_size):
        if current and _length([*current, unit]) > chunk_size:
            body, carry = current, []
            # Keep a heading with the text it introduces (only if that still fits).
            if len(body) - fresh_start >= 2 and body[-1].heading and _length([body[-1], unit]) <= chunk_size:
                carry, body = [body[-1]], body[:-1]
            chunks.append(_make_chunk(len(chunks), body, fresh_start))

            overlap = _tail_overlap(body, chunk_overlap)
            while overlap and _length([*overlap, *carry, unit]) > chunk_size:
                overlap.pop(0)  # drop the oldest overlap unit until the new unit fits
            current = [*overlap, *carry]
            fresh_start = len(overlap)
        current.append(unit)

    if len(current) > fresh_start:  # skip a tail that would only repeat overlap text
        chunks.append(_make_chunk(len(chunks), current, fresh_start))
    return chunks
