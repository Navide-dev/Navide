"""#983: an inotify overflow must not re-walk the tree on the reader thread,
nor keep re-walking while overflows repeat, and watches must not grow with
the number of Codex pane homes."""

from __future__ import annotations

import logging
import os
import sys
import time
from pathlib import Path

import pytest

from agent_team_backend import fs_observer
from agent_team_backend.fs_observer import (
    BASE_DELAY_S,
    MAX_DELAY_S,
    QUIET_RESET_S,
    OverflowRewalkScheduler,
    add_missing_watches,
    collect_dirs,
)


class _FakeTimer:
    def __init__(self, delay: float, fn) -> None:
        self.delay = delay
        self.fn = fn
        self.started = False
        self.cancelled = False

    def start(self) -> None:
        self.started = True

    def cancel(self) -> None:
        self.cancelled = True


def _scheduler(walks: list[int], now: list[float]):
    timers: list[_FakeTimer] = []

    def factory(delay: float, fn) -> _FakeTimer:
        timers.append(_FakeTimer(delay, fn))
        return timers[-1]

    sched = OverflowRewalkScheduler(
        "/tree", lambda: walks.append(1), timer_factory=factory, clock=lambda: now[0]
    )
    return sched, timers


def test_repeated_overflows_coalesce_into_one_backed_off_rewalk(caplog) -> None:
    walks: list[int] = []
    now = [1000.0]
    sched, timers = _scheduler(walks, now)

    with caplog.at_level(logging.WARNING, logger="agent_team_backend.fs_observer"):
        for _ in range(50):
            sched.request()
            now[0] += 0.1

    # Nothing walks on the overflowing (reader) thread.
    assert walks == []
    live = [t for t in timers if not t.cancelled]
    assert len(live) == 1
    assert timers[0].delay == BASE_DELAY_S
    assert live[0].delay == MAX_DELAY_S
    assert "overflowed below /tree" in caplog.text

    live[0].fn()
    assert walks == [1]


def test_backoff_resets_after_a_quiet_period() -> None:
    walks: list[int] = []
    now = [0.0]
    sched, timers = _scheduler(walks, now)

    sched.request()
    timers[-1].fn()
    now[0] += 1
    sched.request()  # soon after: still backing off
    assert timers[-1].delay == BASE_DELAY_S * 2
    timers[-1].fn()

    now[0] += QUIET_RESET_S + 1
    sched.request()
    assert timers[-1].delay == BASE_DELAY_S
    assert walks == [1, 1]


def test_cancel_drops_the_pending_rewalk() -> None:
    walks: list[int] = []
    sched, timers = _scheduler(walks, [0.0])
    sched.request()
    sched.cancel()
    assert timers[0].cancelled


def test_rewalk_of_a_large_tree_only_adds_missing_watches(tmp_path: Path, caplog) -> None:
    root = tmp_path / "tree"
    for i in range(100):
        for j in range(100):
            (root / f"d{i}" / f"e{j}").mkdir(parents=True)
    broot = os.fsencode(root)

    dirs = collect_dirs(broot)
    assert len(dirs) == 1 + 100 + 100 * 100

    watched: set[bytes] = set()
    with caplog.at_level(logging.WARNING, logger="agent_team_backend.fs_observer"):
        assert add_missing_watches(broot, dirs, watched, watched.add, 0.0) == len(dirs)
        # A second overflow over an unchanged tree adds nothing.
        assert add_missing_watches(broot, dirs, watched, watched.add, 0.0) == 0
    assert f"{len(dirs)} dir(s)" in caplog.text


def test_collect_dirs_skips_symlinks(tmp_path: Path) -> None:
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real", target_is_directory=True)
    names = {os.path.basename(d) for d in collect_dirs(os.fsencode(tmp_path))}
    assert b"link" not in names and b"real" in names


@pytest.mark.skipif(sys.platform.startswith("linux"), reason="non-Linux path")
def test_non_linux_uses_the_stock_observer() -> None:
    from watchdog.observers import Observer

    assert type(fs_observer.make_observer()) is Observer


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="inotify only")
def test_linux_overflow_does_not_walk_on_the_reader_thread(tmp_path: Path, monkeypatch) -> None:
    from watchdog.events import FileSystemEventHandler

    for i in range(50):
        (tmp_path / f"d{i}").mkdir()
    observer = fs_observer.make_observer()
    assert type(observer).__name__ == "DeferredOverflowObserver"
    observer.schedule(FileSystemEventHandler(), str(tmp_path), recursive=True)
    observer.start()
    try:
        emitter = next(iter(observer.emitters))
        for _ in range(100):
            if emitter._inotify is not None:
                break
            time.sleep(0.02)
        group = emitter._inotify
        walked: list[bytes] = []
        real_walk = os.walk
        monkeypatch.setattr(
            fs_observer.os, "walk", lambda p, **kw: walked.append(p) or real_walk(p, **kw)
        )
        for _ in range(20):
            group.on_queue_overflow()
        assert walked == []
        group._overflow._timer.cancel()
        group._rewalk()
        assert len(walked) == 1
    finally:
        observer.stop()
        observer.join(timeout=2)


class _GrouperWithDiscard:  # watchdog 7.1.0
    def __init__(self) -> None:
        self.discarded = 0

    def discard_pending_events(self) -> None:
        self.discarded += 1


class _GrouperWithoutDiscard:  # watchdog 7.1.1 removed discard_pending_events
    pass


def _fake_inotify_modules(monkeypatch, grouper_cls) -> None:
    """Stand in for watchdog's Linux-only inotify modules, which cannot be
    imported off Linux, with the shape the deferred group relies on."""
    import threading
    import types

    class InotifyWatchGroup:
        path = follow_symlink = is_recursive = _lock = None
        _move_event_grouper = _active_callbacks_by_path = None
        is_active = True

        def __init__(self, fd, path, *, is_recursive, event_mask, follow_symlink) -> None:
            self.path = path
            self.is_recursive = is_recursive
            self.follow_symlink = follow_symlink
            self._lock = threading.Lock()
            self._move_event_grouper = grouper_cls()
            self._active_callbacks_by_path = {path: 1}
            self.added: list[bytes] = []
            self.__post_init__()

        def __post_init__(self) -> None:
            pass

        def on_queue_overflow(self) -> None:
            raise AssertionError("the stock overflow handler walks on the reader thread")

        def deactivate(self) -> None:
            pass

        def _add_callback(self, path: bytes) -> None:
            self.added.append(path)

    class InotifyEmitter:
        pass

    class InotifyObserver:
        def __init__(self) -> None:
            pass

    inotify = types.ModuleType("watchdog.observers.inotify")
    inotify.InotifyWatchGroup = InotifyWatchGroup
    inotify.InotifyEmitter = InotifyEmitter
    inotify.InotifyObserver = InotifyObserver
    grouper = types.ModuleType("watchdog.observers.inotify_move_event_grouper")
    grouper.InotifyMoveEventGrouper = grouper_cls
    monkeypatch.setitem(sys.modules, "watchdog.observers.inotify", inotify)
    monkeypatch.setitem(sys.modules, "watchdog.observers.inotify_move_event_grouper", grouper)
    monkeypatch.setattr(fs_observer.osplat, "watch_rewalks_on_overflow", True)
    monkeypatch.setattr(fs_observer, "_LINUX_OBSERVER_BUILT", False)
    monkeypatch.setattr(fs_observer, "_LINUX_OBSERVER", None)


@pytest.mark.parametrize("grouper_cls", [_GrouperWithDiscard, _GrouperWithoutDiscard])
def test_linux_overflow_defers_the_walk_with_either_watchdog_grouper(
    tmp_path: Path, monkeypatch, grouper_cls, caplog
) -> None:
    from types import SimpleNamespace

    _fake_inotify_modules(monkeypatch, grouper_cls)
    for i in range(50):
        (tmp_path / f"d{i}").mkdir()
    with caplog.at_level(logging.WARNING, logger="agent_team_backend.fs_observer"):
        observer = fs_observer.make_observer()
    assert type(observer).__name__ == "DeferredOverflowObserver"

    emitter = object.__new__(observer._emitter_class)
    emitter._inotify_fd = object()
    emitter.watch = SimpleNamespace(path=str(tmp_path), is_recursive=True, follow_symlink=False)
    emitter.get_event_mask_from_filter = lambda: 0
    emitter.on_thread_start()
    group = emitter._inotify

    walked: list[bytes] = []
    real_walk = os.walk
    monkeypatch.setattr(
        fs_observer.os, "walk", lambda p, **kw: walked.append(p) or real_walk(p, **kw)
    )
    for _ in range(20):
        group.on_queue_overflow()
    assert walked == []
    if grouper_cls is _GrouperWithDiscard:
        assert group._move_event_grouper.discarded == 20
    assert group._overflow._timer is not None
    group._overflow.cancel()
    group._rewalk()
    assert len(walked) == 1
    assert len(group.added) == 50
    assert ("discard_pending_events" in caplog.text) is (grouper_cls is _GrouperWithoutDiscard)
