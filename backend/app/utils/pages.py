"""Shared value type for extracted text."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Page:
    """Text of one page. For PDFs ``number`` is the real page number; for DOCX/TXT it is
    an *estimated* page (see ``Document.page_basis``)."""

    number: int
    text: str
