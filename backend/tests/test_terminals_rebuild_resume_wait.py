"""A rebuild must not resume before the old CLI has written its last turn.

kill(force=True) sends SIGTERM and returns at once (closing a pane stays
instant), and the CLI writes the turn it was on from its SIGTERM handler. The
replacement --resume spawn used to start ~250ms before that write, so it read a
transcript without the last turn. create_async now waits for such a kill — and
only a spawn that resumes does.
"""

import asyncio
import os
import sys
import time

import pytest

from agent_team_backend import terminals
from agent_team_backend.terminals import TerminalService

# Process groups, a controlling tty and SIGTERM handlers: POSIX only.
pytestmark = pytest.mark.skipif(not hasattr(os, "setsid"), reason="POSIX signal semantics")

# The pane shape: a login shell whose job control runs the CLI in a foreground
# group of its own. The CLI writes its last turn HANDLER_DELAY seconds after
# SIGTERM, as a CLI flushing its transcript does; it ignores SIGHUP so only the
# SIGTERM path can write it.
_OLD_CLI = """
import os, signal, sys, time
transcript, delay = sys.argv[1], float(sys.argv[2])
pid = os.fork()
if pid == 0:
    signal.signal(signal.SIGTTOU, signal.SIG_IGN)
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    os.setpgid(0, 0)
    fd = os.open('/dev/tty', os.O_RDWR)
    os.tcsetpgrp(fd, os.getpgid(0))
    def _bye(*_a):
        time.sleep(delay)
        with open(transcript, 'a') as fh:
            fh.write('turn-2\\n')
        os._exit(0)
    signal.signal(signal.SIGTERM, _bye)
    os.write(1, b'PROBE:FG\\n')
    time.sleep(30)
    os._exit(0)
else:
    time.sleep(30)
"""

# The replacement CLI: prints the transcript it resumes from.
_NEW_CLI = """
import sys
with open(sys.argv[1]) as fh:
    turns = fh.read().split()
sys.stdout.write('TURNS:' + ','.join(turns) + '\\n')
sys.stdout.flush()
"""

HANDLER_DELAY = 0.4


def _frame_data(frame: bytes) -> bytes:
    assert frame[0] == 0x01
    off = 6 + frame[5]
    off += 1 + frame[off]
    return frame[off:]


def _collect(received: list[str]):
    async def emit(event):
        if isinstance(event, (bytes, bytearray)):
            received.append(_frame_data(bytes(event)).decode("utf-8", "replace"))
    return emit


async def _wait_for(received: list[str], text: str, ticks: int = 1000) -> bool:
    for _ in range(ticks):
        if any(text in chunk for chunk in received):
            return True
        await asyncio.sleep(0.01)
    return False


def _fake_resume_parser(monkeypatch: pytest.MonkeyPatch) -> None:
    # A plain python stand-in carries no vendor resume flag; mark the
    # replacement's command as the resume of session "sid-1".
    monkeypatch.setattr(
        terminals, "_resume_id_of",
        lambda _agent, command: "sid-1" if "RESUME" in command else "",
    )


async def _start_old_cli(svc, received, transcript, cwd):
    transcript.write_text("turn-1\n")
    session = svc.create(
        pane_id="p1", agent_key=None,
        command=[sys.executable, "-u", "-c", _OLD_CLI, str(transcript), str(HANDLER_DELAY)],
        cwd=cwd,
    )
    assert await _wait_for(received, "PROBE:FG"), f"old CLI never started: {''.join(received)!r}"
    return session


async def test_rebuild_resume_reads_the_turn_written_on_sigterm(tmp_path, monkeypatch):
    # Room for a loaded runner: the handler must finish inside the SIGKILL
    # grace, and the assertion is about ordering, not about that race.
    monkeypatch.setattr(terminals, "_KILL_ESCALATION_GRACE_S", 10.0)
    _fake_resume_parser(monkeypatch)
    received: list[str] = []
    svc = TerminalService(_collect(received))
    transcript = tmp_path / "transcript"
    old = await _start_old_cli(svc, received, transcript, str(tmp_path))

    await svc.kill(old.id, force=True)
    assert "turn-2" not in transcript.read_text(), "kill() waited for the CLI's handler"

    new = await svc.create_async(
        pane_id="p2", agent_key=None,
        command=[sys.executable, "-u", "-c", _NEW_CLI, str(transcript), "RESUME"],
        cwd=str(tmp_path),
    )
    try:
        assert await _wait_for(received, "TURNS:"), f"new CLI printed nothing: {''.join(received)!r}"
        out = "".join(received)
        assert "TURNS:turn-1,turn-2" in out, (
            f"the resumed CLI started before the old one wrote its last turn: {out!r}"
        )
    finally:
        await svc.kill(new.id)


async def test_plain_close_and_fresh_spawn_do_not_wait(tmp_path, monkeypatch):
    monkeypatch.setattr(terminals, "_KILL_ESCALATION_GRACE_S", 10.0)
    _fake_resume_parser(monkeypatch)
    received: list[str] = []
    svc = TerminalService(_collect(received))
    transcript = tmp_path / "transcript"
    old = await _start_old_cli(svc, received, transcript, str(tmp_path))

    started = time.monotonic()
    await svc.kill(old.id, force=True)
    closed_in = time.monotonic() - started
    # Closing returns before the CLI's handler is done: it never waits for it.
    assert "turn-2" not in transcript.read_text()
    assert closed_in < HANDLER_DELAY, f"closing the pane took {closed_in:.2f}s"

    # A spawn that resumes nothing goes ahead at once, kill or no kill.
    started = time.monotonic()
    fresh = await svc.create_async(
        pane_id="p2", agent_key=None,
        command=[sys.executable, "-u", "-c", "import time; time.sleep(5)"],
        cwd=str(tmp_path),
    )
    spawned_in = time.monotonic() - started
    try:
        assert "turn-2" not in transcript.read_text(), "a fresh spawn waited for the old CLI"
        assert spawned_in < HANDLER_DELAY, f"a fresh spawn took {spawned_in:.2f}s"
    finally:
        await svc.kill(fresh.id)


def test_resume_id_of_reads_the_vendor_parser():
    assert terminals._resume_id_of("codex", "codex resume xyz --yolo") == "xyz"
    assert terminals._resume_id_of("codex", "codex") == ""
    assert terminals._resume_id_of(None, "bash") == ""
