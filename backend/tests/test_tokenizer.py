from __future__ import annotations

from app.utils.tokenizer import STOPWORDS, tokenize


def test_lowercases_and_splits_on_punctuation():
    assert tokenize("Annual-Leave: 24 days, per YEAR!") == ["annual", "leave", "24", "days", "per", "year"]


def test_numbers_are_kept_because_they_are_often_the_answer():
    assert "24" in tokenize("Employees receive 24 days")
    assert "3" in tokenize("within 3 working days")


def test_stopwords_are_removed_but_duplicates_are_kept_for_term_frequency():
    assert tokenize("the leave and the leave") == ["leave", "leave"]


def test_unicode_is_normalised():
    assert tokenize("ﬁnal") == ["final"]  # the "fi" ligature expands under NFKC
    assert tokenize("Café") == ["café"]


def test_underscore_is_a_separator_and_empty_input_is_empty():
    assert tokenize("sick_leave") == ["sick", "leave"]
    assert tokenize("   ") == []
    assert tokenize("the of and") == []


def test_stopword_list_is_lowercase_and_has_no_content_words():
    assert all(w == w.lower() for w in STOPWORDS)
    assert not STOPWORDS & {"leave", "days", "policy", "sick", "annual"}
