"""Per-learner rate limiting (token bucket).

The in-memory implementation is correct for a single process. When running
several replicas, swap it for a Redis implementation of the same interface so
all instances share the buckets.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Protocol


class RateLimiter(Protocol):
    async def acquire(self, key: str) -> float:
        """Take one token. Returns 0 if allowed, else seconds to wait before retrying."""
        ...


@dataclass
class _Bucket:
    tokens: float
    updated: float


class InMemoryTokenBucket:
    def __init__(self, per_minute: int, burst: int | None = None, max_keys: int = 10_000) -> None:
        self.rate = per_minute / 60.0
        self.capacity = float(burst or per_minute)
        self.max_keys = max_keys
        self._buckets: dict[str, _Bucket] = {}
        self._lock = asyncio.Lock()

    async def acquire(self, key: str) -> float:
        if self.rate <= 0:
            return 0.0
        now = time.monotonic()
        async with self._lock:
            bucket = self._buckets.get(key)
            if bucket is None:
                if len(self._buckets) >= self.max_keys:
                    self._evict_oldest()
                bucket = _Bucket(tokens=self.capacity, updated=now)
                self._buckets[key] = bucket
            bucket.tokens = min(self.capacity, bucket.tokens + (now - bucket.updated) * self.rate)
            bucket.updated = now
            if bucket.tokens >= 1:
                bucket.tokens -= 1
                return 0.0
            return (1 - bucket.tokens) / self.rate

    def _evict_oldest(self) -> None:
        oldest = min(self._buckets, key=lambda k: self._buckets[k].updated)
        del self._buckets[oldest]
