from __future__ import annotations

import pytest

from app.services.extraction_service import (
    PAGE_BASIS_ESTIMATED,
    PAGE_BASIS_NATIVE,
    ExtractionError,
    extract,
)
from tests.helpers import make_docx, make_pdf


def test_pdf_text_is_extracted_per_page_with_real_page_numbers(tmp_path):
    path = tmp_path / "policy.pdf"
    make_pdf(["Annual leave is 24 days.", "Sick leave is 12 days.", "Maternity leave is 26 weeks."], path=path)

    result = extract(path, "pdf")

    assert result.page_basis == PAGE_BASIS_NATIVE
    assert [p.number for p in result.pages] == [1, 2, 3]
    assert "24 days" in result.pages[0].text
    assert "12 days" in result.pages[1].text
    assert "26 weeks" in result.pages[2].text
    assert "12 days" not in result.pages[0].text  # text is attributed to the right page


def test_pdf_paragraph_blocks_are_separated(tmp_path):
    path = tmp_path / "p.pdf"
    make_pdf(["First paragraph here.\n\n\nSecond paragraph here."], path=path)
    text = extract(path, "pdf").pages[0].text
    assert "First paragraph here." in text and "Second paragraph here." in text


def test_pdf_with_only_images_or_blank_pages_is_rejected_with_clear_message(tmp_path):
    path = tmp_path / "blank.pdf"
    make_pdf(["", ""], path=path)
    with pytest.raises(ExtractionError, match="No extractable text"):
        extract(path, "pdf")


def test_password_protected_pdf_is_rejected(tmp_path):
    path = tmp_path / "locked.pdf"
    make_pdf(["Secret text"], password="hunter2", path=path)
    with pytest.raises(ExtractionError, match="password"):
        extract(path, "pdf")


def test_corrupt_pdf_is_rejected_without_leaking_internals(tmp_path):
    path = tmp_path / "bad.pdf"
    path.write_bytes(b"%PDF-1.7\nthis is not really a pdf")
    with pytest.raises(ExtractionError, match="could not be opened"):
        extract(path, "pdf")


def test_docx_paragraphs_tables_and_explicit_page_breaks(tmp_path):
    path = tmp_path / "doc.docx"
    path.write_bytes(
        make_docx(
            ["Intro paragraph.", "End of first page."],
            table=[["Leave type", "Days"], ["Annual", "24"]],
            page_break_after={1},
        )
    )
    result = extract(path, "docx")

    assert result.page_basis == PAGE_BASIS_ESTIMATED
    assert len(result.pages) == 2
    assert "End of first page." in result.pages[0].text
    assert "Leave type | Days" in result.pages[1].text
    assert "Annual | 24" in result.pages[1].text


def test_docx_long_content_is_grouped_into_estimated_pages(tmp_path):
    path = tmp_path / "long.docx"
    path.write_bytes(make_docx([f"Paragraph {i}. " + "filler " * 30 for i in range(30)]))
    result = extract(path, "docx", pseudo_page_chars=1000)
    assert len(result.pages) > 3


def test_corrupt_docx_is_rejected(tmp_path):
    path = tmp_path / "bad.docx"
    path.write_bytes(b"PK\x03\x04 not a real docx")
    with pytest.raises(ExtractionError):
        extract(path, "docx")


def test_txt_utf8_and_cp1252_decoding(tmp_path):
    utf8 = tmp_path / "a.txt"
    utf8.write_text("Caf\u00e9 policy \u2013 effective 2024", encoding="utf-8")
    assert "Caf\u00e9 policy" in extract(utf8, "txt").pages[0].text

    legacy = tmp_path / "b.txt"
    legacy.write_bytes("Caf\u00e9 r\u00e9sum\u00e9 \u2013 notes".encode("cp1252"))
    assert "Caf\u00e9 r\u00e9sum\u00e9" in extract(legacy, "txt").pages[0].text


def test_txt_form_feed_creates_pages(tmp_path):
    path = tmp_path / "paged.txt"
    path.write_text("Page one text.\fPage two text.\fPage three text.", encoding="utf-8")
    result = extract(path, "txt")
    assert [p.number for p in result.pages] == [1, 2, 3]
    assert "Page two text." in result.pages[1].text


def test_empty_txt_is_rejected(tmp_path):
    path = tmp_path / "empty.txt"
    path.write_text("   \n\n  ", encoding="utf-8")
    with pytest.raises(ExtractionError, match="No extractable text"):
        extract(path, "txt")


def test_unsupported_type_is_rejected(tmp_path):
    path = tmp_path / "x.exe"
    path.write_bytes(b"MZ")
    with pytest.raises(ExtractionError, match="Unsupported"):
        extract(path, "exe")
