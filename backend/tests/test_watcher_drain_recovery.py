"""The transcript drain comes back when it dies, and a stuck walk says so.

One drain reads every pane's transcript. Nothing restarted it when it ended, and
a walk that hung left no trace in the log.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from pathlib import Path
from typing import Any

import pytest

from agent_team_backend.cli_vendors.claude import ClaudeLogReader
from agent_team_backend.log_readers import watcher as watcher_module
from agent_team_backend.log_readers.base import ActivityEvent, LogReader
from agent_team_backend.log_readers.watcher import LogWatcher


class _Reader(LogReader):
    """One event per line; seen_keys holds how many lines were read."""

    vendor = "claude"

    def __init__(self, root: Path) -> None:
        self.root = root
        self.gate: threading.Event | None = None

    def project_dirs(self) -> list[Path]:
        return []

    def session_files(self) -> list[Path]:
        return []

    def parse_session_file(self, path: Path, seen_keys: set[str]) -> list:
        return []

    def claims_path(self, path: Path) -> bool:
        return True

    def parse_activity(self, path: Path, seen_keys: set[str]) -> list[ActivityEvent]:
        lines = path.read_text(encoding="utf-8").split()
        done = int(next(iter(seen_keys), "0"))
        seen_keys.clear()
        seen_keys.add(str(len(lines)))
        if self.gate is not None:
            self.gate.wait(5)
        return [
            ActivityEvent(vendor="claude", event_type="turn_complete", cwd="", session_id="s",
                          file_path=str(path), dedup_key=line, text=line)
            for line in lines[done:]
        ]


async def _tokens(_usage: Any) -> None:
    return None


async def _until(condition: Any) -> None:
    for _ in range(300):
        if condition():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("condition not met in time")


@pytest.fixture()
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(watcher_module, "_DRAIN_RESTART_S", 0.02)


def _watcher(root: Path, sink: Any) -> tuple[LogWatcher, _Reader]:
    watcher = LogWatcher(sink=_tokens, activity_sink=sink, rescan_interval_s=60.0)
    reader = _Reader(root)
    watcher.add_reader(reader)
    return watcher, reader


def _file(root: Path, name: str, words: str) -> Path:
    path = root / name
    path.write_text(words, encoding="utf-8")
    return path


async def test_a_dead_drain_comes_back_and_finishes_what_was_left(quick, tmp_path, caplog) -> None:
    got: list[str] = []

    async def sink(event: ActivityEvent) -> None:
        if event.text == "b" and "b" not in got:
            got.append("b")
            raise asyncio.CancelledError  # a cancellation from inside, not stop()
        got.append(event.text)

    watcher, _ = _watcher(tmp_path, sink)
    watcher.start()
    try:
        watcher._enqueue_realtime(_file(tmp_path, "one.jsonl", "a b c d"))
        watcher._enqueue_realtime(_file(tmp_path, "two.jsonl", "e"))
        await _until(lambda: "e" in got)
    finally:
        watcher.stop()
    # b was in flight: reported, not sent again. Nothing after it is lost.
    assert got == ["a", "b", "c", "d", "e"]
    assert "transcript drain ended" in caplog.text
    assert "1 event uncertain, 2 kept" in caplog.text


async def test_a_drain_that_dies_while_reading_hands_the_read_to_the_next(quick, tmp_path) -> None:
    got: list[str] = []

    async def sink(event: ActivityEvent) -> None:
        got.append(event.text)

    watcher, reader = _watcher(tmp_path, sink)
    reader.gate = threading.Event()
    watcher.start()
    try:
        path = _file(tmp_path, "one.jsonl", "a b")
        watcher._enqueue_realtime(path)
        await _until(lambda: watcher._walk_step == "read" and path not in watcher._realtime_queued)
        await asyncio.sleep(0.05)
        assert watcher._drain_task is not None
        watcher._drain_task.cancel()
        gate, reader.gate = reader.gate, None
        gate.set()
        await _until(lambda: len(got) == 2)
        await asyncio.sleep(0.05)
    finally:
        watcher.stop()
    assert got == ["a", "b"]


BLOCK = "---MSG-START--- to: telegram:alice\nBLOCK-M\n---MSG-END---"


def _claude(stop_reason: str, text: str) -> str:
    return json.dumps({
        "type": "assistant", "timestamp": "2026-12-25T05:00:00Z", "cwd": "/ws", "sessionId": "s",
        "message": {"role": "assistant", "stop_reason": stop_reason, "content": [{"type": "text", "text": text}]},
    }) + "\n"


class _SlowClaude(ClaudeLogReader):
    """The real reader; with a gate, a read's result comes only once it opens."""

    gate: threading.Event | None = None
    reads = 0

    def claims_path(self, path: Path) -> bool:
        return True

    def parse_activity(self, path: Path, seen_keys: set[str]) -> list[ActivityEvent]:
        gate, self.reads = self.gate, self.reads + 1
        events = super().parse_activity(path, seen_keys)
        if gate is not None:
            gate.wait(5)
        return events


@pytest.mark.parametrize("read_before", [True, False], ids=["block-read-earlier", "block-in-the-same-read"])
async def test_a_turn_s_earlier_block_is_neither_lost_nor_doubled(quick, tmp_path, read_before) -> None:
    """The reader keeps the block until the turn's end; putting only the line mark
    back lost it (already handed over) or kept it twice."""
    ends: list[ActivityEvent] = []

    async def sink(event: ActivityEvent) -> None:
        if event.event_type == "turn_complete":
            ends.append(event)

    watcher = LogWatcher(sink=_tokens, activity_sink=sink, rescan_interval_s=60.0)
    reader = _SlowClaude()
    watcher.add_reader(reader)
    path = _file(tmp_path, "s.jsonl", _claude("tool_use", BLOCK))
    watcher.start()
    try:
        if read_before:
            watcher._enqueue_realtime(path)
            await _until(lambda: reader.reads == 1 and watcher._walking is None)
            _append(path, _claude("end_turn", "done"))
        reader.gate = threading.Event()
        watcher._enqueue_realtime(path)
        await _until(lambda: watcher._walking == path and watcher._walk_step == "read")
        await asyncio.sleep(0.05)
        assert watcher._drain_task is not None
        watcher._drain_task.cancel()
        await asyncio.sleep(0.1)  # the new drain waits for that read, and starts none
        reads = reader.reads
        assert ends == [] and str(path.resolve()) not in watcher._left_reads
        gate, reader.gate = reader.gate, None
        gate.set()
        await _until(lambda: watcher._walking is None and not watcher._realtime_queued)
        assert reader.reads == reads + 1  # once more, for lines written meanwhile
        if not read_before:
            _append(path, _claude("end_turn", "done"))
            watcher._enqueue_realtime(path)
        await _until(lambda: ends)
        await asyncio.sleep(0.05)
    finally:
        watcher.stop()
    assert [(e.text, e.turn_msgs) for e in ends] == [("done", BLOCK)]


@pytest.mark.parametrize("written", ["during-the-read", "before-the-restart"])
async def test_a_line_written_since_the_left_read_began_is_read_too(monkeypatch, tmp_path, written) -> None:
    """The read taken over ends where the file ended when it began, and the
    file's own waiting entry had been folded into the one that takes it over."""
    monkeypatch.setattr(watcher_module, "_DRAIN_RESTART_S", 0.3)  # time to write before it
    got: list[str] = []

    async def sink(event: ActivityEvent) -> None:
        got.append(event.text)

    watcher, reader = _watcher(tmp_path, sink)
    x = _file(tmp_path, "x.jsonl", "a ")
    gate = reader.gate = threading.Event()
    watcher.start()
    try:
        watcher._enqueue_realtime(x)
        await _reading(watcher, x)
        if written == "during-the-read":
            _append(x, "b ")
            watcher._enqueue_realtime(x)
        assert watcher._drain_task is not None
        watcher._drain_task.cancel()
        await _until(lambda: watcher._left_reads)
        if written == "before-the-restart":
            _append(x, "b ")
            watcher._enqueue_realtime(x)
        reader.gate = None
        await _until(lambda: not watcher._left_reads)  # taken over
        assert got == []
        gate.set()
        await _until(lambda: len(got) == 2)
    finally:
        gate.set()
        watcher.stop()
    assert got == ["a", "b"]


async def test_a_read_that_ends_at_once_still_saves_how_far_it_got(monkeypatch, tmp_path) -> None:
    """The mark before the read was copied once the read was already running: a
    quick one looked like no change, and nothing was saved."""
    saved: list[list[str]] = []

    async def sink(_event: ActivityEvent) -> None:
        return None

    def save(_key: str, checkpoint: dict, _scope: str | None) -> None:
        if "keys" in checkpoint:
            saved.append(checkpoint["keys"])

    loop = asyncio.get_running_loop()

    def at_once(_executor: Any, func: Any, *args: Any) -> asyncio.Future:
        done = loop.create_future()
        done.set_result(func(*args))
        return done

    watcher = LogWatcher(sink=_tokens, activity_sink=sink, rescan_interval_s=60.0,
                         checkpoint_provider=lambda *_: {}, checkpoint_sink=save)
    watcher.add_reader(_Reader(tmp_path))
    monkeypatch.setattr(loop, "run_in_executor", at_once)
    await watcher._process_realtime_path(_file(tmp_path, "x.jsonl", "a b"))
    assert saved == [["2"]]


async def test_a_read_that_fails_after_its_drain_died_is_only_logged(quick, tmp_path, caplog) -> None:
    got: list[str] = []

    async def sink(event: ActivityEvent) -> None:
        got.append(event.text)

    watcher, reader = _watcher(tmp_path, sink)
    x = _file(tmp_path, "x.jsonl", "a")
    read, gate = reader.parse_activity, threading.Event()

    def failing(path: Path, _seen: set[str]) -> list[ActivityEvent]:
        gate.wait(5)
        raise ValueError("bad line")

    reader.parse_activity = failing  # type: ignore[method-assign]
    watcher.start()
    try:
        watcher._enqueue_realtime(x)
        await _reading(watcher, x)
        _kill(watcher, reader)
        await asyncio.sleep(0.05)
        reader.parse_activity = read  # type: ignore[method-assign]
        gate.set()
        await _until(lambda: "parse_activity" in caplog.text and watcher._walking is None)
        watcher._enqueue_realtime(x)
        await _until(lambda: got == ["a"])
    finally:
        watcher.stop()
    assert "bad line" in caplog.text


def _append(path: Path, words: str) -> None:
    with path.open("a", encoding="utf-8") as fh:
        fh.write(words)


async def _reading(watcher: LogWatcher, path: Path) -> None:
    await _until(lambda: watcher._walking == path and watcher._walk_step == "read")
    await asyncio.sleep(0.05)


def _kill(watcher: LogWatcher, reader: _Reader) -> None:
    assert watcher._drain_task is not None
    watcher._drain_task.cancel()
    gate, reader.gate = reader.gate, None
    if gate is not None:
        gate.set()


async def test_a_file_that_jumped_the_queue_is_still_read_after_its_walk_died(quick, tmp_path) -> None:
    """Its spent entry was taken for the one queued again, which then marked the
    file as waiting for good: no later append was read."""
    got: list[str] = []

    async def sink(event: ActivityEvent) -> None:
        got.append(event.text)

    watcher, reader = _watcher(tmp_path, sink)
    x, y = _file(tmp_path, "x.jsonl", "a "), _file(tmp_path, "y.jsonl", "y ")
    reader.gate = threading.Event()
    watcher.start()
    try:
        watcher._enqueue_realtime(y)  # in hand while x goes first
        watcher._enqueue_realtime(x)
        watcher._priority[x] = None
        await _reading(watcher, x)
        _kill(watcher, reader)
        await _until(lambda: set(got) == {"a", "y"})
        await _until(lambda: not watcher._realtime_queued)
        for path, word in ((x, "b "), (y, "z ")):
            _append(path, word)
            watcher._enqueue_realtime(path)
        await _until(lambda: len(got) == 4)
    finally:
        watcher.stop()
    assert got == ["a", "y", "b", "z"]


async def test_the_same_when_it_died_while_sending(quick, tmp_path) -> None:
    got: list[str] = []

    async def sink(event: ActivityEvent) -> None:
        got.append(event.text)
        if event.text == "a":
            raise asyncio.CancelledError

    watcher, _ = _watcher(tmp_path, sink)
    x = _file(tmp_path, "x.jsonl", "a b ")
    watcher.start()
    try:
        watcher._enqueue_realtime(x)
        watcher._priority[x] = None
        await _until(lambda: got == ["a", "b"])
        await _until(lambda: not watcher._realtime_queued)
        _append(x, "c ")
        watcher._enqueue_realtime(x)
        await _until(lambda: len(got) == 3)
    finally:
        watcher.stop()
    assert got == ["a", "b", "c"]


async def test_a_walk_that_died_before_reading_needs_no_further_write(quick, tmp_path) -> None:
    got: list[str] = []
    died: list[str] = []

    async def sink(event: ActivityEvent) -> None:
        got.append(event.text)

    async def session_sink(_vendor: str, path: Path) -> None:
        if not died:
            died.append(path.name)
            raise asyncio.CancelledError

    watcher, reader = _watcher(tmp_path, sink)
    watcher._session_sink = session_sink
    reader.emits_session_sink = True
    watcher.start()
    try:
        watcher._enqueue_realtime(_file(tmp_path, "x.jsonl", "a"))
        await _until(lambda: got)
    finally:
        watcher.stop()
    assert died == ["x.jsonl"] and got == ["a"]


async def test_a_backfill_entry_in_hand_is_kept_and_counted_once(quick, tmp_path) -> None:
    async def sink(_event: ActivityEvent) -> None:
        return None

    watcher, reader = _watcher(tmp_path, sink)
    # Noted as they come: the first scan's token pass takes them out at once.
    counted: list[tuple[Path, str]] = []
    queue_token_path = watcher._queue_token_path

    def note(path: Path, replay_workspace: str = "") -> None:
        counted.append((path, replay_workspace))
        queue_token_path(path, replay_workspace)

    watcher._queue_token_path = note  # type: ignore[method-assign]
    x, y = _file(tmp_path, "x.jsonl", "a"), _file(tmp_path, "y.jsonl", "y")
    reader.gate = threading.Event()
    watcher.start()
    try:
        watcher._queue.put_nowait((y, "/w"))
        watcher._enqueue_realtime(x)
        watcher._priority[x] = None
        await _reading(watcher, x)
        _kill(watcher, reader)
        await _until(lambda: (y, "/w") in counted)
        await _until(lambda: watcher._queue.empty() and watcher._walking is None)
        assert counted.count((y, "/w")) == 1
    finally:
        watcher.stop()


async def test_stop_does_not_bring_the_drain_back(quick, tmp_path, caplog) -> None:
    async def sink(_event: ActivityEvent) -> None:
        return None

    watcher, _ = _watcher(tmp_path, sink)
    watcher.start()
    await asyncio.sleep(0)
    drain = watcher._drain_task
    watcher.stop()
    await asyncio.sleep(0.1)
    assert watcher._drain_task is drain
    assert drain is not None and drain.done()
    assert "transcript drain ended" not in caplog.text


async def test_a_stuck_walk_is_reported_while_stuck_and_delivers_once(
    quick, tmp_path, caplog, monkeypatch,
) -> None:
    monkeypatch.setattr(watcher_module, "_STUCK_WALK_S", 0.05)
    caplog.set_level(logging.WARNING)
    release = asyncio.Event()
    got: list[str] = []

    async def sink(event: ActivityEvent) -> None:
        await release.wait()
        got.append(event.text)

    watcher, _ = _watcher(tmp_path, sink)
    watcher.start()
    try:
        watcher._enqueue_realtime(_file(tmp_path, "secret-name.jsonl", "a"))
        await _until(lambda: "transcript walk stuck" in caplog.text)
        assert got == []
        release.set()
        await _until(lambda: got)
        await asyncio.sleep(0.05)
    finally:
        watcher.stop()
    assert got == ["a"]
    [line] = [r.getMessage() for r in caplog.records if "walk stuck" in r.getMessage()]
    assert "step=send" in line
    assert "secret-name" not in line
