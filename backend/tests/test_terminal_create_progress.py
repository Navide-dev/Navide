"""terminal.create reports its slow steps so the window's deadline can count
from the last one (12-04 Windows report: creates failed at a fixed 30s while
a pinned CPU made every step slow but the create was still moving)."""
from __future__ import annotations

from typing import Any

import pytest

from agent_team_backend import ws_handlers


class _Session:
    def __init__(self, fail: bool = False) -> None:
        self.sent: list[dict[str, Any]] = []
        self.fail = fail

    async def send_json(self, frame: dict[str, Any]) -> None:
        if self.fail:
            raise RuntimeError("socket gone")
        self.sent.append(frame)


@pytest.mark.asyncio
async def test_progress_is_an_event_naming_the_pane_and_generation() -> None:
    session = _Session()
    await ws_handlers._create_progress(session, "pane-1", "gen-7", "probe")  # type: ignore[arg-type]
    [frame] = session.sent
    assert frame["type"] == "terminal.create.progress"
    assert frame["payload"] == {"pane_id": "pane-1", "create_generation": "gen-7", "step": "probe"}


@pytest.mark.asyncio
async def test_a_lost_progress_note_never_fails_the_create() -> None:
    await ws_handlers._create_progress(_Session(fail=True), "p", "g", "path")  # type: ignore[arg-type]


def test_every_slow_step_reports() -> None:
    import inspect

    src = inspect.getsource(ws_handlers._terminal_create_impl)
    for step in ('"started"', '"path"', '"probe"', '"reaped"', '"spawn"'):
        assert step in src, step
