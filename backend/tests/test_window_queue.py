"""A window that is slow to read delays itself only, and misses nothing.

broadcast() used to wait up to ten seconds for each window, and the transcript
reader sends one event at a time: one window that stopped reading held up every
pane's turn end, and then missed the event for good.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from agent_team_backend import app, window_queue
from agent_team_backend.log_readers.base import ActivityEvent, LogReader
from agent_team_backend.log_readers.watcher import LogWatcher
from agent_team_backend.mcp_server import server as mcp_server


class _Window:
    """A session as broadcast sees it; it takes nothing while `reading` is clear."""

    def __init__(self, reading: bool = True) -> None:
        self.dead = False
        self.navide_window = self.ui_bus_ready = True
        self.window_id = ""
        self.tokens_watch = None
        self.reading = asyncio.Event()
        if reading:
            self.reading.set()
        self.got: list[dict[str, Any]] = []

    async def send_json(self, event: dict[str, Any]) -> None:
        await self.reading.wait()
        self.got.append({**event, "payload": dict(event["payload"])})

    def _give_up_stalled(self, _waited: float) -> None:
        self.dead = True
        app.drop_session(self)  # type: ignore[arg-type]

    def numbers(self, kind: str = "agent.activity") -> list[Any]:
        return [e["payload"].get("n") for e in self.got if e["type"] == kind]


@pytest.fixture()
def windows(monkeypatch: pytest.MonkeyPatch) -> Any:
    sessions: set[Any] = set()
    monkeypatch.setattr(app, "_SESSIONS", sessions)
    monkeypatch.setattr(app, "_BROADCASTS", set())
    for table in ("_LINES", "_PARKS", "_SENT"):
        monkeypatch.setattr(window_queue, table, {})
    monkeypatch.setattr(window_queue, "WAIT_S", 0.1)
    return sessions


def _turn_end(n: int) -> dict[str, Any]:
    return app.make_event("agent.activity", {"event_type": "turn_complete", "n": n})


async def _settled(window: _Window) -> None:
    window.reading.set()
    for _ in range(300):
        if window not in window_queue._LINES:
            return
        await asyncio.sleep(0.01)
    raise AssertionError("the queue did not empty")


async def test_a_stuck_window_costs_the_caller_one_short_wait(windows: set) -> None:
    stuck, healthy = _Window(reading=False), _Window()
    windows.update({stuck, healthy})
    loop = asyncio.get_running_loop()

    started = loop.time()
    await app.broadcast(_turn_end(0))
    assert loop.time() - started < 1.0
    started = loop.time()
    for n in range(1, 21):
        await app.broadcast(_turn_end(n))
    assert loop.time() - started < 1.0  # twenty more, not twenty more waits

    assert healthy.numbers() == list(range(21))
    assert stuck.got == []
    await _settled(stuck)


async def test_a_slow_window_gets_every_event_once_in_order(windows: set, caplog) -> None:
    slow = _Window(reading=False)
    windows.add(slow)
    for n in range(100):
        await app.broadcast(_turn_end(n))
    assert caplog.text.count("timed out") == 1
    await _settled(slow)
    assert slow.numbers() == list(range(100))
    # Caught up: the next one is waited for again.
    await app.broadcast(_turn_end(100))
    assert slow.numbers()[-1] == 100


async def test_an_event_changed_after_the_broadcast_goes_out_as_it_was(windows: set) -> None:
    slow = _Window(reading=False)
    windows.add(slow)
    first, second = _turn_end(1), _turn_end(2)
    await app.broadcast(first)  # taken by the send already
    await app.broadcast(second)  # still queued
    first["payload"]["n"] = second["payload"]["n"] = 99
    await _settled(slow)
    assert slow.numbers() == [1, 2]


async def test_a_cancelled_caller_s_event_goes_out_as_it_was(windows: set) -> None:
    slow = _Window(reading=False)
    windows.add(slow)
    event = _turn_end(1)
    caller = asyncio.create_task(app.broadcast(event))
    await asyncio.sleep(0.02)
    caller.cancel()
    with pytest.raises(asyncio.CancelledError):
        await caller
    event["payload"]["n"] = 99
    await _settled(slow)
    assert slow.numbers() == [1]


@pytest.mark.parametrize("kind", ["ui.invoke.request", "agent_spawn.request"])
async def test_a_tool_request_nobody_waits_for_is_not_sent(windows: set, caplog, monkeypatch, kind: str) -> None:
    slow = _Window(reading=False)
    windows.add(slow)
    pending: dict[str, Any] = {"waited-for": object()}
    monkeypatch.setattr(mcp_server._ui_invoke_pending, "pending", pending)
    monkeypatch.setattr(mcp_server, "_pending_spawns", pending)
    await app.broadcast(_turn_end(0))
    for request_id in ("given-up", "waited-for"):
        await app.broadcast(app.make_event(kind, {"request_id": request_id}))
    await asyncio.sleep(0.15)
    await _settled(slow)
    assert [e["payload"]["request_id"] for e in slow.got if e["type"] == kind] == ["waited-for"]
    assert "not sent: its caller stopped waiting" in caplog.text


async def test_a_queue_full_of_turn_ends_makes_the_broadcast_wait_and_loses_none(
    windows: set, monkeypatch, caplog,
) -> None:
    monkeypatch.setattr(window_queue, "MAX_ITEMS", 3)
    slow = _Window(reading=False)
    windows.add(slow)
    for n in range(3):
        await app.broadcast(_turn_end(n))
    blocked = asyncio.create_task(app.broadcast(_turn_end(3)))
    await asyncio.sleep(0.2)
    assert not blocked.done()
    assert "is full" in caplog.text
    slow.reading.set()
    await asyncio.wait_for(blocked, 2.0)
    await _settled(slow)
    assert slow.numbers() == [0, 1, 2, 3]


async def test_a_window_that_goes_away_releases_whoever_waits(windows: set) -> None:
    slow = _Window(reading=False)
    windows.add(slow)
    caller = asyncio.create_task(app.broadcast(_turn_end(0)))
    await asyncio.sleep(0.02)
    slow.dead = True
    app.drop_session(slow)  # type: ignore[arg-type]
    slow.reading.set()
    await asyncio.wait_for(caller, 1.0)
    assert window_queue._LINES == {}
    assert slow not in windows


class _Reader(LogReader):
    vendor = "claude"

    def project_dirs(self) -> list[Path]:
        return []

    def session_files(self) -> list[Path]:
        return []

    def parse_session_file(self, path: Path, seen_keys: set[str]) -> list:
        return []

    def claims_path(self, path: Path) -> bool:
        return True

    def parse_activity(self, path: Path, seen_keys: set[str]) -> list[ActivityEvent]:
        return [ActivityEvent(vendor="claude", event_type="turn_complete", cwd="", session_id="",
                              file_path=str(path), dedup_key=path.stem, text=path.stem)]


async def test_twenty_transcripts_are_read_past_a_window_that_takes_nothing(windows: set, tmp_path: Path) -> None:
    stuck, healthy = _Window(reading=False), _Window()
    windows.update({stuck, healthy})

    async def sink(event: ActivityEvent) -> None:
        await app.broadcast(_turn_end(int(event.text)))

    async def tokens(_usage: Any) -> None:
        return None

    watcher = LogWatcher(sink=tokens, activity_sink=sink, rescan_interval_s=60.0)
    watcher.add_reader(_Reader())
    watcher.start()
    try:
        for n in range(20):
            path = tmp_path / f"{n}.jsonl"
            path.write_text("{}\n", encoding="utf-8")
            watcher._enqueue_realtime(path)
        started = asyncio.get_running_loop().time()
        while len(healthy.got) < 20 and asyncio.get_running_loop().time() - started < 2.0:
            await asyncio.sleep(0.01)
        # One wait of WAIT_S (0.1 s) for the stuck window, not one per file.
        assert healthy.numbers() == list(range(20))
    finally:
        watcher.stop()
    await _settled(stuck)
    assert stuck.numbers() == list(range(20))


# ── A window that goes away and comes back ──────────────────────────────────


def _event(n: int, event_type: str = "turn_complete", pane: str = "p") -> dict[str, Any]:
    return app.make_event("agent.activity", {"event_type": event_type, "n": n, "pane_id": pane})


def _connect(windows: set, reading: bool = True) -> _Window:
    """A connection as ws() registers it: in the set, not named yet."""
    window = _Window(reading=reading)
    window.ui_bus_ready = False
    windows.add(window)
    window_queue.opened(window)  # type: ignore[arg-type]
    return window


def _name(window: _Window, window_id: str) -> None:
    """What ui.invoke.ready and window.prove do once both are in."""
    window.window_id, window.ui_bus_ready = window_id, True
    window_queue.claim(window)  # type: ignore[arg-type]


def _close(window: _Window) -> None:
    window.dead = True
    app.drop_session(window)  # type: ignore[arg-type]


def _page(*connections: _Window) -> list[Any]:
    """What one page handles over its connections: an event id once (wsClient.ts)."""
    seen: dict[str, Any] = {}
    for connection in connections:
        for event in connection.got:
            seen.setdefault(event["id"], event["payload"].get("n"))
    return list(seen.values())


async def test_queued_in_flight_and_away_events_all_arrive_once_in_order(windows: set) -> None:
    old = _connect(windows, reading=False)
    _name(old, "window-1")
    for n in range(4):  # 0 is in flight, the rest queued
        await app.broadcast(_event(n, "agent_active" if n == 2 else "turn_complete"))
    _close(old)
    _close(old)  # every place that ends a connection calls it
    await app.broadcast(_event(4))

    new = _connect(windows)
    await app.broadcast(_event(5))  # connected, not named: must not overtake 0..4
    await app.broadcast(app.make_event("git.changed", {"workspace_path": "/a"}))
    assert [e["type"] for e in new.got] == ["git.changed"]  # other kinds are not held
    _name(new, "window-1")
    await app.broadcast(_event(6))
    await asyncio.sleep(0.05)
    assert new.numbers() == [0, 1, 2, 3, 4, 5, 6]
    assert window_queue._PARKS == {}


async def test_events_the_socket_took_but_the_page_never_got_are_sent_again(windows: set) -> None:
    old = _connect(windows)
    _name(old, "window-1")
    for n in range(5):
        await app.broadcast(_event(n))
    lost, old.got = old.got[2:], old.got[:2]  # 2..4 died in the socket's buffer
    _close(old)
    new = _connect(windows)
    _name(new, "window-1")
    await asyncio.sleep(0.05)
    assert _page(old, new) == [0, 1, 2, 3, 4]
    assert {e["id"] for e in lost} <= {e["id"] for e in new.got}  # under their own ids


async def test_a_terminal_s_command_says_how_long_it_was_held(windows: set) -> None:
    """The window fails a command after two minutes; the time here counts."""
    old = _connect(windows)
    _name(old, "window-1")
    _close(old)
    for n, agent in enumerate(("terminal", "claude")):
        await app.broadcast(app.make_event("agent_msg.deliver", {"n": n, "target_agent_key": agent}))
    for item in window_queue._PARKS["window-1"].items:
        item.made -= 200
    new = _connect(windows)
    _name(new, "window-1")
    await asyncio.sleep(0.05)
    assert new.numbers("agent_msg.deliver") == [0, 1]
    held = [e["payload"].get("held_ms") for e in new.got]
    assert held[0] >= 200_000 and held[1] is None


async def test_an_old_send_is_not_repeated(windows: set, monkeypatch) -> None:
    old = _connect(windows)
    _name(old, "window-1")
    await app.broadcast(_event(1))
    monkeypatch.setattr(window_queue, "RESEND_S", -1.0)
    _close(old)
    new = _connect(windows)
    _name(new, "window-1")
    await asyncio.sleep(0.05)
    assert new.got == []


async def test_a_connection_lost_before_it_was_named_repeats_nothing(windows: set) -> None:
    old = _connect(windows)
    _name(old, "window-1")
    _close(old)
    await app.broadcast(_event(1))
    brief = _connect(windows)
    await app.broadcast(_event(2))
    _close(brief)
    new = _connect(windows)
    _name(new, "window-1")
    await asyncio.sleep(0.05)
    assert brief.got == []
    assert new.numbers() == [1, 2]


async def test_the_new_connection_takes_over_one_that_has_not_closed(windows: set) -> None:
    old = _connect(windows, reading=False)
    _name(old, "window-1")
    for n in range(4):
        await app.broadcast(_event(n))
    new = _connect(windows)
    _name(new, "window-1")
    assert old not in windows
    await app.broadcast(_event(4))
    await asyncio.sleep(0.05)
    assert new.numbers() == [0, 1, 2, 3, 4]
    _close(old)  # it ends at last: its window is not away
    assert window_queue._PARKS == {}


@pytest.mark.parametrize("closed", [True, False], ids=["closed", "not-closed-yet"])
async def test_a_connection_the_window_left_never_takes_over_the_new_one(windows: set, closed: bool) -> None:
    """Its answer was stuck on the way out, so it is named after the new one."""
    old = _connect(windows)
    new = _connect(windows)
    _name(new, "window-1")
    if closed:
        _close(old)
    _name(old, "window-1")
    await app.broadcast(_event(1))
    await asyncio.sleep(0.05)
    assert new in windows and new.numbers() == [1]
    _close(new)  # the one it left does not count as the window still being there
    assert old not in windows and "window-1" in window_queue._PARKS


async def test_a_connection_closed_as_soon_as_it_is_named_ends_quietly(windows: set) -> None:
    window = _connect(windows)
    _name(window, "window-1")
    sending = window_queue._LINES[window].task
    _close(window)
    await sending


async def test_taking_over_never_puts_an_old_still_working_after_a_newer_turn_end(windows: set) -> None:
    old = _connect(windows, reading=False)
    _name(old, "window-1")
    await app.broadcast(_event(1, "turn_complete"))
    await app.broadcast(_event(2, "agent_active"))
    await asyncio.sleep(0.02)
    new = _connect(windows)  # nobody is away, so nothing is held
    await app.broadcast(_event(3, "turn_complete"))
    assert new.numbers() == [3]
    _name(new, "window-1")
    await asyncio.sleep(0.05)
    assert new.numbers() == [3, 1]


async def test_a_window_named_too_late_gets_the_turn_ends_and_the_true_state(
    windows: set, monkeypatch, caplog,
) -> None:
    monkeypatch.setattr(window_queue, "HOLD_S", 0.05)
    caplog.set_level("INFO")
    old = _connect(windows)
    _name(old, "window-1")
    _close(old)
    await app.broadcast(_event(1, "agent_active"))
    await app.broadcast(_event(2, "turn_complete"))
    await asyncio.sleep(0.02)
    new = _connect(windows)
    await app.broadcast(_event(3, "agent_active"))
    await asyncio.sleep(0.1)
    assert new.numbers() == [3]  # let go in their own order
    assert "named no window" in caplog.text
    _name(new, "window-1")
    await asyncio.sleep(0.05)
    # The turn end is not lost, and the pane still reads as working afterwards.
    assert new.numbers() == [3, 2, 3]
    assert new.got[0]["id"] != new.got[2]["id"]
    assert "late window: 1 of 2 older events sent" in caplog.text


async def test_away_too_long_or_reloaded_gets_nothing_and_it_is_logged(windows: set, monkeypatch, caplog) -> None:
    caplog.set_level("INFO")
    old = _connect(windows)
    _name(old, "window-1")
    _close(old)
    await app.broadcast(_event(1))
    reloaded = _connect(windows)
    _name(reloaded, "window-2")
    await asyncio.sleep(0.02)
    assert reloaded.got == []
    window_queue._PARKS["window-1"].until = 0.0
    await app.broadcast(_event(2))
    back = _connect(windows)
    _name(back, "window-1")
    await asyncio.sleep(0.02)
    assert back.got == []
    assert "did not come back: events={'agent.activity': 1}" in caplog.text


async def test_past_the_limit_still_working_goes_first_and_it_is_logged(windows: set, monkeypatch, caplog) -> None:
    monkeypatch.setattr(window_queue, "PARK_MAX", 3)
    old = _connect(windows)
    _name(old, "window-1")
    _close(old)
    for n, kind in enumerate(("turn_complete", "agent_active", "agent_active", "turn_complete", "turn_complete")):
        await app.broadcast(_event(n, kind))
    new = _connect(windows)
    _name(new, "window-1")
    await asyncio.sleep(0.05)
    assert new.numbers() == [0, 3, 4]
    assert "dropped={'agent.activity': 2}" in caplog.text


async def test_an_event_not_accepted_in_time_ends_the_connection_and_goes_again(windows: set, monkeypatch) -> None:
    monkeypatch.setattr(app, "SEND_BYTES_TIMEOUT_S", 0.05)
    old = _connect(windows, reading=False)
    _name(old, "window-1")
    await app.broadcast(_event(1))
    await asyncio.sleep(0.1)
    assert old.dead and old not in windows
    monkeypatch.setattr(app, "SEND_BYTES_TIMEOUT_S", 60.0)
    new = _connect(windows)
    _name(new, "window-1")
    await asyncio.sleep(0.05)
    assert new.numbers() == [1]


async def test_a_main_window_is_named_by_both_the_ready_and_the_proof(windows: set, monkeypatch) -> None:
    from agent_team_backend import ws_handlers

    claimed: list[Any] = []
    monkeypatch.setattr(window_queue, "claim", claimed.append)
    monkeypatch.setattr(app, "navide_window_proof_matches", lambda *_: True)

    async def no_notices(_session: Any) -> None:
        return None

    monkeypatch.setattr(ws_handlers.identity_notice, "replay", no_notices)
    for first in ("ready", "prove"):
        window = _Window()
        window.navide_window = window.ui_bus_ready = False
        window.window_challenge = "c"  # type: ignore[attr-defined]
        window.held_workspaces = ()  # type: ignore[attr-defined]
        window.ui_focused_at = 0.0  # type: ignore[attr-defined]
        steps = {
            "ready": lambda w=window: ws_handlers.ui_invoke_ready(w, "1", "ui.invoke.ready", {"window_id": "window-0001"}),
            "prove": lambda w=window: ws_handlers.window_prove(w, "2", "window.prove", {"proof": "p"}),
        }
        claimed.clear()
        await steps.pop(first)()
        assert claimed == []
        await next(iter(steps.values()))()
        assert claimed == [window]


def test_the_window_ignores_repeats_of_the_same_kinds() -> None:
    source = (Path(__file__).resolve().parents[2] / "src/shared/wsClient.ts").read_text(encoding="utf-8")
    line = next(x for x in source.splitlines() if x.startswith("const REPLAYED_EVENTS"))
    assert set(line.split("'")[1::2]) == window_queue.REPLAYED
