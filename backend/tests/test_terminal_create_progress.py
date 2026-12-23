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
    for step in ('"started"', '"path"', '"probe"', '"reaped"', '"lock"', '"spawn"', '"spawned"'):
        assert step in src, step


@pytest.mark.asyncio
async def test_a_running_create_beats_until_it_ends(monkeypatch: pytest.MonkeyPatch) -> None:
    """The named steps leave gaps longer than the window's 30s stall deadline
    on a loaded host; the beat keeps a create that is still running alive."""
    import asyncio

    monkeypatch.setattr(ws_handlers, "_CREATE_HEARTBEAT_S", 0.01)
    session = _Session()
    task = asyncio.create_task(ws_handlers._create_heartbeat(session, "p", "g"))  # type: ignore[arg-type]
    await asyncio.sleep(0.05)
    task.cancel()
    steps = [f["payload"]["step"] for f in session.sent]
    assert steps and set(steps) == {"working"}
    count = len(session.sent)
    await asyncio.sleep(0.03)
    assert len(session.sent) == count


def test_a_failed_create_logs_why(caplog: pytest.LogCaptureFixture) -> None:
    import logging
    import time

    transaction = {"pane_id": "pane-123456789", "generation": "gen-abcdefgh",
                   "started_at": time.monotonic() - 31, "steps": [("started", 0.0), ("probe", 0.2)],
                   "committed": False, "cancelled": False}
    with caplog.at_level(logging.INFO, logger="agent_team_backend.ws_handlers"):
        ws_handlers._log_terminal_create(transaction, "RuntimeError: lock timed out")
    [record] = caplog.records
    assert record.levelno == logging.WARNING
    message = record.getMessage()
    assert "outcome=failed" in message and "reason=RuntimeError: lock timed out" in message
    assert "steps=[started+0.0s probe+0.2s]" in message
