"""Regression: a CLI in the tty's foreground group must not outlive its pane.

On macOS every pane runs `navide-pane /bin/zsh -ilc <cli>`. The interactive
zsh has job control, so it moves the CLI into a process group of its own and
makes that group the tty's foreground group; the helper (the PTY child the
backend tracks) stays in the session leader's group. The SIGTERM rounds
already signal both groups, but the SIGKILL escalation only reached the
helper's group: a CLI still busy in its SIGTERM hooks when the grace ran out
lost its parent and was adopted by launchd. On 2026-11-29 that is how 28
claude processes (~8.5 GB) were found under launchd during a shutdown stall:
kill_all SIGKILLed 23 helpers (exit=-9) and never reached the
breakaway-descendant net, which depends on a `ps` snapshot.

The probe mirrors that layout: a root that survives SIGTERM while it waits
for its child (the helper forwards SIGTERM and SIGHUP instead of dying), and a
child that moves itself into its own foreground group and survives both
signals (a CLI still running its exit hooks — the master close's SIGHUP does
not stop it either). `ps` is
stubbed out to fail, as it does under the load that produced the incident, so
the only thing that can put the child down is a kill aimed at its group.
"""

from __future__ import annotations

import asyncio
import os
import re
import subprocess
import sys
import time
from typing import Any

import pytest

from agent_team_backend import osplat, terminals
from agent_team_backend.terminals import TerminalService

pytestmark = pytest.mark.skipif(
    not hasattr(os, "setsid"), reason="POSIX process groups and job control"
)

_PROBE = r"""
import os, signal, sys, time
signal.signal(signal.SIGTERM, signal.SIG_IGN)
signal.signal(signal.SIGHUP, signal.SIG_IGN)
pid = os.fork()
if pid == 0:
    os.setpgid(0, 0)
    signal.signal(signal.SIGTTOU, signal.SIG_IGN)
    os.tcsetpgrp(0, os.getpgrp())
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    sys.stdout.write("PROBE:%d\n" % os.getpid())
    sys.stdout.flush()
    time.sleep(60)
    os._exit(0)
while True:
    try:
        os.waitpid(pid, 0)
        break
    except InterruptedError:
        pass
"""


def _frame_data(frame: bytes) -> bytes:
    off = 6 + frame[5]
    off += 1 + frame[off]
    return frame[off:]


def _collect(received: list[str]):
    async def emit(event: Any) -> None:
        if isinstance(event, (bytes, bytearray)):
            received.append(_frame_data(bytes(event)).decode("utf-8", "replace"))

    return emit


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # A zombie still answers kill(0); it is dead for our purposes.
    try:
        done, _ = os.waitpid(pid, os.WNOHANG)
        return done == 0
    except ChildProcessError:
        return osplat.process_tree.is_alive(pid)


async def _spawn_probe(svc: TerminalService, received: list[str]) -> tuple[Any, int]:
    session = svc.create(
        pane_id="p1", agent_key=None,
        command=[sys.executable, "-u", "-c", _PROBE], cwd=".",
    )
    for _ in range(500):
        await asyncio.sleep(0.01)
        m = re.search(r"PROBE:(\d+)", "".join(received))
        if m:
            child = int(m.group(1))
            # The foreground switch has happened once the probe printed.
            assert session.handle.foreground_group() == child
            return session, child
    raise AssertionError("probe never reported its child pid")


async def _wait_dead(pid: int, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _alive(pid):
            return True
        await asyncio.sleep(0.05)
    return not _alive(pid)


def _cleanup(pid: int) -> None:
    try:
        os.killpg(pid, 9)
    except OSError:
        pass


@pytest.mark.asyncio
async def test_kill_all_sigkills_the_foreground_group(monkeypatch) -> None:
    received: list[str] = []
    svc = TerminalService(_collect(received))
    session, child = await _spawn_probe(svc, received)
    monkeypatch.setattr(terminals, "_ps_snapshot", lambda: {})
    try:
        await svc.kill_all(grace=0.3)
        assert session.proc.poll() is not None
        assert await _wait_dead(child, 2.0), "CLI in the foreground group was orphaned"
    finally:
        _cleanup(child)


@pytest.mark.asyncio
async def test_kill_escalation_sigkills_the_foreground_group(monkeypatch) -> None:
    received: list[str] = []
    svc = TerminalService(_collect(received))
    session, child = await _spawn_probe(svc, received)
    monkeypatch.setattr(terminals, "_ps_snapshot", lambda: {})
    monkeypatch.setattr(terminals, "_KILL_ESCALATION_GRACE_S", 0.3)
    try:
        await svc.kill(session.id)
        assert await _wait_dead(child, 3.0), "CLI in the foreground group was orphaned"
    finally:
        _cleanup(child)


def test_foreground_group_check_refuses_a_group_outside_the_session() -> None:
    # This test process's own group belongs to pytest's session, not to a
    # pane's: it must never be treated as a pane's CLI group. The pane is a
    # child that leads a session of its own, as a PTY child does. (Not
    # session_leader=1: a macOS CI runner's pytest really is in launchd's
    # session 1.)
    pane = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"], start_new_session=True
    )
    try:
        assert os.getsid(pane.pid) == pane.pid
        assert not terminals._fg_group_in_session(os.getpgrp(), session_leader=pane.pid)
        assert not terminals._fg_group_in_session(0, session_leader=os.getsid(0))
    finally:
        pane.kill()
        pane.wait()


@pytest.mark.asyncio
async def test_kill_all_sends_sigterm_in_waves(monkeypatch) -> None:
    """Every CLI runs its exit hooks on SIGTERM; signalling a hundred at once
    forked ~1000 hook shells in the same second and stalled a macOS shutdown.
    The sweep sends SIGTERM in waves and starts the next one as soon as the
    previous wave has exited."""
    monkeypatch.setattr(terminals, "_SHUTDOWN_WAVE_SIZE", 2)
    # Far past a loaded runner's SIGTERM-to-exit time: a wave must start
    # because the previous one exited, never because the gap ran out.
    monkeypatch.setattr(terminals, "_SHUTDOWN_WAVE_GAP_S", 10.0)
    svc = TerminalService(_collect([]))
    sessions = [
        svc.create(pane_id=f"p{i}", agent_key=None, command=["sleep", "30"], cwd="/")
        for i in range(5)
    ]
    roots = {s.proc.pid: i for i, s in enumerate(sessions)}
    # Per SIGTERM: which sessions had exited, and how many times kill_all had
    # yielded to the loop. Counting exits alone cannot tell "same wave" from
    # "next wave": sleep dies on SIGTERM at once, so the first session of a
    # wave may already be reaped when the second one is signalled.
    exited: list[set[int]] = []
    yields: list[int] = []
    sleeps = 0
    real_kill = osplat.process_tree.kill_group
    real_sleep = asyncio.sleep

    def recording(gid: int, *, force: bool) -> None:
        if not force and gid in roots:
            exited.append({i for i, s in enumerate(sessions) if s.proc.poll() is not None})
            yields.append(sleeps)
        real_kill(gid, force=force)

    async def counting_sleep(delay: float, *args: Any, **kwargs: Any) -> Any:
        nonlocal sleeps
        sleeps += 1
        return await real_sleep(delay, *args, **kwargs)

    monkeypatch.setattr(osplat.process_tree, "kill_group", recording)
    monkeypatch.setattr(terminals.asyncio, "sleep", counting_sleep)
    await svc.kill_all(grace=2.0)
    assert all(s.proc.poll() is not None for s in sessions)
    assert len(exited) == 5
    # Each wave goes out back to back, with no wait inside it...
    assert yields[0] == yields[1] and yields[2] == yields[3]
    # ...and only once the previous wave has exited.
    assert exited[0] == set() and exited[1] <= {0}
    assert {0, 1} <= exited[2] and exited[3] <= {0, 1, 2}
    assert {0, 1, 2, 3} <= exited[4]


@pytest.mark.asyncio
async def test_a_stuck_wave_does_not_hold_the_next_one_past_the_gap(monkeypatch) -> None:
    monkeypatch.setattr(terminals, "_SHUTDOWN_WAVE_SIZE", 1)
    monkeypatch.setattr(terminals, "_SHUTDOWN_WAVE_GAP_S", 0.1)
    svc = TerminalService(_collect([]))
    sessions = [
        svc.create(
            pane_id=f"p{i}", agent_key=None,
            command=["sh", "-c", 'trap "" TERM; sleep 30'], cwd="/",
        )
        for i in range(3)
    ]
    roots = {s.proc.pid for s in sessions}
    await asyncio.sleep(0.3)  # let the traps install
    # When each root got its SIGTERM. Timed from the waves themselves, not
    # around kill_all: its process snapshot and per-session lookups come before
    # the first wave and take what a loaded runner gives them.
    term_at: list[float] = []
    real_kill = osplat.process_tree.kill_group

    def recording(gid: int, *, force: bool) -> None:
        if not force and gid in roots:
            term_at.append(time.monotonic())
        real_kill(gid, force=force)

    monkeypatch.setattr(osplat.process_tree, "kill_group", recording)
    grace = 2.0
    await svc.kill_all(grace=grace)
    assert len(term_at) == 3
    # No wave exits (TERM is trapped), so each next wave goes out when the
    # 0.1s gap runs out. The bound is far above the gap, for a loaded runner,
    # and far below the grace a wave stuck behind the last one would wait.
    for earlier, later in zip(term_at, term_at[1:]):
        assert later - earlier < grace / 2
