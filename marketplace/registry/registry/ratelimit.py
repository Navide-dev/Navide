"""Sliding-window rate limits: website writes per member, failed App sign-in
exchanges per visitor address.

In memory: the registry runs as one uvicorn worker (deploy/entrypoint.sh), and
a restart only forgives a burst. Durable per-member caps (one rating per
extension, one open report per extension) are enforced by the database.

Keys may be visitor addresses, so none is kept as given: an entry is filed
under a hash keyed with a random value made at start, held only here and never
written or logged. Entries leave once their window has passed (checked on every
call), and their number is capped.
"""

from __future__ import annotations

import hashlib
import secrets
import threading
from collections import deque

MAX_KEYS = 10_000


class SlidingWindowLimiter:
    def __init__(self, limit: int, window_seconds: float, max_keys: int = MAX_KEYS) -> None:
        self.limit = limit
        self.window_seconds = window_seconds
        self.max_keys = max_keys
        self._secret = secrets.token_bytes(32)
        # Ordered by each entry's latest hit, oldest first.
        self._hits: dict[bytes, deque[float]] = {}
        self._lock = threading.Lock()

    def _entry(self, key: str) -> bytes:
        return hashlib.blake2b(key.encode(), key=self._secret, digest_size=16).digest()

    def _forget_expired(self, now: float) -> None:
        while self._hits:
            entry = next(iter(self._hits))
            if self._hits[entry][-1] > now - self.window_seconds:
                return
            del self._hits[entry]

    def exceeded(self, key: str, now: float) -> bool:
        """Whether `key` is at the limit, without recording a hit (for limits
        that count only failures but refuse every request once reached)."""
        with self._lock:
            self._forget_expired(now)
            hits = self._hits.get(self._entry(key))
            if hits is None:
                return False
            while hits and hits[0] <= now - self.window_seconds:
                hits.popleft()
            return len(hits) >= self.limit

    def allow(self, key: str, now: float) -> bool:
        """Record a hit for `key` and return True, or False when over the limit."""
        with self._lock:
            self._forget_expired(now)
            entry = self._entry(key)
            hits = self._hits.get(entry, deque())
            while hits and hits[0] <= now - self.window_seconds:
                hits.popleft()
            if len(hits) >= self.limit:
                return False
            hits.append(now)
            self._hits.pop(entry, None)
            self._hits[entry] = hits
            if len(self._hits) > self.max_keys:
                del self._hits[next(iter(self._hits))]
            return True
