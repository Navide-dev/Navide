"""JSON control messages go out ahead of queued terminal-output frames.

W2b (0.2.55) measured one window's socket under a slow renderer: every pane's
64 KB output frames and every JSON reply shared one FIFO send lock, so a ping
waited behind one frame per streaming pane — p50 about 400 ms, max 1.1 s at
8 ms per frame. Session now hands the lock to a waiting JSON send before any
waiting output frame; output frames, and JSON sent through the PTY output
sink (terminal.exit), keep their FIFO order among themselves.
"""

from __future__ import annotations

import asyncio
import json
import time

import pytest

from agent_team_backend import app as app_module
from agent_team_backend import send_priority
from agent_team_backend.send_priority import PriorityLock

# Always reference app_module attributes at call time: another test reloads
# the app module mid-suite.

FRAME_S = 0.02  # a slow consumer takes one output frame every 20 ms


class SlowSocket:
    """Fake websocket: each output frame takes FRAME_S to go out, a JSON
    message a moment; records what went out, in order."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, object, float]] = []

    async def send_bytes(self, data: bytes) -> None:
        await asyncio.sleep(FRAME_S)
        self.sent.append(("bytes", data, time.monotonic()))

    async def send_json(self, data: dict) -> None:
        await asyncio.sleep(0.001)
        self.sent.append(("json", data, time.monotonic()))


def _frame(pane: int, seq: int) -> bytes:
    return json.dumps({"pane": pane, "seq": seq}).encode()


async def _flood(session, panes: int, frames: int) -> None:
    """One drain per pane, each sending its frames one after another — the
    shape of TerminalService's per-session drains."""

    async def drain(pane: int) -> None:
        for seq in range(frames):
            await session.send_bytes(_frame(pane, seq))

    await asyncio.gather(*(drain(p) for p in range(panes)))


async def test_json_reply_skips_queued_output_frames() -> None:
    sock = SlowSocket()
    session = app_module.Session(sock)  # type: ignore[arg-type]
    flood = asyncio.create_task(_flood(session, panes=10, frames=5))
    await asyncio.sleep(FRAME_S * 2.5)  # mid-flood: ten frames queued
    asked = time.monotonic()
    await session.send_json({"type": "ping"})
    latency = time.monotonic() - asked
    await flood
    # Before: behind all ten queued frames (~0.2 s). After: behind at most the
    # frame on the wire. FRAME_S * 4 leaves room for Windows' ~15.6 ms timer tick
    # while staying well under the ~0.2 s a queued reply used to wait.
    assert latency < FRAME_S * 4, f"ping waited {latency * 1000:.0f} ms"


async def test_output_order_is_unchanged_per_pane_and_overall() -> None:
    sock = SlowSocket()
    session = app_module.Session(sock)  # type: ignore[arg-type]
    flood = asyncio.create_task(_flood(session, panes=4, frames=6))
    pings = []
    for i in range(5):
        await asyncio.sleep(FRAME_S * 1.3)
        pings.append(asyncio.create_task(session.send_json({"type": "ping", "n": i})))
    await asyncio.gather(flood, *pings)

    frames = [json.loads(d) for kind, d, _ in sock.sent if kind == "bytes"]
    for pane in range(4):
        assert [f["seq"] for f in frames if f["pane"] == pane] == list(range(6))
    # Round-robin across panes exactly as the FIFO lock handed it out.
    assert [f["seq"] for f in frames] == sorted(f["seq"] for f in frames)
    replies = [d["n"] for kind, d, _ in sock.sent if kind == "json"]
    assert replies == list(range(5))


@pytest.mark.parametrize("event_type", ["terminal.exit", "terminal.output_lost"])
async def test_terminal_session_json_stays_behind_queued_output(event_type) -> None:
    """JSON about a terminal session (everything the PTY output sink sends:
    terminal.exit and the like) keeps its place after the frames queued
    before it, while a reply sent at the same moment goes ahead."""
    sock = SlowSocket()
    session = app_module.Session(sock)  # type: ignore[arg-type]
    first = asyncio.create_task(session.send_bytes(_frame(0, 0)))
    await asyncio.sleep(0)
    queued = asyncio.create_task(session.send_bytes(_frame(0, 1)))
    await asyncio.sleep(0)
    event = asyncio.create_task(session.send_json(
        {"type": event_type, "payload": {"terminal_session_id": "sid-1"}}
    ))
    await asyncio.sleep(0)
    reply = asyncio.create_task(session.send_json({"type": "ping"}))
    await asyncio.gather(first, queued, event, reply)
    sent = [d if kind == "json" else kind for kind, d, _ in sock.sent]
    assert [s["type"] if isinstance(s, dict) else s for s in sent] == [
        "bytes", "ping", "bytes", event_type,
    ]


async def test_priority_lock_never_starves_ordered_holders(monkeypatch) -> None:
    monkeypatch.setattr(send_priority, "MAX_PRIORITY_RUN", 3)
    lock = PriorityLock()
    order: list[str] = []

    async def take(name: str, priority: bool) -> None:
        async with lock.hold(priority=priority):
            order.append(name)
            await asyncio.sleep(0)

    async with lock.hold(priority=False):
        tasks = [asyncio.create_task(take(f"o{i}", False)) for i in range(2)]
        tasks += [asyncio.create_task(take(f"p{i}", True)) for i in range(7)]
        await asyncio.sleep(0)
    await asyncio.gather(*tasks)
    assert order == ["p0", "p1", "p2", "o0", "p3", "p4", "p5", "o1", "p6"]
    assert not lock.locked()


async def test_priority_lock_cancelled_waiter_passes_the_lock_on() -> None:
    lock = PriorityLock()
    got: list[str] = []

    async def take(name: str, priority: bool) -> None:
        async with lock.hold(priority=priority):
            got.append(name)

    async with lock.hold(priority=False):
        cancelled = asyncio.create_task(take("cancelled", True))
        waiting = asyncio.create_task(take("waiting", False))
        await asyncio.sleep(0)
        cancelled.cancel()
    await asyncio.gather(waiting, return_exceptions=True)
    with pytest.raises(asyncio.CancelledError):
        await cancelled
    assert got == ["waiting"]
    assert not lock.locked()


async def test_priority_lock_handed_then_cancelled_releases() -> None:
    lock = PriorityLock()
    got: list[str] = []

    async def take(name: str) -> None:
        async with lock.hold(priority=True):
            got.append(name)

    async with lock.hold(priority=False):
        first = asyncio.create_task(take("first"))
        second = asyncio.create_task(take("second"))
        await asyncio.sleep(0)
    # The lock was handed to `first`, which is cancelled before it runs.
    first.cancel()
    await asyncio.gather(first, second, return_exceptions=True)
    assert got == ["second"]
    assert not lock.locked()


class _IdleHandle:
    def read(self, _n: int) -> bytes:
        raise BlockingIOError

    def pause_reading(self) -> None:
        pass

    def resume_reading(self) -> None:
        pass


async def test_turn_end_backlog_counts_frames_the_json_jumped(monkeypatch) -> None:
    """A turn end that goes out ahead of queued output frames must still count
    them in output_backlog_bytes (W2's turn-end tail), or the window would take
    the turn's late output for new work and mark the pane running again."""
    from types import SimpleNamespace

    from agent_team_backend import terminals

    monkeypatch.setattr(terminals, "_DRAIN_PIECE_TIMEOUT_S", 3600.0)
    release = asyncio.Event()
    backlog_when_sent: list[int] = []

    class WireSocket:
        def __init__(self) -> None:
            self.sent: list[str] = []

        async def send_bytes(self, data: bytes) -> None:
            if not self.sent:
                await release.wait()  # the first frame holds the wire
            self.sent.append("bytes")

        async def send_json(self, data: dict) -> None:
            backlog_when_sent.append(svc.output_backlog_bytes("pane-2"))
            self.sent.append(data["type"])

    sock = WireSocket()
    window = app_module.Session(sock)  # type: ignore[arg-type]

    async def emit(event) -> None:
        await window.send_bytes(event)

    svc = terminals.TerminalService(emit)
    for n in (1, 2):
        session = SimpleNamespace(
            id=f"t-{n}", handle=_IdleHandle(), closed=False, pane_id=f"pane-{n}",
            sequence=0, output_log_fp=None, agent_key="claude",
        )
        svc._sessions[session.id] = session
        svc._out_buffers[session.id] = [b"x" * (100 * n)]
        svc._out_buf_bytes[session.id] = 100 * n
        svc._flush_output(session)
        await asyncio.sleep(0.01)
    # pane-1's frame is on the wire; pane-2's 200 bytes wait at the lock.
    assert svc.output_backlog_bytes("pane-2") == 200
    turn_end = asyncio.create_task(window.send_json({
        "type": "agent.activity",
        "payload": {"pane_id": "pane-2", "event_type": "turn_complete"},
    }))
    await asyncio.sleep(0.01)
    release.set()
    await turn_end
    await asyncio.sleep(0.01)
    assert sock.sent == ["bytes", "agent.activity", "bytes"]
    assert backlog_when_sent == [200]
    assert svc.output_backlog_bytes("pane-2") == 0
