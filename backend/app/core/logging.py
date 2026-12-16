"""Logging setup.

Privacy rule for the whole code base: log identifiers, counts and timings, never
document text, user queries or LLM answers. Uploaded documents may be confidential.
"""

from __future__ import annotations

import logging

_LOG_FORMAT = "%(asctime)s %(levelname)-8s %(name)s: %(message)s"


def configure_logging(level: int = logging.INFO) -> None:
    logging.basicConfig(level=level, format=_LOG_FORMAT, force=True)
    # Third-party libraries can log request URLs/bodies at DEBUG; keep them quiet.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
