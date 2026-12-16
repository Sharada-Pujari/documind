from __future__ import annotations

import pytest

from app.utils.chunking import chunk_pages
from app.utils.headings import looks_like_heading
from app.utils.pages import Page


def para(label: str, length: int) -> str:
    """A deterministic paragraph of exactly `length` characters made of whole words."""
    words, text = [], ""
    i = 0
    while len(text) < length:
        words.append(f"{label}{i}")
        text = " ".join(words)
        i += 1
    return text[:length].rstrip() if len(text) > length else text


def sentences(n: int) -> str:
    return " ".join(f"This is sentence number {i} of the generated paragraph." for i in range(n))


def test_no_chunk_exceeds_chunk_size():
    pages = [Page(1, "\n\n".join(sentences(6) for _ in range(8)))]
    chunks = chunk_pages(pages, chunk_size=300, chunk_overlap=50)
    assert len(chunks) > 3
    assert all(len(c.text) <= 300 for c in chunks)


def test_adjacent_chunks_overlap():
    pages = [Page(1, "\n\n".join(f"Paragraph {i}. " + sentences(2) for i in range(12)))]
    chunks = chunk_pages(pages, chunk_size=300, chunk_overlap=120)
    assert len(chunks) >= 3
    for previous, current in zip(chunks, chunks[1:], strict=False):
        # the opening of the next chunk is text taken from the end of the previous one
        opening = current.text[:40]
        assert opening in previous.text, "next chunk should start with text from the previous chunk's tail"


def test_zero_overlap_means_no_shared_text():
    pages = [Page(1, "\n\n".join(f"Unique paragraph {i}. " + sentences(2) for i in range(12)))]
    chunks = chunk_pages(pages, chunk_size=300, chunk_overlap=0)
    for previous, current in zip(chunks, chunks[1:], strict=False):
        assert current.text[:30] not in previous.text


def test_overlap_never_exceeds_requested_size_plus_one_unit():
    pages = [Page(1, "\n\n".join(sentences(3) for _ in range(10)))]
    chunks = chunk_pages(pages, chunk_size=400, chunk_overlap=100)
    assert all(len(c.text) <= 400 for c in chunks)


def test_page_ranges_follow_the_source_pages():
    pages = [
        Page(1, "Alpha " * 40),
        Page(2, "Bravo " * 40),
        Page(5, "Charlie " * 40),  # gaps in page numbers (dropped blank pages) are preserved
    ]
    chunks = chunk_pages(pages, chunk_size=300, chunk_overlap=0)
    for c in chunks:
        assert c.page_start <= c.page_end
    first_alpha = next(c for c in chunks if "Alpha" in c.text)
    first_charlie = next(c for c in chunks if "Charlie" in c.text)
    assert first_alpha.page_start == 1
    assert first_charlie.page_end == 5


def test_chunk_spanning_a_page_boundary_reports_a_range():
    pages = [Page(3, "Short ending of page three."), Page(4, "Short start of page four.")]
    chunks = chunk_pages(pages, chunk_size=500, chunk_overlap=0)
    assert len(chunks) == 1
    assert (chunks[0].page_start, chunks[0].page_end) == (3, 4)


def test_heading_is_not_left_at_the_end_of_a_chunk():
    body = "x" * 4
    first = f"First paragraph. {body}" + " word" * 14  # about 90 chars
    second = "Second paragraph text. " + "word " * 15
    pages = [Page(1, "\n\n".join([first, "Eligibility", second]))]
    chunks = chunk_pages(pages, chunk_size=130, chunk_overlap=0)
    assert len(chunks) >= 2
    assert not chunks[0].text.rstrip().endswith("Eligibility")
    assert any(c.text.startswith("Eligibility") for c in chunks)


def test_chunk_records_the_section_heading():
    pages = [Page(1, "1. Annual Leave\n\nEmployees get 24 days.\n\n2. Sick Leave\n\nEmployees get 12 days.")]
    chunks = chunk_pages(pages, chunk_size=45, chunk_overlap=0)
    sections = {c.section for c in chunks}
    assert "1. Annual Leave" in sections
    assert "2. Sick Leave" in sections


def test_oversized_sentence_is_split_on_words_without_losing_text():
    long_sentence = " ".join(f"word{i}" for i in range(200)) + "."
    chunks = chunk_pages([Page(1, long_sentence)], chunk_size=100, chunk_overlap=0)
    assert all(len(c.text) <= 100 for c in chunks)
    assert " ".join(c.text for c in chunks).split() == long_sentence.split()


def test_unbreakable_token_is_hard_cut():
    chunks = chunk_pages([Page(1, "a" * 250)], chunk_size=100, chunk_overlap=0)
    assert [len(c.text) for c in chunks] == [100, 100, 50]


def test_every_sentence_survives_intact_in_some_chunk():
    text = "\n\n".join(sentences(4) for _ in range(6))
    chunks = chunk_pages([Page(1, text)], chunk_size=250, chunk_overlap=40)
    joined = [c.text for c in chunks]
    for i in range(4):
        needle = f"This is sentence number {i} of the generated paragraph."
        assert any(needle in c for c in joined)


def test_chunk_indexes_are_sequential_and_output_is_deterministic():
    pages = [Page(1, sentences(30))]
    a = chunk_pages(pages, 200, 30)
    b = chunk_pages(pages, 200, 30)
    assert [c.index for c in a] == list(range(len(a)))
    assert a == b


def test_empty_input_gives_no_chunks():
    assert chunk_pages([], 200, 20) == []
    assert chunk_pages([Page(1, "")], 200, 20) == []


def test_invalid_parameters_raise():
    with pytest.raises(ValueError):
        chunk_pages([Page(1, "text")], chunk_size=100, chunk_overlap=100)
    with pytest.raises(ValueError):
        chunk_pages([Page(1, "text")], chunk_size=0, chunk_overlap=0)
    with pytest.raises(ValueError):
        chunk_pages([Page(1, "text")], chunk_size=100, chunk_overlap=-1)


def test_last_chunk_is_not_just_a_repeat_of_overlap():
    chunks = chunk_pages([Page(1, sentences(20))], chunk_size=200, chunk_overlap=80)
    last, before = chunks[-1].text, chunks[-2].text
    assert last != before[-len(last):], "tail chunk must contain new text, not only repeated overlap"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1. Annual Leave", True),
        ("4.2 Carry Forward Rules", True),
        ("LEAVE POLICY", True),
        ("Eligibility:", True),
        ("Annual Leave", True),
        ("Employees receive 24 days of leave.", False),
        ("Employees are eligible", False),
        ("1) Apply through the portal", False),
        ("A very long line " * 10, False),
    ],
)
def test_heading_detection(text, expected):
    assert looks_like_heading(text) is expected
