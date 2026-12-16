from __future__ import annotations

from app.utils.pages import Page
from app.utils.text_cleaner import clean_pages, clean_text


def test_rejoins_hard_wrapped_lines():
    assert clean_text("This sentence was\nwrapped by the\nPDF layout.") == "This sentence was wrapped by the PDF layout."


def test_blank_lines_separate_paragraphs():
    assert clean_text("First paragraph.\n\n\n\nSecond paragraph.") == "First paragraph.\n\nSecond paragraph."


def test_repairs_hyphenated_line_breaks():
    assert clean_text("The calen-\ndar year starts in January.") == "The calendar year starts in January."


def test_keeps_real_hyphen_before_capital_letter():
    # "Anglo-\nSaxon" is a genuine hyphenated name, not a soft line-break hyphen.
    assert "Anglo-" in clean_text("An Anglo-\nSaxon rule applies.")


def test_list_items_stay_on_their_own_lines():
    text = "Documents required:\n- Passport copy\n- Address proof\n1. Signed form"
    parts = clean_text(text).split("\n\n")
    assert parts == ["Documents required:", "- Passport copy", "- Address proof", "1. Signed form"]


def test_heading_directly_above_body_is_not_merged():
    text = "1. Annual Leave\nEmployees receive 24 days of leave."
    assert clean_text(text).split("\n\n") == ["1. Annual Leave", "Employees receive 24 days of leave."]


def test_normalises_unicode_and_removes_control_characters():
    # "\ufb01" is the "fi" ligature, \u00a0 a non-breaking space, \x00 a NUL byte.
    assert clean_text("of\ufb01ce\u00a0hours\x00 apply") == "office hours apply"


def test_collapses_repeated_spaces_and_tabs():
    assert clean_text("a   b\t\tc") == "a b c"


def _doc(n_pages: int, body="Body text number {i} is here."):
    return [
        Page(i, f"Acme Corp - HR Policy\n\n{body.format(i=i)}\n\nPage {i} of {n_pages}")
        for i in range(1, n_pages + 1)
    ]


def test_removes_repeated_headers_and_page_numbers():
    cleaned = clean_pages(_doc(4))
    for page in cleaned:
        assert "Acme Corp" not in page.text
        assert "Page " not in page.text
        assert "Body text number" in page.text


def test_does_not_remove_repeated_text_in_the_middle_of_a_page():
    # The repeated line is the 3rd of 5 lines: outside the top-2 / bottom-2 "edge" zone.
    pages = [
        Page(i, f"Intro line {i}\n\nSecond line {i}\n\nAcme Corp - HR Policy\n\nFourth line {i}\n\nFinal line {i}")
        for i in range(1, 5)
    ]
    cleaned = clean_pages(pages)
    assert all("Acme Corp - HR Policy" in p.text for p in cleaned)


def test_short_documents_keep_their_headers():
    # With fewer than three pages there is not enough evidence that a line is boilerplate.
    cleaned = clean_pages(_doc(2))
    assert "Acme Corp" in cleaned[0].text


def test_bare_page_numbers_are_removed_even_in_short_documents():
    cleaned = clean_pages([Page(1, "Real content here.\n\n- 1 -")])
    assert cleaned[0].text == "Real content here."


def test_empty_pages_are_dropped_but_numbers_are_preserved():
    cleaned = clean_pages([Page(1, "First page text."), Page(2, "   \n "), Page(3, "Third page text.")])
    assert [p.number for p in cleaned] == [1, 3]
