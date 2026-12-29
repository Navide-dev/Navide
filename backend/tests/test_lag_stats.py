"""The lag numbers in backend.log: one line per label per interval, nothing
while idle, and nothing in them that names a file, a pane or a session."""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path
from typing import Any

import pytest

from agent_team_backend import app, lag_stats, window_queue
from agent_team_backend.log_readers import watcher as watcher_module
from agent_team_backend.log_readers.base import ActivityEvent, LogReader
from agent_team_backend.log_readers.watcher import LogWatcher


@pytest.fixture()
def meter(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> lag_stats.LagMeter:
    fresh = lag_stats.LagMeter()
    monkeypatch.setattr(lag_stats, "meter", fresh)
    caplog.set_level(logging.INFO)
    return fresh


def _lag_lines(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.getMessage().startswith("lag ")]


def test_nothing_is_written_before_the_interval(meter, caplog) -> None:
    for gap in (0.5, 2.0, 30.0):
        meter.note("turn ends", gap)
    assert _lag_lines(caplog) == []


def test_one_line_per_label_with_the_interval_s_numbers(meter, caplog, monkeypatch) -> None:
    for gap in range(1, 21):
        meter.note("turn ends", float(gap))
    meter.note("reader wait", 0.2)
    monkeypatch.setattr(lag_stats, "INTERVAL_S", 0.0)
    meter.note("turn ends", 99.0)

    lines = _lag_lines(caplog)
    assert len(lines) == 2
    assert lines[0].startswith(
        "lag turn ends: count=20 p50=10.0 p95=19.0 max=20.0 over_1=19 over_10=11 "
    )
    assert lines[1].startswith("lag reader wait: count=1 p50=0.2 ")
    # The sample that triggered the report belongs to the next interval.
    assert meter._samples == {"turn ends": [99.0]}


def test_every_late_turn_end_counts_on_its_record_s_own_clock(meter, monkeypatch) -> None:
    """Two turns behind: pairing the first log turn end with the second turn's
    hook called a 120 s delay 20 s and left the second one out."""
    now = time.time()
    monkeypatch.setattr(app, "_TRACKING_STARTED", now - 300)
    pane = "lag-stats-pane"
    try:
        for _ in range(2):
            app._record_pane_activity(pane, "turn_complete", "", source="hook")
        for written in (now - 120, now - 20, now - 900, None):  # the last two: a replay, no stamp
            app._record_pane_activity(pane, "turn_complete", "", source="log", event_wall=written)
    finally:
        app.forget_pane_activity(pane)
    assert meter._samples["turn ends"] == pytest.approx([120, 20], abs=5)


class _Window:
    def __init__(self, stuck: bool = False) -> None:
        self.release = asyncio.Event()
        if not stuck:
            self.release.set()
        self.dead = False
        self.navide_window = self.ui_bus_ready = not stuck

    async def send_json(self, event: dict[str, Any]) -> None:
        await self.release.wait()


async def test_each_window_is_measured_a_slow_one_included(meter, monkeypatch) -> None:
    monkeypatch.setattr(window_queue, "WAIT_S", 0.05)
    good, stuck = _Window(), _Window(stuck=True)
    monkeypatch.setattr(app, "_SESSIONS", {good, stuck})
    await app.broadcast(app.make_event("stages.changed", {"secret": "words"}))
    stuck.release.set()
    await asyncio.sleep(0.05)

    assert set(meter._samples) == {f"window {id(good):#x} main=1", f"window {id(stuck):#x} main=0"}
    assert meter._samples[f"window {id(stuck):#x} main=0"][0] >= 0.04


class _Reader(LogReader):
    vendor = "claude"

    def __init__(self, root: Path) -> None:
        self.root = root

    def project_dirs(self) -> list[Path]:
        return [self.root]

    def session_files(self) -> list[Path]:
        return []

    def parse_session_file(self, path: Path, seen_keys: set[str]) -> list:
        return []

    def claims_path(self, path: Path) -> bool:
        return True

    def parse_activity(self, path: Path, seen_keys: set[str]) -> list[ActivityEvent]:
        return [ActivityEvent(
            vendor="claude", event_type="turn_complete", cwd="/secret-dir", session_id="secret-session",
            file_path=str(path), dedup_key="k", timestamp="", text="secret words",
        )]


async def test_a_walk_is_measured_and_names_nothing(meter, caplog, monkeypatch, tmp_path) -> None:
    async def slow_sink(_event: ActivityEvent) -> None:
        await asyncio.sleep(0.05)

    async def tokens(_usage: Any) -> None:
        return None

    monkeypatch.setattr(watcher_module, "_SLOW_WALK_S", 0.02)
    path = tmp_path / "secret-file.jsonl"
    path.write_text("{}\n", encoding="utf-8")
    watcher = LogWatcher(sink=tokens, activity_sink=slow_sink)
    watcher.add_reader(_Reader(tmp_path))
    for _ in range(2):
        watcher._enqueue_realtime(path)
        await watcher._walk_realtime(path, "")

    assert set(meter._samples) == {"reader queued", "reader wait", "reader read", "reader send"}
    assert all(v >= 0.04 for v in meter._samples["reader send"])
    slow = [r.getMessage() for r in caplog.records if "slow transcript walk" in r.getMessage()]
    assert len(slow) == 1  # the second one falls inside the quiet minute
    monkeypatch.setattr(lag_stats, "INTERVAL_S", 0.0)
    meter.note("reader wait", 0.0)
    lines = _lag_lines(caplog)
    assert len(lines) == 4
    assert "secret" not in "\n".join(slow + lines)
    assert str(tmp_path) not in "\n".join(slow + lines)
