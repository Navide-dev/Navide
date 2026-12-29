"""Event-loop stall detector.

Background (issue #24): a blocking syscall on a stalled cloud-sync mount froze
the whole backend for minutes, and the only way to see it was ``sample(1)`` on
a live process. A watchdog that logs the loop thread's stack the moment it
stops turning makes the same class of bug diagnosable in seconds.

The shape is forced by the failure it watches for: a watchdog implemented as an
asyncio task alone can never report a stall, because it is blocked by the very
thing it should describe. So the work is split — a task on the loop only stamps
a monotonic timestamp, and a separate daemon thread (still running while the
loop is wedged) decides that the stamp has gone stale and captures the loop
thread's stack via ``sys._current_frames()``.

Stdlib only — no new dependency to carry through PyInstaller.
"""

from __future__ import annotations

import asyncio
import gc
import logging
import os
import sys
import threading
import time
import traceback
from collections import Counter, deque
from collections.abc import Callable
from typing import Any

log = logging.getLogger("agent_team_backend.loop_watchdog")

#: Called from the watcher thread with a stall's length once the loop turns
#: again (on_recovery). A listener must not block, and must hand anything that
#: touches loop state to the loop (call_soon_threadsafe).
_recovery_listeners: list[Callable[[float], None]] = []

#: How often the loop-side task refreshes its liveness stamp, and how often the
#: watcher thread checks it. Cheap: one monotonic() plus a sleep.
TICK_INTERVAL_S = 0.5

#: A stamp older than this means the loop is wedged, not merely busy. Well above
#: the tick interval so ordinary scheduling jitter never trips it.
STALL_THRESHOLD_S = 2.0

#: A garbage collection at least this long is logged on its own: it stops every
#: thread, the watcher too, so the stall it causes can go unseen.
GC_SLOW_S = 0.2

#: Innermost frames shown of each thread but the loop's.
_OTHER_FRAMES = 4

#: How long stop() waits for the watcher thread to notice the stop request.
_JOIN_TIMEOUT_S = 5.0


class _LoopWatchdog:
    def __init__(self) -> None:
        self._last_tick = 0.0
        self._loop_thread_id: int | None = None
        self._stop_requested = threading.Event()
        self._thread: threading.Thread | None = None
        self._task: asyncio.Task[None] | None = None
        self._gc_began = 0.0
        #: (generation, seconds) of each collection the watcher has not read yet.
        self._gc_runs: deque[tuple[int, float]] = deque(maxlen=10_000)

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        if self._thread is not None:
            return
        self._last_tick = time.monotonic()
        self._loop_thread_id = None
        self._stop_requested.clear()
        self._gc_runs.clear()
        self._gc_began = time.perf_counter()
        gc.callbacks.append(self._on_gc)
        self._task = loop.create_task(self._tick_loop())
        self._thread = threading.Thread(
            target=self._watch, name="loop-watchdog", daemon=True
        )
        self._thread.start()

    async def stop(self) -> None:
        # stop() runs on the loop, so the loop is turning: stamp that before
        # the tick task is cancelled, for the watcher's last look.
        self._last_tick = time.monotonic()
        self._stop_requested.set()
        task, thread = self._task, self._thread
        self._task, self._thread = None, None
        if task is not None:
            task.cancel()
        if thread is not None:
            await asyncio.to_thread(thread.join, _JOIN_TIMEOUT_S)
        if self._on_gc in gc.callbacks:
            gc.callbacks.remove(self._on_gc)

    # ───────────────────────── garbage collection ─────────────────────────

    def _on_gc(self, phase: str, info: dict[str, Any]) -> None:
        """Keeps numbers only. Never logs: a collection can start inside the
        logging lock, on any thread. The watcher writes them out later."""
        if phase == "start":
            self._gc_began = time.perf_counter()
        else:
            self._gc_runs.append((info["generation"], time.perf_counter() - self._gc_began))

    def _take_gc_runs(self) -> list[tuple[int, float]]:
        """The collections since the last call; the slow ones are logged."""
        runs = [self._gc_runs.popleft() for _ in range(len(self._gc_runs))]
        slow = [run for run in runs if run[1] >= GC_SLOW_S]
        if slow:
            log.info("slow garbage collection: %s", _gc_words(slow))
        return runs

    # ───────────────────────────── loop side ──────────────────────────────

    async def _tick_loop(self) -> None:
        """Stamp liveness from the loop thread. Never logs — it cannot: while
        the loop is stalled this coroutine is exactly what is not running."""
        self._loop_thread_id = threading.get_ident()
        try:
            while not self._stop_requested.is_set():
                self._last_tick = time.monotonic()
                await asyncio.sleep(TICK_INTERVAL_S)
        except asyncio.CancelledError:
            pass

    # ──────────────────────────── watcher side ────────────────────────────

    def _watch(self) -> None:
        """Watch the stamp from a plain thread, which keeps running while the
        loop is blocked. One WARNING per stall episode, re-armed on recovery."""
        stall_started_at: float | None = None
        # Tell a wedged loop from a process that is not running at all (a
        # starved VM: the 0.2.37 Windows check saw a 30.9 s "stall" with the
        # loop in a non-blocking recv). A late previous check means this
        # thread did not run either; process CPU near zero over the stall
        # means no thread did.
        previous_check = time.monotonic()
        healthy_cpu = stall_cpu = time.process_time()
        # Since the loop last turned: a stall counts as one only past the
        # threshold, and what was collected before that belongs to it too.
        gc_runs: list[tuple[int, float]] = []
        runs_since: float | None = None
        while not self._stop_requested.wait(TICK_INTERVAL_S):
            now = time.monotonic()
            last_tick = self._last_tick
            stalled_for = now - last_tick
            if self._stop_requested.is_set():
                # stop() landed after the poll timed out: the tick task is
                # cancelled and the stamp ages without the loop stalling.
                break
            if stall_started_at is None and last_tick != runs_since:
                gc_runs, runs_since = [], last_tick
            gc_runs += self._take_gc_runs()
            if stalled_for >= STALL_THRESHOLD_S:
                if stall_started_at is None:
                    stall_started_at = last_tick
                    stall_cpu = healthy_cpu  # as of the last check the loop was turning
                    log.warning(
                        "event loop stalled for %.1fs (watchdog's previous check %.1fs earlier)"
                        " — loop thread stack:\n%s",
                        stalled_for, now - previous_check, self._loop_stack(),
                    )
                    log.info("other threads during that stall:\n%s", self._other_threads())
            elif stall_started_at is not None:
                log.warning(
                    "event loop recovered after %.1fs stalled (process CPU %.1fs), garbage collection: %s",
                    last_tick - stall_started_at, time.process_time() - stall_cpu, _gc_words(gc_runs),
                )
                _tell_recovery(last_tick - stall_started_at)
                stall_started_at = None
                gc_runs = []
            if stall_started_at is None:
                healthy_cpu = time.process_time()
            previous_check = now
        # A stop can land between the loop turning again and the next poll, so
        # settle a pending stall here rather than dropping the recovery report.
        # Any stamp newer than the stall means the loop turned again; the
        # stamp's age says only how late this thread woke up.
        if stall_started_at is not None:
            gc_runs += self._take_gc_runs()
            last_tick = self._last_tick
            if last_tick > stall_started_at:
                log.warning(
                    "event loop recovered after %.1fs stalled (process CPU %.1fs), garbage collection: %s",
                    last_tick - stall_started_at, time.process_time() - stall_cpu, _gc_words(gc_runs),
                )
                _tell_recovery(last_tick - stall_started_at)

    def _loop_stack(self) -> str:
        thread_id = self._loop_thread_id
        if thread_id is None:
            return "<loop thread not identified yet>"
        frame = sys._current_frames().get(thread_id)
        if frame is None:
            return "<loop thread frame unavailable>"
        return "".join(traceback.format_stack(frame))

    def _other_threads(self) -> str:
        """Where every thread but the loop's and this one is, innermost frame
        first: file names, functions and line numbers only, never a value or a
        thread's name. Threads at the same place share a line."""
        places: Counter[str] = Counter()
        for thread_id, top in sys._current_frames().items():
            if thread_id in (self._loop_thread_id, threading.get_ident()):
                continue
            frame, at = top, []
            while frame is not None and len(at) < _OTHER_FRAMES:
                code = frame.f_code
                at.append(f"{os.path.basename(code.co_filename)}:{frame.f_lineno} {code.co_name}")
                frame = frame.f_back
            places[" < ".join(at)] += 1
        return "\n".join(f"  {count}x {place}" for place, count in places.most_common()) or "  none"


def _gc_words(runs: list[tuple[int, float]]) -> str:
    if not runs:
        return "none"
    generation, longest = max(runs, key=lambda run: run[1])
    return (f"times={len(runs)} total={sum(seconds for _, seconds in runs):.2f}s"
            f" longest={longest:.2f}s (generation {generation})")


def _tell_recovery(stalled_s: float) -> None:
    for listener in list(_recovery_listeners):
        try:
            listener(stalled_s)
        except Exception as err:  # noqa: BLE001 — the watcher must survive a listener
            log.warning("loop watchdog: recovery listener failed: %s", err)


def on_recovery(listener: Callable[[float], None]) -> None:
    """Call ``listener(stalled_seconds)`` from the watcher thread each time the
    loop recovers from a stall."""
    if listener not in _recovery_listeners:
        _recovery_listeners.append(listener)


_watchdog = _LoopWatchdog()


def start(loop: asyncio.AbstractEventLoop) -> None:
    """Begin watching *loop*. Idempotent while already running."""
    _watchdog.start(loop)


async def stop() -> None:
    """Stop the tick task and join the watcher thread."""
    await _watchdog.stop()
