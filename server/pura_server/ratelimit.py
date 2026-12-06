"""In-process token-bucket rate limiter (single worker deployment)."""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class Limits:
    ingest_per_min: int = 120
    user_per_min: int = 120
    claim_per_min: int = 5
    ingest_fail_per_min: int = 30
    ingest_fail_ip_per_min: int = 90  # all device ids together: unknown ids must not drain cloud reads
    auth_fail_per_min: int = 30
    join_fail_ip_per_min: int = 20
    join_fail_global_per_min: int = 200


class TokenBucketLimiter:
    def __init__(self, now: Callable[[], float] = time.monotonic, max_keys: int = 50_000) -> None:
        self._now = now
        self._buckets: dict[str, tuple[float, float, float, float]] = {}  # tokens, last, cap, rate
        self._lock = threading.Lock()
        self._max_keys = max_keys

    def _refill(self, key: str, per_min: int) -> tuple[float, float]:
        now = self._now()
        cap = float(per_min)
        rate = per_min / 60.0
        tokens, last, _, _ = self._buckets.get(key, (cap, now, cap, rate))
        tokens = min(cap, tokens + (now - last) * rate)
        return tokens, now

    def available(self, key: str, per_min: int) -> float:
        with self._lock:
            return self._refill(key, per_min)[0]

    def take(self, key: str, per_min: int) -> tuple[bool, int]:
        """Consume one token. Returns (allowed, retry_after_seconds)."""
        with self._lock:
            tokens, now = self._refill(key, per_min)
            rate = per_min / 60.0
            if tokens >= 1.0:
                self._buckets[key] = (tokens - 1.0, now, float(per_min), rate)
                self._gc(now)
                return True, 0
            self._buckets[key] = (tokens, now, float(per_min), rate)
            return False, math.ceil((1.0 - tokens) / rate)

    def _gc(self, now: float) -> None:
        if len(self._buckets) <= self._max_keys:
            return
        # Drop buckets that have fully refilled (they carry no information).
        full = [k for k, (t, last, cap, rate) in self._buckets.items() if t + (now - last) * rate >= cap]
        for k in full:
            del self._buckets[k]
