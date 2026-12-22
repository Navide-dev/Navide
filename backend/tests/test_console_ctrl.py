"""The Windows exit request: the helper process and the seam that runs it.

kernel32 and subprocess are stubbed, so this proves the order of the calls and
the bounds, not that Windows delivers the event; test_windows_conpty_real does
that on a Windows host.
"""
from __future__ import annotations

import subprocess
import sys
from types import SimpleNamespace

import pytest

from agent_team_backend import console_ctrl, osplat
from agent_team_backend.osplat import _windows


class _Kernel32:
    def __init__(self, unreachable: tuple[int, ...] = ()) -> None:
        self.calls: list[tuple] = []
        self.unreachable = unreachable

    def FreeConsole(self):
        self.calls.append(("free",))
        return 1

    def AttachConsole(self, pid):
        self.calls.append(("attach", pid))
        return 0 if pid in self.unreachable else 1

    def SetConsoleCtrlHandler(self, handler, add):
        self.calls.append(("ignore", handler, add))
        return 1

    def GenerateConsoleCtrlEvent(self, event, group):
        self.calls.append(("event", event, group))
        return 1


def test_each_console_gets_ctrl_c_while_the_helper_ignores_its_own() -> None:
    k = _Kernel32()
    assert console_ctrl.send_ctrl_c([11, 22], k) == [11, 22]
    per_pane = [("ignore", None, True), ("event", 0, 0), ("free",)]
    assert k.calls == [
        ("free",), ("attach", 11), *per_pane, ("attach", 22), *per_pane,
    ]


def test_a_console_that_cannot_be_reached_does_not_stop_the_rest() -> None:
    k = _Kernel32(unreachable=(11,))
    assert console_ctrl.send_ctrl_c([11, 22], k) == [22]
    assert [c for c in k.calls if c[0] == "event"] == [("event", 0, 0)]


@pytest.fixture
def ran(monkeypatch):
    seen = SimpleNamespace(argv=None, kwargs=None, result=b"")

    def run(argv, **kwargs):
        seen.argv, seen.kwargs = argv, kwargs
        if isinstance(seen.result, Exception):
            raise seen.result
        return SimpleNamespace(stdout=seen.result)

    monkeypatch.setattr(_windows.subprocess, "run", run)
    return seen


def test_request_exit_runs_the_helper_bounded_and_reads_who_was_asked(ran) -> None:
    ran.result = b"22\r\n999\r\n"
    assert _windows.WindowsProcessTree().request_exit([11, 22], 2.5) == {22}
    assert ran.argv == [
        sys.executable, "-m", "agent_team_backend", "--console-ctrl-c", "11", "22",
    ]
    assert ran.kwargs["timeout"] == 2.5


def test_the_packaged_backend_is_its_own_helper(ran, monkeypatch) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    _windows.WindowsProcessTree().request_exit([11], 1.0)
    assert ran.argv == [sys.executable, "--console-ctrl-c", "11"]


@pytest.mark.parametrize(
    "failure", [subprocess.TimeoutExpired("x", 1), OSError("no such file")]
)
def test_a_helper_that_fails_or_hangs_means_nobody_was_asked(ran, failure) -> None:
    ran.result = failure
    assert _windows.WindowsProcessTree().request_exit([11], 1.0) == set()


@pytest.mark.parametrize("pids, timeout", [([], 1.0), ([11], 0.0), ([11], -1.0)])
def test_nothing_runs_without_a_target_or_time(ran, pids, timeout) -> None:
    assert _windows.WindowsProcessTree().request_exit(pids, timeout) == set()
    assert ran.argv is None


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX half of the seam")
def test_posix_asks_with_sigterm_not_here() -> None:
    assert osplat.process_tree.soft_kill_is_final is False
    assert osplat.process_tree.request_exit([1], 1.0) == set()
