"""Turn an uploaded file into per-page raw text.

PDF pages are real. DOCX and TXT have no dependable page model, so their text is grouped
into *estimated* pages (explicit page breaks respected, otherwise ~``pseudo_page_chars``
characters). ``ExtractionResult.page_basis`` records which kind of page numbers we have,
so the UI/citations can honestly say "p. ~3" instead of implying a printed page number.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from app.utils.pages import Page

PAGE_BASIS_NATIVE = "native"
PAGE_BASIS_ESTIMATED = "estimated"


class ExtractionError(Exception):
    """Raised with a message that is safe to show to the user (never contains file content)."""


@dataclass(frozen=True)
class ExtractionResult:
    pages: list[Page]
    page_basis: str


def extract(path: Path, file_type: str, pseudo_page_chars: int = 3000) -> ExtractionResult:
    if file_type == "pdf":
        result = _extract_pdf(path)
    elif file_type == "docx":
        result = _extract_docx(path, pseudo_page_chars)
    elif file_type == "txt":
        result = _extract_txt(path, pseudo_page_chars)
    else:
        raise ExtractionError(f"Unsupported file type: {file_type}")

    if not any(page.text.strip() for page in result.pages):
        raise ExtractionError(
            "No extractable text found. The document may be scanned or image-only (OCR is not supported)."
        )
    return result


# ------------------------------------------------------------------ PDF
def _extract_pdf(path: Path) -> ExtractionResult:
    import pymupdf  # imported lazily: keeps app start-up fast and tests of other modules light

    try:
        doc = pymupdf.open(path)
    except Exception as exc:  # noqa: BLE001 - library raises several unrelated types
        raise ExtractionError("The PDF could not be opened; it may be corrupt.") from exc

    with doc:
        if doc.needs_pass:
            raise ExtractionError("The PDF is password protected.")
        pages: list[Page] = []
        for number, page in enumerate(doc, start=1):
            # "blocks" mode returns layout blocks (paragraph-like), ordered top-to-bottom,
            # which preserves paragraph structure better than a flat text dump.
            blocks = page.get_text("blocks", sort=True)
            texts = [b[4].strip() for b in blocks if b[6] == 0 and b[4].strip()]  # b[6]==0: text block
            pages.append(Page(number, "\n\n".join(texts)))
    return ExtractionResult(pages, PAGE_BASIS_NATIVE)


# ----------------------------------------------------------------- DOCX
def _extract_docx(path: Path, pseudo_page_chars: int) -> ExtractionResult:
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    try:
        document = Document(str(path))
    except Exception as exc:  # noqa: BLE001
        raise ExtractionError("The DOCX file could not be opened; it may be corrupt.") from exc

    pages: list[Page] = []
    current: list[str] = []
    current_chars = 0

    def flush() -> None:
        nonlocal current, current_chars
        if current:
            pages.append(Page(len(pages) + 1, "\n\n".join(current)))
        current, current_chars = [], 0

    # Walk the body in document order so tables appear where they actually sit.
    for child in document.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            paragraph = Paragraph(child, document)
            text = paragraph.text.strip()
            if text:
                current.append(text)
                current_chars += len(text)
            has_page_break = bool(child.xpath('.//w:br[@w:type="page"]'))
            if has_page_break or current_chars >= pseudo_page_chars:
                flush()
        elif tag == "tbl":
            table = Table(child, document)
            for row in table.rows:
                cells = [c.text.strip() for c in row.cells if c.text.strip()]
                if cells:
                    text = " | ".join(cells)
                    current.append(text)  # one row = one paragraph, so rows stay intact
                    current_chars += len(text)
            if current_chars >= pseudo_page_chars:
                flush()
    flush()
    return ExtractionResult(pages, PAGE_BASIS_ESTIMATED)


# ------------------------------------------------------------------ TXT
def _decode_text(raw: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")  # never fails


def _extract_txt(path: Path, pseudo_page_chars: int) -> ExtractionResult:
    text = _decode_text(path.read_bytes()).replace("\r\n", "\n").replace("\r", "\n")

    # Form-feed characters are a genuine page separator in plain-text exports.
    segments = text.split("\f") if "\f" in text else [text]
    pages: list[Page] = []
    for segment in segments:
        current: list[str] = []
        chars = 0
        for paragraph in segment.split("\n\n"):
            if not paragraph.strip():
                continue
            current.append(paragraph)
            chars += len(paragraph)
            if chars >= pseudo_page_chars:
                pages.append(Page(len(pages) + 1, "\n\n".join(current)))
                current, chars = [], 0
        if current:
            pages.append(Page(len(pages) + 1, "\n\n".join(current)))
    return ExtractionResult(pages, PAGE_BASIS_ESTIMATED)
