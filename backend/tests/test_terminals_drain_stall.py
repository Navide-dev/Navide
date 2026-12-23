"""A send that never returns no longer silences a pane for good.

One drain per session is on the wire at a time, and every flush that lands
meanwhile defers to it — the log mirror included, since it is written as the
flush runs. A drain awaiting a send that never returned therefore left the
pane's screen and its log silent for as long as the session lived, with the
CLI still running behind it and nothing in the log to say so. These tests pin
the bounds that end it: a drain stops waiting for a frame after
_DRAIN_PIECE_TIMEOUT_S, _close cancels a drain still on the wire,
Session.send_bytes gives a connection up after SEND_BYTES_TIMEOUT_S — and the
read-only probe that reports a session whose output stopped while its CLI kept
working, once per episode.
"""

from __future__ import annotations

import asyncio
import io
import logging
import time
from types import SimpleNamespace

import pytest

from agent_team_backend import app, pane_log_writer, terminals
from agent_team_backend.terminals import TerminalService


class _FakeHandle:
    def read(self, _n: int) -> bytes:
        raise BlockingIOError

    def write(self, data: bytes) -> int:
        return len(data)

    def pause_reading(self) -> None:
        pass

    def resume_reading(self) -> None:
        pass

    def stop_reading(self) -> None:
        pass

    def close(self) -> None:
        pass

    def watch_writable(self, loop, callback) -> None:
        pass

    def unwatch_writable(self) -> None:
        pass


class _StuckFirstFrame:
    """An EventSink whose first output frame never goes out; later ones do."""

    def __init__(self) -> None:
        self.frames: list[bytes] = []
        self.never = asyncio.Event()

    async def __call__(self, event) -> None:
        if not isinstance(event, (bytes, bytearray)):
            return
        self.frames.append(bytes(event))
        if len(self.frames) == 1:
            await self.never.wait()


def _make(emit, **kwargs) -> tuple[TerminalService, SimpleNamespace, io.StringIO]:
    svc = TerminalService(emit, **kwargs)
    log_fp = io.StringIO()
    session = SimpleNamespace(
        id="t-stall",
        handle=_FakeHandle(),
        closed=False,
        pane_id="pane-1",
        sequence=0,
        output_log_fp=log_fp,
        agent_key="claude",
    )
    svc._sessions[session.id] = session
    return svc, session, log_fp


def _log_text(log_fp: io.StringIO) -> str:
    assert pane_log_writer.WRITER.drain(5.0)
    return log_fp.getvalue()


async def _output_after_a_stuck_send(svc, session, log_fp) -> bool:
    """First output goes out on a send that never returns; second output
    arrives behind it. Whether the second reaches the log within 1s."""
    svc._absorb_output(session, b"first", 5)
    await asyncio.sleep(0.2)  # flushed; its drain is stuck on the send
    assert session.id in svc._drain_tasks
    svc._absorb_output(session, b"second", 6)
    await asyncio.sleep(1.0)
    return "second" in _log_text(log_fp)


@pytest.mark.asyncio
async def test_without_the_bound_a_stuck_send_silences_the_session(monkeypatch):
    # The failure as it was: no bound on the drain, so the second flush defers
    # to a drain that never ends, and the log stops with the screen.
    monkeypatch.setattr(terminals, "_DRAIN_PIECE_TIMEOUT_S", 3600.0)
    emit = _StuckFirstFrame()
    svc, session, log_fp = _make(emit)
    assert not await _output_after_a_stuck_send(svc, session, log_fp)
    assert session.id in svc._drain_tasks
    svc._drain_tasks[session.id].cancel()
    emit.never.set()


@pytest.mark.asyncio
async def test_a_drain_stops_waiting_for_a_stuck_send_and_output_resumes(monkeypatch, caplog):
    monkeypatch.setattr(terminals, "_DRAIN_PIECE_TIMEOUT_S", 0.3)
    emit = _StuckFirstFrame()
    svc, session, log_fp = _make(emit)
    with caplog.at_level(logging.WARNING, logger="agent_team_backend"):
        assert await _output_after_a_stuck_send(svc, session, log_fp)
    assert "pty output drain stalled session=t-stall" in caplog.text
    # The second output went out on its own drain, after the stuck one ended.
    assert len(emit.frames) == 2 and b"second" in emit.frames[1]
    assert session.id not in svc._drain_tasks
    # The stuck send was not cancelled: it is still held, waiting.
    assert len(svc._stray_sends) == 1
    emit.never.set()
    await asyncio.sleep(0.05)
    assert not svc._stray_sends


@pytest.mark.asyncio
async def test_a_resize_barrier_does_not_wait_forever_on_a_stuck_send(monkeypatch, caplog):
    monkeypatch.setattr(terminals, "_DRAIN_PIECE_TIMEOUT_S", 0.3)
    emit = _StuckFirstFrame()
    svc, session, log_fp = _make(emit)
    svc._out_buffers[session.id] = [b"old-width"]
    svc._out_buf_bytes[session.id] = 9
    with caplog.at_level(logging.WARNING, logger="agent_team_backend"):
        await asyncio.wait_for(svc.drain_output(session.id), 5.0)
    assert "pty output drain stalled" in caplog.text
    assert not svc._resize_barriers[session.id].locked()
    assert "old-width" in _log_text(log_fp)
    emit.never.set()


@pytest.mark.asyncio
async def test_close_cancels_a_drain_still_on_the_wire():
    emit = _StuckFirstFrame()
    svc = TerminalService(emit)
    session = svc.create(pane_id="p1", agent_key=None, command=["sleep", "30"], cwd="/")
    try:
        svc._absorb_output(session, b"first", 5)
        await asyncio.sleep(0.2)
        drain = svc._drain_tasks[session.id]
        assert not drain.done()
        svc._absorb_output(session, b"last words", 10)
        svc._close(session, reason="killed")
        await asyncio.sleep(0.05)
        # Ended, not left waiting (its finally returns once the session is
        # closed, so it reads as finished rather than cancelled).
        assert drain.done()
        # The output that queued behind the stuck drain still went out.
        assert any(b"last words" in frame for frame in emit.frames)
        assert session.id not in svc._drain_tasks
    finally:
        emit.never.set()
        try:
            session.proc.kill()
        except Exception:  # noqa: BLE001
            pass


class _StuckSocket:
    def __init__(self) -> None:
        self.closed_with: int | None = None
        self.never = asyncio.Event()

    async def send_bytes(self, data: bytes) -> None:
        await self.never.wait()

    async def close(self, code: int = 1000) -> None:
        self.closed_with = code


@pytest.mark.asyncio
async def test_send_bytes_gives_a_stuck_connection_up_and_closes_it(monkeypatch, caplog):
    monkeypatch.setattr(app, "SEND_BYTES_TIMEOUT_S", 0.2)
    ws = _StuckSocket()
    session = app.Session(ws)  # type: ignore[arg-type]
    app._SESSIONS.add(session)
    with caplog.at_level(logging.WARNING, logger="agent_team_backend"):
        await asyncio.wait_for(session.send_bytes(b"frame"), 5.0)
    await asyncio.sleep(0.05)
    assert session.dead
    assert session not in app._SESSIONS
    assert ws.closed_with == 1011
    assert "ws send stalled" in caplog.text
    # Later sends on the dead connection return at once.
    await asyncio.wait_for(session.send_bytes(b"next"), 1.0)


def test_send_bytes_bound_is_far_above_the_drain_and_broadcast_bounds():
    assert app.SEND_BYTES_TIMEOUT_S >= 30.0
    assert app.SEND_BYTES_TIMEOUT_S > terminals._DRAIN_PIECE_TIMEOUT_S
    assert terminals._DRAIN_PIECE_TIMEOUT_S == app.BROADCAST_SEND_TIMEOUT_S


@pytest.mark.asyncio
async def test_stall_probe_reports_once_and_reports_recovery(monkeypatch, caplog):
    activity: dict[str, float] = {}
    svc, session, _ = _make(_StuckFirstFrame(), activity_at=activity.get)
    session.handle.stall_state = lambda: {"queued": 42, "pump_alive": True}
    now = time.monotonic()
    svc._last_output_at[session.id] = now - 120  # silent for two minutes...
    activity["pane-1"] = now - 5  # ...while its CLI kept working
    with caplog.at_level(logging.WARNING, logger="agent_team_backend"):
        svc._probe_output_stalls()
        svc._probe_output_stalls()  # still stalled: no second line
        stalled = [r.getMessage() for r in caplog.records if "pty output stalled" in r.getMessage()]
        assert len(stalled) == 1
        assert "session=t-stall" in stalled[0]
        for field in ("draining=False", "barrier_locked=False", "out_buf_bytes=0",
                      "queued=42", "pump_alive=True"):
            assert field in stalled[0]
        svc._note_output(session)
        svc._note_output(session)  # one recovery line, not one per output
    recovered = [r.getMessage() for r in caplog.records if "pty output recovered" in r.getMessage()]
    assert len(recovered) == 1
    if svc._stall_probe is not None:
        svc._stall_probe.cancel()


@pytest.mark.asyncio
async def test_stall_probe_ignores_an_idle_pane(caplog):
    activity: dict[str, float] = {}
    svc, session, _ = _make(_StuckFirstFrame(), activity_at=activity.get)
    now = time.monotonic()
    svc._last_output_at[session.id] = now - 120
    # The turn's own end, a moment after the frame that showed it: idle.
    activity["pane-1"] = now - 119
    with caplog.at_level(logging.WARNING, logger="agent_team_backend"):
        svc._probe_output_stalls()
        # No activity known at all: nothing to compare, nothing reported.
        activity.clear()
        svc._probe_output_stalls()
    assert "pty output stalled" not in caplog.text
    if svc._stall_probe is not None:
        svc._stall_probe.cancel()


def test_pane_activity_reader_reads_hook_and_log_activity_only(monkeypatch):
    monkeypatch.setattr(app, "_pane_activity", {
        "a": {"source": "hook", "ts_monotonic": 5.0},
        "b": {"source": "log", "ts_monotonic": 6.0},
        "c": {"source": "", "ts_monotonic": 7.0},
    })
    monkeypatch.setattr(app, "_current_pane_id", lambda pane_id: pane_id)
    assert app._pane_cli_activity_at("a") == 5.0
    assert app._pane_cli_activity_at("b") == 6.0
    assert app._pane_cli_activity_at("c") is None
    assert app._pane_cli_activity_at("missing") is None


@pytest.mark.asyncio
async def test_output_idle_s_is_the_quietest_gap_of_the_named_sessions():
    svc, session, _ = _make(_StuckFirstFrame())
    now = time.monotonic()
    svc._last_output_at[session.id] = now - 90
    svc._last_output_at["other"] = now - 5
    assert 89 <= svc.output_idle_s([session.id]) <= 91
    # The newest output of any of them counts.
    assert svc.output_idle_s([session.id, "other"]) <= 6
    assert svc.output_idle_s(["unknown"]) is None
    if svc._stall_probe is not None:
        svc._stall_probe.cancel()
