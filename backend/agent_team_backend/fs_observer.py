"""watchdog Observer factory with a deferred inotify overflow recovery.

On Linux, watchdog answers an ``IN_Q_OVERFLOW`` by removing every watch of a
recursive group and ``os.walk``-ing its tree again, synchronously on the one
thread that reads the inotify fd (GitHub #983). While that walk runs nothing
drains the kernel queue, so a tree large enough to take longer than the queue
takes to fill overflows again before the walk ends, and the thread re-walks
forever at 100% of a core.

The groups made here do not walk on the reader thread. An overflow only marks
the group; the walk runs later on a timer thread, after a delay that doubles
while overflows keep coming (capped at ``MAX_DELAY_S``), and it adds watches
for directories that have none instead of dropping and re-adding all of them.
Events lost to an overflow are not replayed either way: callers recover them
through their own periodic rescan.

macOS (FSEvents) and Windows (ReadDirectoryChangesW) never re-walk on
overflow, so there the stock Observer is returned unchanged.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable, Container

from watchdog.observers import Observer

from . import osplat

log = logging.getLogger("agent_team_backend.fs_observer")

# First re-walk after an overflow waits this long, so the burst that overflowed
# the queue has drained before the walk adds to the load.
BASE_DELAY_S = 2.0
# Each overflow while a re-walk is pending, or within QUIET_RESET_S of the
# previous one, doubles the delay up to this cap.
MAX_DELAY_S = 60.0
QUIET_RESET_S = 120.0


class OverflowRewalkScheduler:
    """Coalesces overflows into one delayed re-walk, backing off while they repeat.

    ``timer_factory(delay, fn)`` returns an object with start()/cancel()
    (threading.Timer by default); tests pass a fake together with ``clock``.
    """

    def __init__(
        self,
        label: str,
        rewalk: Callable[[], None],
        *,
        timer_factory: Callable[[float, Callable[[], None]], object] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._label = label
        self._rewalk = rewalk
        self._timer_factory = timer_factory or self._thread_timer
        self._clock = clock
        self._lock = threading.Lock()
        self._timer: object | None = None
        self._delay = 0.0
        self._last = float("-inf")
        self._count = 0

    @staticmethod
    def _thread_timer(delay: float, fn: Callable[[], None]) -> threading.Timer:
        timer = threading.Timer(delay, fn)
        timer.daemon = True
        timer.name = "inotify-overflow-rewalk"
        return timer

    def request(self) -> float:
        """Note an overflow; returns the delay before the (single) re-walk."""
        now = self._clock()
        with self._lock:
            if self._timer is not None or now - self._last < QUIET_RESET_S:
                self._delay = min(max(self._delay * 2, BASE_DELAY_S), MAX_DELAY_S)
                self._count += 1
            else:
                self._delay = BASE_DELAY_S
                self._count = 1
            self._last = now
            if self._timer is not None:
                # The queue is still overflowing: push the pending walk back.
                self._timer.cancel()
            delay, count = self._delay, self._count
            timer = self._timer_factory(delay, self._fire)
            self._timer = timer
        log.warning(
            "inotify queue overflowed below %s; events were lost, re-walk in %.0fs "
            "(overflow %d in a row)",
            self._label, delay, count,
        )
        timer.start()
        return delay

    def _fire(self) -> None:
        with self._lock:
            self._timer = None
        self._rewalk()

    def cancel(self) -> None:
        with self._lock:
            timer, self._timer = self._timer, None
        if timer is not None:
            timer.cancel()


def collect_dirs(root: bytes, *, follow_symlink: bool = False) -> list[bytes]:
    """``root`` and every directory below it, symlinks skipped unless followed."""
    dirs = [root]
    for parent, names, _ in os.walk(root, followlinks=follow_symlink):
        for name in names:
            full = os.path.join(parent, name)
            if follow_symlink or not os.path.islink(full):
                dirs.append(full)
    return dirs


def add_missing_watches(
    root: bytes,
    dirs: list[bytes],
    watched: Container[bytes],
    add: Callable[[bytes], None],
    started: float,
) -> int:
    """Add a watch for each of ``dirs`` that has none; returns how many.

    Logs the directories walked and the time since ``started`` (the walk
    included), so an overflow is visible in backend.log (#983)."""
    added = 0
    for d in dirs:
        if d not in watched:
            add(d)
            added += 1
    log.warning(
        "re-walked %s after inotify overflow: %d dir(s) in %.0fms, %d new watch(es)",
        os.fsdecode(root), len(dirs), (time.monotonic() - started) * 1000, added,
    )
    return added


def _build_linux_observer_class() -> type | None:
    """The Linux observer class, or None when watchdog's internals moved.

    The override reaches into watchdog's InotifyWatchGroup; a watchdog release
    that renames what it touches falls back to the stock Observer instead of
    breaking every file watch at start.
    """
    try:
        from watchdog.observers.inotify import (
            InotifyEmitter,
            InotifyObserver,
            InotifyWatchGroup,
        )
        from watchdog.observers.inotify_move_event_grouper import InotifyMoveEventGrouper
    except Exception as err:  # noqa: BLE001 - includes UnsupportedLibcError
        log.warning("deferred inotify overflow recovery unavailable: %s", err)
        return None
    needed = ("on_queue_overflow", "deactivate", "_add_callback", "_move_event_grouper",
              "_lock", "_active_callbacks_by_path", "is_active", "is_recursive", "path",
              "follow_symlink")
    probe = {*dir(InotifyWatchGroup), *getattr(InotifyWatchGroup, "__dataclass_fields__", {})}
    missing = [name for name in needed if name not in probe]
    if missing:
        log.warning("deferred inotify overflow recovery unavailable: watchdog lacks %s", missing)
        return None
    # watchdog 7.1.0 left move-from events queued across an overflow, so the
    # group dropped them itself; 7.1.1 removed discard_pending_events and
    # queues an EventsLostEvent behind them instead, so there is nothing to drop.
    discards_pending = hasattr(InotifyMoveEventGrouper, "discard_pending_events")
    if not discards_pending:
        log.warning(
            "watchdog's InotifyMoveEventGrouper has no discard_pending_events "
            "(removed in watchdog 7.1.1); pending move events are kept across an "
            "inotify overflow and the deferred re-walk still runs"
        )

    class DeferredOverflowWatchGroup(InotifyWatchGroup):
        """InotifyWatchGroup whose overflow recovery runs off the reader thread."""

        def __post_init__(self) -> None:
            self._overflow = OverflowRewalkScheduler(os.fsdecode(self.path), self._rewalk)
            super().__post_init__()

        def on_queue_overflow(self) -> None:
            with self._lock:
                if not self.is_active:
                    return
                if discards_pending:
                    self._move_event_grouper.discard_pending_events()
                if not self.is_recursive:
                    return
            self._overflow.request()

        def _rewalk(self) -> None:
            if not self.is_active:
                return
            started = time.monotonic()
            # Walk without the group lock: on_event takes it on the fd reader
            # thread, and stalling that thread is what overflows the queue.
            try:
                dirs = collect_dirs(self.path, follow_symlink=self.follow_symlink)
            except OSError as err:
                log.warning("re-walk below %s failed: %s", os.fsdecode(self.path), err)
                return
            with self._lock:
                if not self.is_active:
                    return
                add_missing_watches(
                    self.path, dirs, self._active_callbacks_by_path, self._add_callback, started
                )

        def deactivate(self) -> None:
            self._overflow.cancel()
            super().deactivate()

    class DeferredOverflowEmitter(InotifyEmitter):
        def on_thread_start(self) -> None:
            self._inotify = DeferredOverflowWatchGroup(
                self._inotify_fd,
                os.fsencode(self.watch.path),
                is_recursive=self.watch.is_recursive,
                event_mask=self.get_event_mask_from_filter(),
                follow_symlink=self.watch.follow_symlink,
            )

    class DeferredOverflowObserver(InotifyObserver):
        def __init__(self) -> None:
            super().__init__()
            # InotifyObserver owns its inotify fd and hands it to every
            # emitter; only the emitter class differs.
            self._emitter_class = DeferredOverflowEmitter

    return DeferredOverflowObserver


_LINUX_OBSERVER: type | None = None
_LINUX_OBSERVER_BUILT = False


def make_observer():  # noqa: ANN201 - a watchdog BaseObserver
    """A watchdog Observer; on Linux one whose overflow recovery is deferred."""
    global _LINUX_OBSERVER, _LINUX_OBSERVER_BUILT
    if not osplat.watch_rewalks_on_overflow:
        return Observer()
    if not _LINUX_OBSERVER_BUILT:
        _LINUX_OBSERVER = _build_linux_observer_class()
        _LINUX_OBSERVER_BUILT = True
    return _LINUX_OBSERVER() if _LINUX_OBSERVER is not None else Observer()
