"""Two-level send lock for one WebSocket connection.

One connection carries every pane's output frames and every JSON reply and
event, and the websockets protocol allows one writer at a time. With a plain
FIFO lock a JSON reply waits behind every output frame already queued — about
one per streaming pane — so a slow renderer turned a ping into a second.

PriorityLock keeps one writer at a time but hands the lock to a waiting
priority holder before any waiting ordered one. Each level stays FIFO, so the
order within a level never changes: output frames, and JSON that must stay in
line with them (terminal.exit), keep their relative order.
"""
from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

#: Priority holders handed the lock in a row while ordered ones wait, before
#: one ordered holder gets a turn, so a stream of JSON never starves output.
MAX_PRIORITY_RUN = 8


class PriorityLock:
    def __init__(self) -> None:
        self._locked = False
        self._priority: deque[asyncio.Future[None]] = deque()
        self._ordered: deque[asyncio.Future[None]] = deque()
        self._priority_run = 0

    def locked(self) -> bool:
        return self._locked

    @asynccontextmanager
    async def hold(self, *, priority: bool) -> AsyncIterator[None]:
        await self._acquire(priority)
        try:
            yield
        finally:
            self._release()

    async def _acquire(self, priority: bool) -> None:
        if not self._locked:
            self._locked = True
            return
        fut: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        queue = self._priority if priority else self._ordered
        queue.append(fut)
        try:
            await fut
        except asyncio.CancelledError:
            if fut.done() and not fut.cancelled():
                # Handed the lock, then cancelled before running: pass it on.
                self._release()
            elif fut in queue:  # a release may already have skipped it
                queue.remove(fut)
            raise

    def _release(self) -> None:
        # The lock passes straight to the next holder, so nothing can take it
        # between this release and that holder running.
        if self._ordered and self._priority_run >= MAX_PRIORITY_RUN:
            order = (self._ordered, self._priority)
        else:
            order = (self._priority, self._ordered)
        for queue in order:
            while queue:
                fut = queue.popleft()
                if fut.done():
                    continue
                if queue is self._priority and self._ordered:
                    self._priority_run += 1
                else:
                    self._priority_run = 0
                fut.set_result(None)
                return
        self._priority_run = 0
        self._locked = False
