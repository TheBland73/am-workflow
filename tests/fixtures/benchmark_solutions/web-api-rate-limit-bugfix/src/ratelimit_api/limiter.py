"""Sliding-window rate limiter."""

from __future__ import annotations

import dataclasses
import time
from collections import defaultdict, deque
from collections.abc import Callable


@dataclasses.dataclass(frozen=True, slots=True)
class RateDecision:
    allowed: bool
    remaining: int
    retry_after_s: float


class SlidingWindowLimiter:
    def __init__(
        self, limit: int, window_s: float, *, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._limit = limit
        self._window_s = window_s
        self._clock = clock
        self._buckets: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str) -> RateDecision:
        now = self._clock()
        bucket = self._buckets[key]
        cutoff = now - self._window_s
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= self._limit:
            wait = max(0.0, self._window_s - (now - bucket[0]))
            return RateDecision(allowed=False, remaining=0, retry_after_s=wait)
        bucket.append(now)
        return RateDecision(
            allowed=True, remaining=max(0, self._limit - len(bucket)), retry_after_s=0.0
        )
