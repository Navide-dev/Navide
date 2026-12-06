"""terminal.kill must not wait on a full process-table read when a Job Object
already reaches the pane's whole tree.

On Windows that read is one psutil call per process: 9-19s for ~300
processes on a loaded host. With ~25 panes open, auto-reclaim's
terminal.kill missed its reply deadline ("request terminal.kill timeout")
because kill() awaited the snapshot before answering, although the job kill
it then issued never needed it.
"""
from __future__ import annotations

import asyncio
import sys
import time
from typing import Any

import pytest

from agent_team_backend import osplat, terminals as terminals_module
from agent_team_backend.terminals import TerminalService

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="spawns a POSIX shell child"
)


async def _noop_emit(event: dict[str, Any]) -> None:
    return None


def _slow_snapshot(calls: list[int]):
    def slow(pid: int) -> dict[int, str]:
        calls.append(pid)
        time.sleep(3.0)  # a psutil table read on a saturated Windows host
        return {}

    return slow


@pytest.mark.asyncio
async def test_kill_of_a_job_contained_child_skips_the_table_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    svc = TerminalService(emit=_noop_emit)
    session = svc.create(
        pane_id="p1", agent_key="codex", command=["sh", "-c", "sleep 30"], cwd="/"
    )
    await asyncio.sleep(0.2)
    session.descendants = {424242: "cached-start"}

    calls: list[int] = []
    monkeypatch.setattr(terminals_module, "_descendant_pids", _slow_snapshot(calls))
    monkeypatch.setattr(osplat.process_tree, "contains_tree", lambda pid: True)
    handed: list[dict[int, str] | None] = []

    async def spy_escalate(*args: Any, descendants: Any = None, **kw: Any) -> None:
        handed.append(descendants)

    monkeypatch.setattr(svc, "_escalate_kill", spy_escalate)
    try:
        started = time.monotonic()
        await svc.kill(session.id, force=True)
        elapsed = time.monotonic() - started
        await asyncio.sleep(0)
        assert calls == [], "kill read the process table although the job covers the tree"
        assert elapsed < 1.0
        # The cached set still reaches anything that escaped the job.
        assert handed == [{424242: "cached-start"}]
    finally:
        if session.proc.poll() is None:
            session.proc.kill()


@pytest.mark.asyncio
async def test_kill_without_a_job_still_takes_a_fresh_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    svc = TerminalService(emit=_noop_emit)
    session = svc.create(
        pane_id="p1", agent_key="codex", command=["sh", "-c", "sleep 30"], cwd="/"
    )
    await asyncio.sleep(0.2)
    calls: list[int] = []
    monkeypatch.setattr(
        terminals_module, "_descendant_pids", lambda pid: calls.append(pid) or {}
    )
    monkeypatch.setattr(osplat.process_tree, "contains_tree", lambda pid: False)
    try:
        await svc.kill(session.id, force=True)
        assert calls == [session.proc.pid]
    finally:
        if session.proc.poll() is None:
            session.proc.kill()


def test_posix_tree_never_claims_containment() -> None:
    from agent_team_backend.osplat import _posix

    assert _posix.PosixProcessTree().contains_tree(1) is False


def test_windows_tree_reports_a_registered_job(monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_team_backend.osplat import _windows

    monkeypatch.setattr(_windows, "_jobs", {4321: (7, "start")})
    tree = _windows.WindowsProcessTree()
    assert tree.contains_tree(4321) is True
    assert tree.contains_tree(1234) is False
