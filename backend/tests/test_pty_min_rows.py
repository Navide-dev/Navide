"""No PTY is ever sized below MIN_PTY_ROWS.

At 4 rows Claude Code cannot draw its input box (kickoffs fail, sends never
see their echo); at 1 row (macOS) it prints nothing. The renderer keeps xterm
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
    # 4 rows cannot hold Claude Code's input box; 8 keeps a margin.
    assert MIN_PTY_ROWS == 8


@pytest.mark.asyncio
@pytest.mark.parametrize("rows", [1, 4, MIN_PTY_ROWS - 1])
async def test_resize_below_floor_is_clamped(rows: int) -> None:
    handle = _RecordingHandle()
    session = _session_with(handle)
    session.terminals.resize("t1", 23, rows)
    assert handle.sizes == [(MIN_PTY_ROWS, 23)]


@pytest.mark.asyncio
async def test_resize_at_normal_height_is_untouched() -> None:
    handle = _RecordingHandle()
    session = _session_with(handle)
    session.terminals.resize("t1", 80, 24)
    session.terminals.resize("t1", 80, MIN_PTY_ROWS)
    assert handle.sizes == [(24, 80), (MIN_PTY_ROWS, 80)]


@pytest.mark.asyncio
@pytest.mark.parametrize("rows", [1, 4, MIN_PTY_ROWS])
async def test_force_redraw_jitter_never_drops_below_floor(rows: int) -> None:
    handle = _RecordingHandle()
    session = _session_with(handle)
    session.terminals.force_redraw("t1", 23, rows)
    # Still two different sizes (that is what raises SIGWINCH), both >= floor,
    # and the PTY is left at the floor.
    assert handle.sizes == [(MIN_PTY_ROWS + 1, 23), (MIN_PTY_ROWS, 23)]


@pytest.mark.asyncio
async def test_force_redraw_at_normal_height_still_jitters_down() -> None:
    handle = _RecordingHandle()
    session = _session_with(handle)
    session.terminals.force_redraw("t1", 80, 24)
    assert handle.sizes == [(23, 80), (24, 80)]


@pytest.mark.asyncio
@pytest.mark.parametrize("rows,expected", [(2, MIN_PTY_ROWS), (30, 30)])
async def test_spawn_plan_applies_floor(tmp_path, rows: int, expected: int) -> None:
    session = app.Session(SimpleNamespace())  # type: ignore[arg-type]
    plan = session.terminals._plan_spawn(
        pane_id="p1", agent_key=None, command=[sys.executable], cwd=str(tmp_path),
        cols=23, rows=rows, env=None, env_remove=None, metadata=None,
        output_log_file="", spawn_command=None,
    )
    assert plan.rows == expected
    assert plan.env["LINES"] == str(expected)
