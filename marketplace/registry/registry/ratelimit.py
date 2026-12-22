"""Sliding-window rate limits: website writes per member, failed App sign-in
exchanges per visitor address.

In memory: the registry runs as one uvicorn worker (deploy/entrypoint.sh), and
a restart only forgives a burst. Durable per-member caps (one rating per
extension, one open report per extension) are enforced by the database.

Keys may be visitor addresses, so none is kept as given: an entry is filed
under a hash keyed with a random value made at start, held only here and never
written or logged.

Memory is bounded, and no count is dropped before its window has passed, so a
source at the limit stays there however many others come. The first `max_keys`
sources get an entry each. While those are taken, a new source is counted in
two of `shared_cells` cells instead and is at the limit when both are: it is
still counted, but in a very large flood some innocent new sources are held too,
until the window passes. A success never clears a count: a cell also holds
other sources' hits.
"""

from __future__ import annotations

import hashlib
import secrets
import threading
from array import array
from collections import OrderedDict

MAX_KEYS = 10_000
SHARED_CELLS = 65_536
NEVER = float("-inf")


class SlidingWindowLimiter:
    def __init__(
        self, limit: int, window_seconds: float, max_keys: int = MAX_KEYS, shared_cells: int = SHARED_CELLS
    ) -> None:
        self.limit = limit
        self.window_seconds = window_seconds
        self.max_keys = max_keys
        self.shared_cells = shared_cells
        self._secret = secrets.token_bytes(32)
        # Per source, the times of its hits; ordered by latest hit, oldest first.
        # OrderedDict: dropping from the front of a large plain dict is slow.
        self._own: OrderedDict[bytes, array[float]] = OrderedDict()
        # `limit` slots per cell, each the time of a hit: one block of fixed
        # size, made when first needed.
        self._shared: array[float] | None = None
        self._shared_since_sweep = False
        self._lock = threading.Lock()

    def _entry(self, key: str) -> bytes:
        return hashlib.blake2b(key.encode(), key=self._secret, digest_size=16).digest()

    def _cells(self, entry: bytes) -> list[slice]:
        """The slots of the two cells a source shares (one, should both be the same)."""
        numbers = {int.from_bytes(part, "big") % self.shared_cells for part in (entry[:8], entry[8:])}
        return [slice(n * self.limit, (n + 1) * self.limit) for n in numbers]

    def _forget_expired(self, now: float) -> None:
        while self._own:
            oldest = next(iter(self._own))
            if self._own[oldest][-1] > now - self.window_seconds:
                return
            del self._own[oldest]

    def _count(self, entry: bytes, now: float) -> int:
        def recent(hits: array[float]) -> int:
            return sum(hit > now - self.window_seconds for hit in hits)

        if entry in self._own:
            return recent(self._own[entry])
        if self._shared is None:
            return 0
        return min(recent(self._shared[cell]) for cell in self._cells(entry))

    def forget_expired(self, now: float) -> None:
        """Drop everything that has expired. The app calls it on a timer, so
        nothing waits for the next request."""
        with self._lock:
            self._forget_expired(now)
        running = False
        for start in range(0, self.limit * self.shared_cells, 4096):
            with self._lock:  # a part at a time: requests get in between
                if self._shared is None:
                    return
                part = self._shared[start : start + 4096]
                kept = array("d", [hit if hit > now - self.window_seconds else NEVER for hit in part])
                self._shared[start : start + 4096] = kept
                running = running or max(kept) > NEVER
        with self._lock:
            if not running and not self._shared_since_sweep:
                self._shared = None
            self._shared_since_sweep = False

    def exceeded(self, key: str, now: float) -> bool:
        """Whether `key` is at the limit, without recording a hit (for limits
        that count only failures but refuse every request once reached)."""
        with self._lock:
            self._forget_expired(now)
            return self._count(self._entry(key), now) >= self.limit

    def allow(self, key: str, now: float) -> bool:
        """Record a hit for `key` and return True, or False when over the limit."""
        with self._lock:
            self._forget_expired(now)
            entry = self._entry(key)
            count = self._count(entry, now)
            if count >= self.limit:
                return False
            # A source with a running shared count stays there, so an entry that
            # comes free does not start its count again.
            if entry in self._own or (count == 0 and len(self._own) < self.max_keys):
                hits = self._own.setdefault(entry, array("d"))
                if len(hits) >= self.limit:
                    hits.pop(0)
                hits.append(now)
                self._own.move_to_end(entry)
                return True
            if self._shared is None:
                self._shared = array("d", [NEVER]) * (self.limit * self.shared_cells)
            for cell in self._cells(entry):
                oldest = min(range(cell.start, cell.stop), key=self._shared.__getitem__)
                self._shared[oldest] = now
            self._shared_since_sweep = True
            return True
