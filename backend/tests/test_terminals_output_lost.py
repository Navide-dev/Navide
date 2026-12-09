"""Output the window never got is announced, and what is still on its way is
counted.

Three places drop PTY output on purpose: a drain that stops waiting for a
stuck frame gives up on the rest of its flush, _close cancels a drain still
on the wire, and the overflow guard drops the oldest buffered chunks while a
drain is stalled. Each used to be visible only in the backend log, so the
pane simply showed less than the CLI printed. Each now sends
terminal.output_lost to the window.

output_backlog_bytes is what a turn end reports as still to arrive: bytes
buffered for the pane plus the unsent part of a drain on the wire.
"""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace

import pytest

from agent_team_backend import terminals
from agent_team_backend.terminals import TerminalService

_PIECE = 64 * 1024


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


class _Sink:
    """Records every event; the first output frame never goes out."""

    def __init__(self) -> None:
        self.frames: list[bytes] = []
        self.events: list[dict] = []
        self.never = asyncio.Event()

    async def __call__(self, event) -> None:
        if not isinstance(event, (bytes, bytearray)):
            self.events.append(event)
            return
        self.frames.append(bytes(event))
        if len(self.frames) == 1:
            await self.never.wait()

    def lost(self) -> list[dict]:
        return [e["payload"] for e in self.events if e.get("type") == "terminal.output_lost"]


def _make(emit) -> tuple[TerminalService, SimpleNamespace]:
    svc = TerminalService(emit)
    session = SimpleNamespace(
        id="t-lost",
        handle=_FakeHandle(),
        closed=False,
        pane_id="pane-1",
        sequence=0,
        output_log_fp=None,
        agent_key="claude",
    )
    svc._sessions[session.id] = session
    return svc, session


@pytest.mark.asyncio
async def test_a_drain_that_gives_up_announces_the_bytes_it_dropped(monkeypatch):
    monkeypatch.setattr(terminals, "_DRAIN_PIECE_TIMEOUT_S", 0.2)
    sink = _Sink()
    svc, session = _make(sink)
    svc._out_buffers[session.id] = [b"a" * (_PIECE * 3)]
    svc._out_buf_bytes[session.id] = _PIECE * 3
    svc._flush_output(session)
    await asyncio.sleep(0.5)
    assert sink.lost() == [{
        "terminal_session_id": "t-lost", "session_id": "t-lost",
        "pane_id": "pane-1", "bytes": _PIECE * 2,
    }]
    sink.never.set()
    await asyncio.sleep(0.05)


@pytest.mark.asyncio
async def test_close_cancelling_a_drain_announces_its_unsent_bytes(monkeypatch):
    monkeypatch.setattr(terminals, "_DRAIN_PIECE_TIMEOUT_S", 3600.0)
    sink = _Sink()
    svc, session = _make(sink)
    svc._out_buffers[session.id] = [b"a" * (_PIECE * 2 + 10)]
    svc._out_buf_bytes[session.id] = _PIECE * 2 + 10
    svc._flush_output(session)
    await asyncio.sleep(0.05)
    drain = svc._drain_tasks.pop(session.id)
    drain.cancel()
    await asyncio.wait({drain})
    await asyncio.sleep(0.05)
    assert [p["bytes"] for p in sink.lost()] == [_PIECE + 10]
    sink.never.set()
    await asyncio.sleep(0.05)


@pytest.mark.asyncio
async def test_an_overflow_episode_is_logged_and_announced_with_its_total(monkeypatch, caplog):
    """The start warning names only the first drop; a W2b run silently lost
    47MB with one line logged. The episode's end logs and announces the total."""
    monkeypatch.setattr(terminals, "_DRAIN_PIECE_TIMEOUT_S", 3600.0)
    monkeypatch.setattr(terminals, "_BUF_CAP", 100)
    sink = _Sink()
    svc, session = _make(sink)
    svc._absorb_output(session, b"x" * 10, 10)
    svc._flush_output(session)
    await asyncio.sleep(0.05)
    assert session.id in svc._drain_tasks
    for _ in range(5):
        svc._absorb_output(session, b"y" * 60, 60)
    await asyncio.sleep(0.05)
    assert sink.lost() == []  # announced when the episode ends
    with caplog.at_level(logging.WARNING, logger="agent_team_backend"):
        sink.never.set()
        await asyncio.sleep(0.2)
    assert [p["bytes"] for p in sink.lost()] == [240]
    assert "pty output drop episode ended session=t-lost agent=claude total=240 bytes" in caplog.text
    assert session.id not in svc._drain_tasks


@pytest.mark.asyncio
async def test_output_backlog_counts_buffered_and_in_flight_bytes(monkeypatch):
    monkeypatch.setattr(terminals, "_DRAIN_PIECE_TIMEOUT_S", 3600.0)
    sink = _Sink()
    svc, session = _make(sink)
    assert svc.output_backlog_bytes("pane-1") == 0
    svc._out_buffers[session.id] = [b"a" * (_PIECE * 2)]
    svc._out_buf_bytes[session.id] = _PIECE * 2
    svc._flush_output(session)
    await asyncio.sleep(0.05)
    # The first piece is on the wire, the second waits behind it.
    svc._out_buffers[session.id] = [b"b" * 7]
    svc._out_buf_bytes[session.id] = 7
    assert svc.output_backlog_bytes("pane-1") == _PIECE * 2 + 7
    assert svc.output_backlog_bytes("other-pane") == 0
    sink.never.set()
    await asyncio.sleep(0.1)
    # Everything went out, the buffered bytes on the drain that followed.
    assert svc.output_backlog_bytes("pane-1") == 0


@pytest.mark.asyncio
async def test_a_resize_barrier_that_empties_the_buffer_ends_the_episode():
    """The barrier emits the remainder itself, so it is also where an overflow
    episode can end: with nothing left buffered, its total is announced."""
    sink = _Sink()
    sink.never.set()
    svc, session = _make(sink)
    svc._drop_episode[session.id] = 123
    svc._out_dropped[session.id] = 123
    svc._out_buffers[session.id] = [b"tail"]
    svc._out_buf_bytes[session.id] = 4
    await svc.drain_output(session.id)
    await asyncio.sleep(0.05)
    assert [p["bytes"] for p in sink.lost()] == [123]
    assert session.id not in svc._drop_episode
