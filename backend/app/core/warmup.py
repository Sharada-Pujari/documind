"""Load the ML models in the background at startup.

The embedding model and the reranker are loaded lazily, which costs the *first* request after a restart
many seconds (measured here: about 24 s for the embedder, 7 s for the reranker). Warming them on a
background thread right after the server starts moves that cost out of the first user's request.
The server accepts requests immediately; a request that arrives mid-warm-up simply waits on the same
lock the model loader already uses, exactly as it would have without warm-up.
"""

from __future__ import annotations

import logging
import threading
import time

from app.core.config import Settings
from app.services.embedding_service import Embedder, get_embedder
from app.services.reranker_service import Reranker, get_reranker

logger = logging.getLogger(__name__)


def warm_models(embedder: Embedder, reranker: Reranker) -> None:
    """Run one tiny inference on each model. Never raises: a missing model must not stop the API,
    and the error is surfaced (safely) when a request actually needs the model."""
    for label, call in (
        ("embedding model", lambda: embedder.embed_documents(["warm-up"])),
        ("reranker", lambda: reranker.score("warm-up", ["warm-up"])),
    ):
        started = time.perf_counter()
        try:
            call()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Warm-up of the %s failed (%s); it will load on first use", label, type(exc).__name__)
        else:
            logger.info("Warmed the %s in %.1f s", label, time.perf_counter() - started)


def start_warmup(settings: Settings) -> threading.Thread | None:
    if not settings.warmup_models:
        return None
    thread = threading.Thread(
        target=warm_models, args=(get_embedder(settings), get_reranker(settings)), name="model-warmup", daemon=True
    )
    thread.start()
    return thread
