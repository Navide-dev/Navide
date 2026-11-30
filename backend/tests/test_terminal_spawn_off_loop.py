"""A platform whose PTY spawn blocks runs it off the event loop.

A Windows arm64 VM held the loop 3.3s inside winpty's `pty.spawn` while
opening the first pane after an upgrade (winpty itself was preloaded 5s
earlier), freezing every window's requests. `create_async` runs such a spawn
on a worker thread; a backend whose spawn returns at once (POSIX) keeps it
inline, so nothing changes there.
"""

from __future__ import annotations

import asyncio
import sys
import threading
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import osplat, pty_registry
from agent_team_backend.osplat import _posix, _windows
from agent_team_backend.terminals import TerminalService


class FakeHandle:
    def __init__(self, pid: int) -> None:
        self.proc = SimpleNamespace(pid=pid, wait=lambda timeout=None: 0)
        self.closed = False
        self.reading = False

    def start_reading(self, _loop: Any, _callback: Any) -> None:
        self.reading = True

    def close(self) -> None:
        self.closed = True


class BlockingBackend:
    """A spawn that parks its thread until the test releases it."""

    def __init__(self, *, spawn_blocks: bool) -> None:
        self.spawn_blocks = spawn_blocks
        self.release = threading.Event()
        self.entered = threading.Event()
        self.spawned_on: list[threading.Thread] = []
        self.handles: list[FakeHandle] = []

    def spawn(self, argv: Any, *, cwd: str, env: dict[str, str], rows: int, cols: int) -> FakeHandle:
        self.spawned_on.append(threading.current_thread())
        self.entered.set()
        assert self.release.wait(timeout=5), "test never released the spawn"
        handle = FakeHandle(pid=424242)
        self.handles.append(handle)
        return handle


@pytest.fixture()
def backend(monkeypatch: pytest.MonkeyPatch) -> BlockingBackend:
    fake = BlockingBackend(spawn_blocks=True)
    monkeypatch.setattr(osplat, "terminal_backend", fake)
    killed: list[Any] = []
    monkeypatch.setattr(osplat.process_tree, "group_of", lambda pid: pid)
    monkeypatch.setattr(osplat.process_tree, "kill_group", lambda pgid, force=False: killed.append(pgid))
    monkeypatch.setattr(pty_registry, "register", lambda *_a, **_k: None)
    monkeypatch.setattr(pty_registry, "unregister", lambda *_a, **_k: None)
    fake.killed = killed  # type: ignore[attr-defined]
    return fake


async def _noop_emit(_event: Any) -> None:
    return None


def _create(service: TerminalService, cwd: str) -> "asyncio.Task[Any]":
    # sys.executable: a command `shutil.which` resolves on every platform.
    return asyncio.create_task(
        service.create_async(pane_id="p1", agent_key=None, command=[sys.executable], cwd=cwd)
    )


async def _wait_entered(backend: BlockingBackend) -> None:
    assert await asyncio.to_thread(backend.entered.wait, 5)


async def test_the_loop_keeps_serving_while_a_blocking_spawn_runs(backend, tmp_path):
    service = TerminalService(_noop_emit)
    task = _create(service, str(tmp_path))
    await _wait_entered(backend)

    # The spawn is parked; the loop still answers other work promptly.
    ticks = 0
    for _ in range(20):
        await asyncio.wait_for(asyncio.sleep(0.005), timeout=1)
        ticks += 1
    assert ticks == 20
    assert not task.done()

    backend.release.set()
    session = await asyncio.wait_for(task, timeout=5)
    assert backend.spawned_on[0] is not threading.current_thread()
    assert service.get(session.id) is session
    assert backend.handles[0].reading


async def test_a_backend_that_does_not_block_spawns_inline(backend, tmp_path):
    backend.spawn_blocks = False
    backend.release.set()
    service = TerminalService(_noop_emit)
    session = await service.create_async(
        pane_id="p1", agent_key=None, command=[sys.executable], cwd=str(tmp_path)
    )
    assert backend.spawned_on == [threading.current_thread()]
    assert service.get(session.id) is session


async def test_a_create_cancelled_mid_spawn_tears_the_child_down(backend, tmp_path):
    service = TerminalService(_noop_emit)
    task = _create(service, str(tmp_path))
    await _wait_entered(backend)

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    # The thread is still inside spawn; once it returns, nobody owns the
    # child, so the manager must put it down instead of leaking it.
    backend.release.set()
    for _ in range(200):
        if backend.handles and backend.handles[0].closed:
            break
        await asyncio.sleep(0.01)
    handle = backend.handles[0]
    assert handle.closed
    assert backend.killed == [handle.proc.pid]  # type: ignore[attr-defined]
    assert not handle.reading
    assert service._sessions == {}


async def test_a_failing_blocking_spawn_raises_to_the_caller(backend, tmp_path, monkeypatch):
    def failing_spawn(*_a: Any, **_k: Any) -> Any:
        raise OSError("spawn failed: boom")

    monkeypatch.setattr(backend, "spawn", failing_spawn)
    service = TerminalService(_noop_emit)
    with pytest.raises(OSError, match="boom"):
        await service.create_async(
            pane_id="p1", agent_key=None, command=[sys.executable], cwd=str(tmp_path)
        )
    assert service._sessions == {}


def test_only_the_windows_backend_declares_a_blocking_spawn():
    assert _windows.WindowsTerminalBackend.spawn_blocks is True
    assert _posix.PosixTerminalBackend.spawn_blocks is False
