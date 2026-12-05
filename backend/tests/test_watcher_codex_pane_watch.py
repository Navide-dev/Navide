"""#983: Codex pane homes are watched one live pane at a time, so watches
follow open panes, not every home left in ~/.codex-panes."""

from __future__ import annotations

import asyncio
from pathlib import Path

from agent_team_backend import app as app_module
from agent_team_backend import ws_handlers
from agent_team_backend.log_readers.watcher import LogWatcher


class _Observer:
    def __init__(self) -> None:
        self.scheduled: list[str] = []
        self.unscheduled: list[object] = []

    def schedule(self, _handler, path: str, recursive: bool = False):
        self.scheduled.append(path)
        return ("watch", path)

    def unschedule(self, watch) -> None:
        self.unscheduled.append(watch)

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def join(self, timeout: float) -> None:
        pass


async def _noop_sink(_usage):
    return None


def _started_watcher(monkeypatch) -> tuple[LogWatcher, _Observer]:
    observer = _Observer()
    monkeypatch.setattr("agent_team_backend.log_readers.watcher.make_observer", lambda: observer)
    watcher = LogWatcher(_noop_sink, rescan_interval_s=3600, token_interval_s=3600)
    watcher.start()
    return watcher, observer


def test_watch_and_unwatch_follow_live_panes(tmp_path: Path, monkeypatch) -> None:
    async def run() -> None:
        watcher, observer = _started_watcher(monkeypatch)
        try:
            dirs = []
            for i in range(300):
                d = tmp_path / f"pane-{i}" / "sessions"
                d.mkdir(parents=True)
                dirs.append(d)
            for d in dirs[:3]:
                assert watcher.watch_dir(d, "codex pane sessions")
            assert not watcher.watch_dir(dirs[0])  # deduped
            assert len(observer.scheduled) == 3

            assert watcher.unwatch_dir(dirs[0])
            assert not watcher.unwatch_dir(dirs[0])
            assert observer.unscheduled == [("watch", str(dirs[0]))]
            assert dirs[0] not in watcher._watched_dirs
            # Re-opening the pane watches it again.
            assert watcher.watch_dir(dirs[0])
        finally:
            watcher.stop()

    asyncio.run(run())


def test_spawn_watches_pane_sessions_and_reclaim_unwatches(tmp_path: Path, monkeypatch) -> None:
    class _Manager:
        panes_root = tmp_path / ".codex-panes"

        def reclaim(self, _home_id: str) -> bool:
            return False

    async def run() -> None:
        watcher, observer = _started_watcher(monkeypatch)
        monkeypatch.setattr(app_module, "_log_watcher", watcher)
        monkeypatch.setattr(app_module, "codex_home_manager", _Manager())
        try:
            home = _Manager.panes_root / "home-1"
            home.mkdir(parents=True)
            await ws_handlers._watch_codex_home_sessions(home)
            assert (home / "sessions").is_dir()
            assert observer.scheduled == [str(home / "sessions")]

            await ws_handlers._reclaim_codex_home("home-1")
            assert observer.unscheduled == [("watch", str(home / "sessions"))]
        finally:
            watcher.stop()

    asyncio.run(run())
