"""A very small in-memory rate limiter.

Simple sliding window — per IP we keep a list of the last
``timestamps`` and drop everything outside the window. That's enough
for the only rate-limited route (``/identity/register``), which will
see a handful of requests per minute.

For a multi-worker deployment this would need to move to Redis or
similar; for a single-worker container, in-memory is correct.
"""
from __future__ import annotations

import threading
import time
from collections import deque


class RateLimiter:
    def __init__(self, *, max_per_minute: int, max_keys: int = 10_000) -> None:
        self._max = max_per_minute
        self._max_keys = max(1, int(max_keys))
        self._buckets: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def _evict_expired(self, cutoff: float) -> None:
        stale = [k for k, q in self._buckets.items() if not q or q[-1] < cutoff]
        for k in stale:
            del self._buckets[k]

    def allow(self, key: str) -> bool:
        """``True`` if the request may pass now, ``False`` otherwise."""
        now = time.monotonic()
        cutoff = now - 60.0
        with self._lock:
            bucket = self._buckets.get(key)
            if bucket is not None:
                while bucket and bucket[0] < cutoff:
                    bucket.popleft()
                if not bucket:
                    del self._buckets[key]
                    bucket = None
            if bucket is None:
                if len(self._buckets) >= self._max_keys:
                    self._evict_expired(cutoff)
                while len(self._buckets) >= self._max_keys:
                    oldest_key = next(iter(self._buckets))
                    del self._buckets[oldest_key]
                bucket = deque()
                self._buckets[key] = bucket
            if len(bucket) >= self._max:
                return False
            bucket.append(now)
            return True
