"""Sliding counters for things that cost money or help an attacker guess (SMS codes, PIN tries per network...)."""
from __future__ import annotations

import time

from django.core.cache import cache

from apps.core.errors import BilyonError


def hit(bucket: str, limit: int, window: int, message: str = "Too many attempts. Try again later.",
        code: str = "RATE_LIMITED") -> int:
    """Count one event; raise once `limit` is passed inside the window. Returns the count so far."""
    slot = int(time.time()) // window
    key = f"thr:{bucket}:{window}:{slot}"
    cache.add(key, 0, timeout=window + 60)
    try:
        n = cache.incr(key)
    except ValueError:  # evicted between add and incr
        cache.set(key, 1, timeout=window + 60)
        n = 1
    if n > limit:
        raise BilyonError(message, code=code, status_code=429,
                          detail={"retry_after": window - int(time.time()) % window})
    return n
