"""A Windows pane's child joins its Job Object only after pywinpty has started
it (the spawn takes no CREATE_SUSPENDED and no attribute list). Whatever it
started in that moment would escape TerminateJobObject; these pin that it is
enlisted right after, without leaking handles (0.2.38 Token leak precedent)."""
from __future__ import annotations

import inspect
import threading
import time
import types

import psutil
import pytest

from agent_team_backend.osplat import _windows


class FakeProc:
    tree: dict[int, list[int]] = {}
    gone: set[int] = set()
    on_list: list = []

    def __init__(self, pid: int) -> None:
        self.pid = pid

    def children(self, recursive: bool = False) -> list["FakeProc"]:
        for hook in list(FakeProc.on_list):
            hook()
        out: list[FakeProc] = []
        stack = list(FakeProc.tree.get(self.pid, []))
        while stack:
            pid = stack.pop(0)
            out.append(FakeProc(pid))
            stack.extend(FakeProc.tree.get(pid, []))
        return out

    def is_running(self) -> bool:
        return self.pid not in FakeProc.gone


@pytest.fixture()
def enlisted(monkeypatch: pytest.MonkeyPatch) -> list[tuple[int, int]]:
    FakeProc.tree, FakeProc.gone, FakeProc.on_list = {}, set(), []
    calls: list[tuple[int, int]] = []
    monkeypatch.setattr(_windows.psutil, "Process", FakeProc)
    monkeypatch.setattr(_windows, "_assign_to_job", lambda job, pid: calls.append((job, pid)))
    return calls


def test_children_started_before_the_job_are_enlisted(enlisted) -> None:
    FakeProc.tree = {100: [200, 201], 200: [300]}
    assert _windows._enlist_early_descendants(9, 100) == 3
    assert sorted(enlisted) == [(9, 200), (9, 201), (9, 300)]


def test_a_child_started_during_the_sweep_is_caught_by_the_next_pass(enlisted) -> None:
    FakeProc.tree = {100: [200]}
    passes = {"n": 0}

    def grow() -> None:
        passes["n"] += 1
        if passes["n"] == 2:  # 200 forked 210 before it was enlisted
            FakeProc.tree[200] = [210]

    FakeProc.on_list = [grow]
    _windows._enlist_early_descendants(9, 100)
    assert sorted(pid for _, pid in enlisted) == [200, 210]


def test_a_recycled_pid_is_never_put_in_the_job(enlisted) -> None:
    FakeProc.tree = {100: [200, 201]}
    FakeProc.gone = {201}
    _windows._enlist_early_descendants(9, 100)
    assert enlisted == [(9, 200)]


def test_a_failed_enlist_never_fails_the_spawn(monkeypatch: pytest.MonkeyPatch, enlisted) -> None:
    FakeProc.tree = {100: [200, 201]}

    def refuse(job: int, pid: int) -> None:
        if pid == 200:
            raise OSError("access denied")
        enlisted.append((job, pid))

    monkeypatch.setattr(_windows, "_assign_to_job", refuse)
    assert _windows._enlist_early_descendants(9, 100) == 2
    assert enlisted == [(9, 201)]


def test_a_root_that_already_exited_enlists_nothing(monkeypatch: pytest.MonkeyPatch, enlisted) -> None:
    def gone(pid: int):
        raise psutil.NoSuchProcess(pid)

    monkeypatch.setattr(_windows.psutil, "Process", gone)
    assert _windows._enlist_early_descendants(9, 100) == 0


def test_each_enlist_closes_its_process_handle_and_opens_no_token(monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[int] = []
    closed: list[int] = []
    tokens: list[object] = []

    def open_process(access: int, inherit: bool, pid: int) -> int:
        opened.append(pid)
        return 5000 + pid

    kernel32 = types.SimpleNamespace(
        OpenProcess=open_process,
        AssignProcessToJobObject=lambda job, handle: 1,
        CloseHandle=lambda handle: closed.append(handle) or 1,
        OpenProcessToken=lambda *a: tokens.append(a) or 1,
    )
    monkeypatch.setattr(_windows, "_kernel32", lambda: kernel32)
    FakeProc.tree, FakeProc.gone, FakeProc.on_list = {100: [200, 201]}, set(), []
    monkeypatch.setattr(_windows.psutil, "Process", FakeProc)
    _windows._enlist_early_descendants(9, 100)
    assert opened == [200, 201]
    assert closed == [5200, 5201]
    assert tokens == []


def test_the_pty_spawn_enlists_in_the_background_right_after_the_root() -> None:
    src = inspect.getsource(_windows)
    assert "            _assign_to_job(job, pid)\n            _enlist_in_background(job, pid)" in src


class _FakeKernel:
    def __init__(self) -> None:
        self.closed: list[int] = []

    def GetCurrentProcess(self) -> int:
        return -1

    def DuplicateHandle(self, src_proc, handle, dst_proc, out, access, inherit, options) -> int:
        out._obj.value = 7000 + handle
        return 1

    def CloseHandle(self, handle: int) -> int:
        self.closed.append(handle)
        return 1


def test_a_slow_process_table_never_delays_the_spawn(monkeypatch: pytest.MonkeyPatch) -> None:
    """A table read takes 9-19s on a loaded Windows host (the root cause of
    bug A); the spawn must answer without waiting for any of it."""
    kernel = _FakeKernel()
    release = threading.Event()
    swept: list[tuple[int, int]] = []

    def slow_sweep(job: int, pid: int) -> int:
        release.wait(10.0)  # one psutil table read under load
        swept.append((job, pid))
        return 0

    monkeypatch.setattr(_windows, "_kernel32", lambda: kernel)
    monkeypatch.setattr(_windows, "_enlist_early_descendants", slow_sweep)
    started = time.monotonic()
    _windows._enlist_in_background(9, 100)
    assert time.monotonic() - started < 0.5
    assert swept == []
    release.set()
    deadline = time.monotonic() + 5
    while not kernel.closed and time.monotonic() < deadline:
        time.sleep(0.01)
    # The sweep used its own duplicate of the job handle and closed only that:
    # a pane closed meanwhile cannot leave it assigning into a dead handle.
    assert swept == [(7009, 100)]
    assert kernel.closed == [7009]


def test_a_failing_sweep_still_closes_its_handle(monkeypatch: pytest.MonkeyPatch) -> None:
    kernel = _FakeKernel()

    def boom(job: int, pid: int) -> int:
        raise RuntimeError("psutil exploded")

    monkeypatch.setattr(_windows, "_kernel32", lambda: kernel)
    monkeypatch.setattr(_windows, "_enlist_early_descendants", boom)
    _windows._enlist_in_background(9, 100)
    deadline = time.monotonic() + 5
    while not kernel.closed and time.monotonic() < deadline:
        time.sleep(0.01)
    assert kernel.closed == [7009]
