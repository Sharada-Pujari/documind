"""Tokenisation for keyword (BM25) search.

Deliberately simple and deterministic so scores can be explained and tested by hand:

* Unicode-normalise (NFKC) and lowercase.
* A token is a run of letters/digits. Numbers are kept: in policies, contracts and reports
  "24" or "3" are often the whole answer, and the dense model is weakest on exact numbers.
* Very common English words (stopwords) are dropped: they appear in almost every chunk, so
  they carry no signal and only add noise to BM25.

There is no stemming: "vacations" does not match "vacation". That is a known limitation of
keyword search and one of the reasons it is combined with semantic search (Phase 5).
"""

from __future__ import annotations

import re
import unicodedata

_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)  # letters and digits, no underscore

STOPWORDS: frozenset[str] = frozenset(
    """
    a an and are as at be been but by can could did do does for from had has have how i if in into
    is it its me my no not of on or our she should so than that the their them then there these they
    this to was we were what when where which who whom why will with would you your
    """.split()
)


def tokenize(text: str) -> list[str]:
    """Lowercased content tokens of ``text`` (stopwords removed, duplicates kept)."""
    normalised = unicodedata.normalize("NFKC", text).lower()
    return [t for t in _TOKEN_RE.findall(normalised) if t not in STOPWORDS]
