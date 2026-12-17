"""A small in-process sliding-window rate limiter.

Why it exists: ``/auth/login`` can be hammered to guess passwords, and every ``/chat`` call can cost real money
(one or two language-model calls). A limit per user (for model calls) and per client address (for login) caps both.

How it works: for each key we remember the timestamps of its recent allowed requests. A request is allowed if
fewer than ``limit`` of them fall inside the last ``window`` seconds; blocked requests are not recorded, so
waiting actually helps.

Limits, stated plainly:
* State is **per process**. With several workers or replicas each has its own counters, so the effective limit is
  ``limit x workers``. A shared store (Redis) is the production answer; the interface here would not change.
* State is lost on restart.
* Behind a reverse proxy every client shares the proxy's address unless the real client address is forwarded
  (see ``TRUST_PROXY_HEADERS``).
"""

from __future__ import annotations

import math
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable


class SlidingWindowLimiter:
    def __init__(
        self, limit: int, window_seconds: float, *, max_keys: int = 10_000, clock: Callable[[], float] = time.monotonic
    ) -> None:
        if limit < 0 or window_seconds <= 0:
            raise ValueError("limit must be >= 0 and window > 0")
        self.limit = limit
        self.window = window_seconds
        self._max_keys = max_keys
        self._clock = clock
        self._hits: OrderedDict[str, deque[float]] = OrderedDict()
        self._lock = threading.Lock()

    def check(self, key: str) -> float | None:
        """``None`` if the request is allowed (and counted); otherwise the seconds to wait before retrying.
        A limit of 0 disables limiting."""
        if self.limit == 0:
            return None
        now = self._clock()
        cutoff = now - self.window
        with self._lock:
            hits = self._hits.get(key)
            if hits is None:
                hits = self._hits[key] = deque()
                self._evict(cutoff)
            else:
                self._hits.move_to_end(key)
            while hits and hits[0] <= cutoff:
                hits.popleft()
            if len(hits) >= self.limit:
                return max(0.0, hits[0] + self.window - now)
            hits.append(now)
            return None

    def _evict(self, cutoff: float) -> None:
        """Keep memory bounded: forget keys whose every hit has expired, then the least recently used."""
        if len(self._hits) <= self._max_keys:
            return
        for k in [k for k, h in self._hits.items() if not h or h[-1] <= cutoff]:
            del self._hits[k]
        while len(self._hits) > self._max_keys:
            self._hits.popitem(last=False)


def retry_after_header(seconds: float) -> str:
    return str(max(1, math.ceil(seconds)))


class RateLimits:
    """Named limiters (``login``, ``llm`` ...), rebuilt if the configured limit changes."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._limiters: dict[str, SlidingWindowLimiter] = {}
        self._lock = threading.Lock()

    def check(self, name: str, key: str, limit: int, window_seconds: float = 60.0) -> float | None:
        with self._lock:
            limiter = self._limiters.get(name)
            if limiter is None or limiter.limit != limit or limiter.window != window_seconds:
                limiter = self._limiters[name] = SlidingWindowLimiter(limit, window_seconds, clock=self._clock)
        return limiter.check(key)
