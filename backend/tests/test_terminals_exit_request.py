"""A CLI on Windows is asked to shut down before it is terminated.

The Windows seam is played on real children: `soft_kill_is_final` set, every
kill_group a SIGKILL whatever `force` says, and request_exit a SIGINT. Two
things must hold however the CLI answers: nothing outlives the sweep, and the
sweep never runs longer than the grace the vendor declared plus the reap.
"""
from __future__ import annotations

import asyncio
import os
import signal
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from agent_team_backend import osplat, terminals as terminals_module
from agent_team_backend.cli_vendors.registry import vendor
from agent_team_backend.terminals import TerminalService

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="plays the Windows seam with POSIX signals"
)

GRACE_S = vendor("claude").shutdown.grace_s


class _WindowsSeam:
    def __init__(self) -> None:
        self.asked: list[list[int]] = []
        self.kills: list[tuple[int, bool]] = []
        self.reachable = True

    def request_exit(self, pids, timeout: float) -> set[int]:
        self.asked.append(list(pids))
        if not self.reachable:
            return set()
        for pid in pids:
            os.kill(pid, signal.SIGINT)
        return set(pids)


@pytest.fixture
def seam(monkeypatch: pytest.MonkeyPatch) -> _WindowsSeam:
    fake = _WindowsSeam()

    def kill_group(gid: int, *, force: bool) -> None:
        fake.kills.append((gid, force))
        os.killpg(gid, signal.SIGKILL)

    monkeypatch.setattr(osplat.process_tree, "soft_kill_is_final", True, raising=False)
    monkeypatch.setattr(osplat.process_tree, "request_exit", fake.request_exit)
    monkeypatch.setattr(osplat.process_tree, "kill_group", kill_group)
    return fake


class _Panes:
    """Real children, each known to have its handler in place."""

    def __init__(self, tmp_path: Path) -> None:
        self.tmp_path = tmp_path
        self.svc = TerminalService(emit=self._emit)

    async def _emit(self, event: Any) -> None:
        return None

    async def open(self, name: str, *, obeys: bool, agent: str = "claude"):
        code = (
            "import signal, sys, time, pathlib\n"
            f"base = pathlib.Path({str(self.tmp_path)!r})\n"
            "def end(*_):\n"
            f"    (base / '{name}.saved').write_text('ok')\n"
            "    sys.exit(0)\n"
            f"signal.signal(signal.SIGINT, {'end' if obeys else 'signal.SIG_IGN'})\n"
            f"(base / '{name}.armed').write_text('ok')\n"
            "while True: time.sleep(0.05)\n"
        )
        session = self.svc.create(
            pane_id=name, agent_key=agent, command=[sys.executable, "-c", code], cwd="/"
        )
        armed = self.tmp_path / f"{name}.armed"
        for _ in range(400):
            if armed.exists():
                return session
            await asyncio.sleep(0.05)
        raise AssertionError(f"{name} never started")

    def saved(self, name: str) -> bool:
        return (self.tmp_path / f"{name}.saved").exists()


@pytest.fixture
async def panes(tmp_path: Path) -> _Panes:
    return _Panes(tmp_path)


async def test_quit_lets_a_cli_save_before_it_goes(seam, panes, monkeypatch) -> None:
    closes: list[tuple[str, str]] = []
    real_close = panes.svc._close

    def close(session, *, reason, **kwargs):
        if not session.closed:
            closes.append((session.pane_id, session.pending_close_reason or reason))
        return real_close(session, reason=reason, **kwargs)

    monkeypatch.setattr(panes.svc, "_close", close)
    first = await panes.open("p1", obeys=True)
    second = await panes.open("p2", obeys=True)

    await panes.svc.kill_all()

    assert panes.saved("p1") and panes.saved("p2")
    assert first.proc.poll() == 0 and second.proc.poll() == 0
    # One request for all of them: each one costs a process start.
    assert len(seam.asked) == 1
    # Left on its own, but still a shutdown: any other reason clears the stamp
    # the next launch restores from.
    assert sorted(closes) == [("p1", "shutdown"), ("p2", "shutdown")]


async def test_quit_puts_down_a_cli_that_ignores_the_request(seam, panes) -> None:
    deaf = await panes.open("p1", obeys=False)
    polite = await panes.open("p2", obeys=True)

    started = time.monotonic()
    await panes.svc.kill_all()
    waited = time.monotonic() - started

    assert panes.saved("p2") and polite.proc.poll() == 0
    assert deaf.proc.poll() is not None, "a CLI outlived the sweep"
    assert (deaf.proc.pid, True) in seam.kills
    assert waited >= GRACE_S * 0.8


class _Clock:
    """The real loop with a clock only the test moves, one step per read."""

    def __init__(self, loop: asyncio.AbstractEventLoop, step: float = 0.0) -> None:
        self._real, self.step, self.now = loop, step, 0.0

    def time(self) -> float:
        self.now += self.step
        return self.now

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)


async def test_the_grace_includes_the_snapshot_and_the_asking(
    seam, panes, monkeypatch
) -> None:
    deaf = await panes.open("p1", obeys=False)
    clock = _Clock(asyncio.get_running_loop(), step=0.05)
    monkeypatch.setattr(panes.svc, "_loop", clock)
    real_snapshot, real_ask = terminals_module._ps_snapshot, seam.request_exit

    def snapshot():
        clock.now += 1.0
        return real_snapshot()

    def ask(pids, timeout):
        assert timeout <= GRACE_S - 1.0
        clock.now += 0.5
        return real_ask(pids, timeout)

    monkeypatch.setattr(terminals_module, "_ps_snapshot", snapshot)
    monkeypatch.setattr(osplat.process_tree, "request_exit", ask)
    killed_at: list[float] = []
    real_kill = osplat.process_tree.kill_group

    def kill_group(gid, *, force):
        killed_at.append(clock.now)
        real_kill(gid, force=force)

    monkeypatch.setattr(osplat.process_tree, "kill_group", kill_group)

    await panes.svc.kill_all()

    assert deaf.proc.poll() is not None
    assert GRACE_S - 0.2 <= killed_at[0] <= GRACE_S + 0.3, killed_at


async def test_a_snapshot_that_took_the_whole_grace_leaves_no_asking(
    seam, panes, monkeypatch
) -> None:
    session = await panes.open("p1", obeys=True)
    clock = _Clock(asyncio.get_running_loop())
    monkeypatch.setattr(panes.svc, "_loop", clock)
    real_snapshot = terminals_module._ps_snapshot

    def snapshot():
        clock.now += GRACE_S + 1.0
        clock.step = 0.05
        return real_snapshot()

    monkeypatch.setattr(terminals_module, "_ps_snapshot", snapshot)
    await panes.svc.kill_all()

    assert seam.asked == []
    assert session.proc.poll() is not None


async def test_a_request_that_reaches_nobody_kills_at_once(seam, panes) -> None:
    seam.reachable = False
    session = await panes.open("p1", obeys=True)
    await panes.svc.kill_all()
    assert session.proc.poll() == -signal.SIGKILL
    assert (session.proc.pid, False) in seam.kills


async def test_a_vendor_without_a_grace_is_not_asked(seam, panes) -> None:
    session = await panes.open("p1", obeys=True, agent="codex")
    await panes.svc.kill_all()
    assert seam.asked == []
    assert session.proc.poll() == -signal.SIGKILL


@pytest.mark.parametrize("force", [False, True])
async def test_closing_one_pane_asks_only_without_force(seam, panes, force) -> None:
    session = await panes.open("p1", obeys=True)
    await panes.svc.kill(session.id, force=force)
    assert await panes.svc.wait_until_reaped(session.id, timeout=10)
    assert panes.saved("p1") is not force
    assert session.proc.poll() == (-signal.SIGKILL if force else 0)


async def test_closing_one_pane_that_ignores_the_request_still_ends_it(seam, panes) -> None:
    session = await panes.open("p1", obeys=False)
    await panes.svc.kill(session.id, force=False)
    assert await panes.svc.wait_until_reaped(session.id, timeout=10)
    assert session.proc.poll() is not None
    assert session.id not in panes.svc._sessions
