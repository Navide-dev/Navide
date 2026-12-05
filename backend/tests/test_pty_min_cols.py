"""No PTY is ever sized below MIN_PTY_COLS.

The row floor's threshold moves with width: in a narrow pane Claude Code's
prompt and status lines wrap and eat rows, so 10 rows is only known to be
enough from 23 columns up. The renderer keeps xterm at the same column floor;
these pin the backend backstop for resize, force_redraw and the spawn size.
"""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from agent_team_backend import app
from agent_team_backend.terminals import MIN_PTY_COLS, MIN_PTY_ROWS, TerminalSession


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
    # 23 x 9 is measured fine; 24 is one column of margin on top.
    assert MIN_PTY_COLS == 24


@pytest.mark.asyncio
@pytest.mark.parametrize("cols", [1, 10, 23])
async def test_resize_below_floor_is_clamped(cols: int) -> None:
    handle = _RecordingHandle()
    session = _session_with(handle)
    session.terminals.resize("t1", cols, 30)
    assert handle.sizes == [(30, MIN_PTY_COLS)]


@pytest.mark.asyncio
async def test_resize_at_normal_width_is_untouched() -> None:
    handle = _RecordingHandle()
    session = _session_with(handle)
    session.terminals.resize("t1", 80, 30)
    session.terminals.resize("t1", MIN_PTY_COLS, 30)
    assert handle.sizes == [(30, 80), (30, MIN_PTY_COLS)]


@pytest.mark.asyncio
async def test_resize_below_both_floors() -> None:
    handle = _RecordingHandle()
    session = _session_with(handle)
    session.terminals.resize("t1", 5, 3)
    assert handle.sizes == [(MIN_PTY_ROWS, MIN_PTY_COLS)]


@pytest.mark.asyncio
@pytest.mark.parametrize("cols", [1, 10, 23])
async def test_force_redraw_never_drops_below_floor(cols: int) -> None:
    handle = _RecordingHandle()
    session = _session_with(handle)
    session.terminals.force_redraw("t1", cols, 30)
    assert handle.sizes == [(29, MIN_PTY_COLS), (30, MIN_PTY_COLS)]


@pytest.mark.asyncio
async def test_force_redraw_at_normal_width_is_untouched() -> None:
    handle = _RecordingHandle()
    session = _session_with(handle)
    session.terminals.force_redraw("t1", 80, 30)
    assert handle.sizes == [(29, 80), (30, 80)]


@pytest.mark.asyncio
@pytest.mark.parametrize("cols,expected", [(1, 24), (10, 24), (23, 24), (80, 80)])
async def test_spawn_plan_applies_floor(tmp_path, cols: int, expected: int) -> None:
    session = app.Session(SimpleNamespace())  # type: ignore[arg-type]
    plan = session.terminals._plan_spawn(
        pane_id="p1", agent_key=None, command=[sys.executable], cwd=str(tmp_path),
        cols=cols, rows=30, env=None, env_remove=None, metadata=None,
        output_log_file="", spawn_command=None,
    )
    assert plan.cols == expected
    assert plan.env["COLUMNS"] == str(expected)
