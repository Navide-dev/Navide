"""No PTY is ever sized below MIN_PTY_ROWS.

Measured at 23 columns, Claude Code always stops repainting mid-turn at 7 and
8 rows (kickoffs fail, sends never see their echo) and 9 is unreliable; at 1 row
(macOS) it prints nothing. The renderer keeps xterm
at the same floor; these pin the backend backstop for resize, force_redraw's
jitter, and the spawn size.
"""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from agent_team_backend import app
from agent_team_backend.terminals import MIN_PTY_ROWS, TerminalSession


class _RecordingHandle:
    def __init__(self) -> None:
        self.sizes: list[tuple[int, int]] = []

    def resize(self, rows: int, cols: int) -> None:
        self.sizes.append((rows, cols))


def _session_with(handle: _RecordingHandle) -> app.Session:
    session = app.Session(SimpleNamespace())  # type: ignore[arg-type]
    session.terminals._sessions["t1"] = TerminalSession(
        id="t1",
        pane_id="p1",
        agent_key=None,
        command=["x"],
        cwd="/",
        handle=handle,  # type: ignore[arg-type]
        proc=SimpleNamespace(pid=1, returncode=None),  # type: ignore[arg-type]
    )
    return session


def test_floor_value() -> None:
    # 9 rows is unreliable (a Tip line moves the threshold); 12 keeps margin.
    assert MIN_PTY_ROWS == 12


@pytest.mark.asyncio
@pytest.mark.parametrize("rows", [1, 4, 9, 11])
async def test_resize_below_floor_is_clamped(rows: int) -> None:
    handle = _RecordingHandle()
    session = _session_with(handle)
    session.terminals.resize("t1", 40, rows)
    assert handle.sizes == [(MIN_PTY_ROWS, 40)]


@pytest.mark.asyncio
async def test_resize_at_normal_height_is_untouched() -> None:
    handle = _RecordingHandle()
    session = _session_with(handle)
    session.terminals.resize("t1", 80, 24)
    session.terminals.resize("t1", 80, MIN_PTY_ROWS)
    assert handle.sizes == [(24, 80), (MIN_PTY_ROWS, 80)]


@pytest.mark.asyncio
@pytest.mark.parametrize("rows", [1, 4, 9, 11, 12])
async def test_force_redraw_jitter_never_drops_below_floor(rows: int) -> None:
    handle = _RecordingHandle()
    session = _session_with(handle)
    session.terminals.force_redraw("t1", 40, rows)
    # Still two different sizes (that is what raises SIGWINCH), both >= floor,
    # and the PTY is left at the floor.
    assert handle.sizes == [(13, 40), (12, 40)]


@pytest.mark.asyncio
async def test_force_redraw_at_normal_height_still_jitters_down() -> None:
    handle = _RecordingHandle()
    session = _session_with(handle)
    session.terminals.force_redraw("t1", 80, 24)
    assert handle.sizes == [(23, 80), (24, 80)]


@pytest.mark.asyncio
@pytest.mark.parametrize("rows,expected", [(2, 12), (11, 12), (30, 30)])
async def test_spawn_plan_applies_floor(tmp_path, rows: int, expected: int) -> None:
    session = app.Session(SimpleNamespace())  # type: ignore[arg-type]
    plan = session.terminals._plan_spawn(
        pane_id="p1", agent_key=None, command=[sys.executable], cwd=str(tmp_path),
        cols=40, rows=rows, env=None, env_remove=None, metadata=None,
        output_log_file="", spawn_command=None,
    )
    assert plan.rows == expected
    assert plan.env["LINES"] == str(expected)
