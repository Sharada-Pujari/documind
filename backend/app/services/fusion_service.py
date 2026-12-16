"""Reciprocal Rank Fusion (RRF): merge several ranked lists into one.

The problem: semantic search gives cosine similarities (about 0.3 to 0.9), BM25 gives unbounded
scores (0.5 to 15 and beyond), and neither scale means anything to the other. Averaging or adding
the raw scores would let whichever scale is bigger dominate. RRF sidesteps this by ignoring scores
and using only *ranks*:

    rrf(d) = sum over every ranked list r that contains d of   1 / (k + rank_r(d))

* A chunk ranked 1st in one list earns 1/(k+1); ranked 10th earns 1/(k+10): early ranks matter more,
  but the curve is flat enough that a chunk that is *good in both lists* beats one that is
  *excellent in only one*. That agreement is the whole point of hybrid search.
* ``k`` (default 60, from the original paper) controls how flat the curve is. Small k trusts the very
  top ranks; large k treats ranks more equally.
* A chunk missing from a list simply earns nothing from that list. No penalty, no imputed score.

Pure function: no database, no models, no randomness. Ties are broken deterministically.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from app.services.retrieval_service import RetrievedChunk


def reciprocal_rank_fusion(
    rankings: Sequence[Sequence[RetrievedChunk]],
    k: int = 60,
    limit: int | None = None,
) -> list[RetrievedChunk]:
    """Fuse ranked lists (best first) into one list ordered by RRF score, best first.

    Each input list must already be ranked best-first; position (not the ``rank`` attribute) is
    what counts. Chunks are matched across lists by ``chunk_id``. The returned chunks have
    ``retriever="hybrid"``, ``score == fused_score``, fresh 1-based ``rank`` and keep their
    ``dense_rank`` / ``keyword_rank`` provenance from whichever lists contained them.
    """
    if k <= 0:
        raise ValueError("k must be positive")

    fused: dict[str, float] = {}
    merged: dict[str, RetrievedChunk] = {}
    best_position: dict[str, int] = {}  # tie-break: the better of the chunk's positions in any list

    for ranking in rankings:
        for position, chunk in enumerate(ranking, start=1):
            cid = chunk.chunk_id
            fused[cid] = fused.get(cid, 0.0) + 1.0 / (k + position)
            best_position[cid] = min(best_position.get(cid, position), position)
            previous = merged.get(cid)
            merged[cid] = chunk if previous is None else replace(
                previous,
                dense_rank=previous.dense_rank if previous.dense_rank is not None else chunk.dense_rank,
                keyword_rank=previous.keyword_rank if previous.keyword_rank is not None else chunk.keyword_rank,
            )

    ordered = sorted(fused, key=lambda cid: (-fused[cid], best_position[cid], cid))
    if limit is not None:
        ordered = ordered[: max(limit, 0)]
    return [
        replace(merged[cid], score=fused[cid], fused_score=fused[cid], rank=rank, retriever="hybrid")
        for rank, cid in enumerate(ordered, start=1)
    ]
