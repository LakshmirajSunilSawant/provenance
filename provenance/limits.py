"""Per-user rate limits (token buckets).

Limits are per process: behind several replicas each one enforces its own, so
the effective limit is the configured one times the replica count. That is
acceptable as a guard against one user flooding uploads or questions; quota
accounting across replicas would need a shared store.

PROVENANCE_RATE_<NAME>=<count>/<seconds>, for example PROVENANCE_RATE_UPLOAD=20/60.
A count of 0 turns the limit off.
"""
from __future__ import annotations

import os
import threading
import time

DEFAULTS = {"upload": "20/60", "ask": "60/60", "document": "60/60"}


class RateLimited(Exception):
    def __init__(self, retry_after: float):
        super().__init__(f"rate limit reached; retry in {retry_after:.0f} s")
        self.retry_after = retry_after


class Limiter:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buckets: dict[tuple[str, str], tuple[float, float]] = {}

    @staticmethod
    def _rule(name: str) -> tuple[int, float]:
        raw = os.environ.get(f"PROVENANCE_RATE_{name.upper()}", DEFAULTS.get(name, "0/60"))
        count, _, seconds = raw.partition("/")
        return int(count), float(seconds or 60)

    def hit(self, name: str, user_id: str) -> None:
        count, seconds = self._rule(name)
        if count <= 0:
            return
        rate = count / seconds
        now = time.monotonic()
        with self._lock:
            tokens, last = self._buckets.get((name, user_id), (float(count), now))
            tokens = min(float(count), tokens + (now - last) * rate)
            if tokens < 1:
                raise RateLimited((1 - tokens) / rate)
            self._buckets[(name, user_id)] = (tokens - 1, now)

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


LIMITER = Limiter()
