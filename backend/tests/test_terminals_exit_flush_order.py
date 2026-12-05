"""A command's last output reaches the window complete and ahead of its
terminal.exit.

_close flushes what is still buffered by starting a drain, and that drain
creates its output send a loop turn after it starts (_emit_frame). An exit
emitted beside it then went out first: the window saw the exit, and the
command's last lines (an install's error, say) after it or not at all. Seen
in CI as test_onboarding_run's "brewing" missing when the exit was observed.

Structural, no timing: the PTY is a fake whose read hands back the last
output and then EOF in one readable callback, and the sink records the order
in which sends start.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from agent_team_backend.terminals import TerminalService, TerminalSession


class _LastWordsThenEof:
    """A PTY whose child printed its last words and exited: each read hands
    back the next queued chunk, then EOF. Records reader pauses."""

    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = list(chunks)
        self.paused = False

    def queue(self, chunk: bytes) -> None:
        self._chunks.append(chunk)

    def read(self, _n: int) -> bytes:
        if self._chunks:
            return self._chunks.pop(0)
        return b""

    def write(self, data: bytes) -> int:
        return len(data)

    def pause_reading(self) -> None:
        self.paused = True

    def resume_reading(self) -> None:
        self.paused = False

    def stop_reading(self) -> None:
        pass

    def close(self) -> None:
        pass

    def watch_writable(self, loop, callback) -> None:
        pass

    def unwatch_writable(self) -> None:
        pass


class _Exited:
    """A child already reaped with exit code 3."""

    pid = 999_999
    returncode = 3

    def poll(self) -> int:
        return 3

    def wait(self, timeout: float | None = None) -> int:
        return 3


class _Sink:
    """Records sends in the order they start. The first output frame can be
    held (a window slow to take it) until `release` is set."""

    def __init__(self, *, hold_first_frame: bool = False) -> None:
        self.started: list[Any] = []
        self.release = asyncio.Event()
        if not hold_first_frame:
            self.release.set()
        self._frames = 0

    async def __call__(self, event: Any) -> None:
        self.started.append(event)
        if isinstance(event, (bytes, bytearray)):
            self._frames += 1
            if self._frames == 1:
                await self.release.wait()

    def exit_index(self) -> int:
        for i, event in enumerate(self.started):
            if isinstance(event, dict) and event.get("type") == "terminal.exit":
                return i
        raise AssertionError(f"no terminal.exit in {self.started!r}")

    def output_before(self, index: int) -> bytes:
        return b"".join(
            _payload(bytes(e)) for e in self.started[:index] if isinstance(e, (bytes, bytearray))
        )


def _payload(frame: bytes) -> bytes:
    """The PTY bytes of one output frame: type, sequence (4), then the
    session id and pane id, each behind its one-byte length."""
    pos = 5
    pos += 1 + frame[pos]
    pos += 1 + frame[pos]
    return frame[pos:]


def _session(svc: TerminalService, handle: _LastWordsThenEof) -> TerminalSession:
    session = TerminalSession(
        id="t-exit-order",
        pane_id="pane-exit-order",
        agent_key="onboarding-run",
        command=["sh"],
        cwd="/",
        handle=handle,  # type: ignore[arg-type]
        proc=_Exited(),  # type: ignore[arg-type]
    )
    svc._sessions[session.id] = session
    return session


async def _until_exit(sink: _Sink) -> int:
    for _ in range(200):
        try:
            return sink.exit_index()
        except AssertionError:
            await asyncio.sleep(0)
    return sink.exit_index()


@pytest.mark.asyncio
async def test_last_output_read_with_eof_goes_out_before_the_exit() -> None:
    # The CI case: the readable callback reads the last line and EOF
    # together, so _close's own flush is what carries the output.
    sink = _Sink()
    svc = TerminalService(sink)
    session = _session(svc, _LastWordsThenEof([b"brewing\r\n"]))
    svc._on_readable(session)
    assert session.closed
    exit_at = await _until_exit(sink)
    assert sink.output_before(exit_at) == b"brewing\r\n"
    assert sink.started[exit_at]["payload"]["exit_code"] == 3


@pytest.mark.asyncio
async def test_exit_while_the_reader_is_paused_on_a_drain_waits_for_the_output() -> None:
    # The reader is paused behind a drain whose frame the window is slow to
    # take; more output lands meanwhile, then the child exits. _close cancels
    # that drain (its frame stays on the wire) and flushes the rest: the exit
    # still comes after every byte, in order.
    sink = _Sink(hold_first_frame=True)
    svc = TerminalService(sink)
    handle = _LastWordsThenEof([b"first\r\n"])
    session = _session(svc, handle)
    svc._absorb_output(session, handle.read(4096), 7)
    svc._out_handles.pop(session.id).cancel()
    svc._flush_output(session)
    assert handle.paused
    for _ in range(5):
        await asyncio.sleep(0)
    assert session.id in svc._drain_tasks  # its frame is held by the window
    handle.queue(b"failed: exit 3\r\n")
    svc._on_readable(session)  # last words, then EOF
    assert session.closed
    sink.release.set()
    exit_at = await _until_exit(sink)
    assert sink.output_before(exit_at) == b"first\r\nfailed: exit 3\r\n"
    assert len(sink.started) == exit_at + 1  # nothing after the exit
