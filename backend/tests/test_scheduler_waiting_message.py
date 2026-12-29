"""A job whose last message still waits in the target's queue is not sent again,
however long that takes; one nothing holds any more stops blocking it."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import app as app_module
from agent_team_backend.db import Database
from agent_team_backend.mcp_server import server as plan_mcp
from agent_team_backend.scheduler import LiveBridge, SchedulerService
from agent_team_backend.scheduler_store import SchedulerStore

HOUR_S = 3600


class Bridge(LiveBridge):
    """The real lookups; only the send itself is recorded instead of made."""

    def __init__(self) -> None:
        self.sent: list[str] = []

    def has_window(self) -> bool:
        return True

    async def budget_limited(self, action: dict[str, Any]) -> bool:
        return False

    async def deliver(self, action: dict[str, Any]) -> dict[str, Any]:
        key = f"job:{len(self.sent)}"
        plan_mcp._record_message_sent(key, "proj/p", "host", action["text"])
        self.sent.append(key)
        return {"status": "ok", "msg_key": key, "detail": "queued"}


@pytest.fixture
async def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    async def fake_broadcast(event: dict, *, exclude: Any = None) -> None:
        pass

    monkeypatch.setattr(app_module, "broadcast", fake_broadcast)
    clock = SimpleNamespace(t=1_800_000_000.0)
    monkeypatch.setattr(plan_mcp, "time", SimpleNamespace(monotonic=lambda: clock.t, time=lambda: clock.t))
    plan_mcp._mcp_message_status.clear()
    db = Database(tmp_path / "navide.db")
    bridge = Bridge()
    service = SchedulerService(SchedulerStore(db), clock=lambda: clock.t, bridge=bridge)
    saved = await service.upsert({
        "name": "hourly",
        "schedule": {"kind": "every", "every_ms": HOUR_S * 1000},
        "action": {"kind": "message", "workspace": str(tmp_path), "pane_name": "p", "text": "go"},
    }, {"kind": "user"})
    assert saved["ok"] is True

    async def run(hours: int, *, held: bool) -> None:
        for step in range(hours * 6):
            clock.t += 600
            if held and bridge.sent:  # what the window holding it says every ten minutes
                plan_mcp.record_message_hold(bridge.sent[0], {"key": "session-choice"})
            if step % 3 == 0:  # other panes keep sending, which is what drops old records
                plan_mcp._record_message_sent(f"other:{clock.t}", "proj/q", "px", "hi")
            await service.tick()
            for task, _manual in list(service._runs.values()):
                await task

    yield SimpleNamespace(run=run, bridge=bridge)
    plan_mcp._mcp_message_status.clear()
    db.close()


async def test_two_days_of_waiting_for_the_users_pick_is_one_message(env) -> None:
    await env.run(49, held=True)
    assert env.bridge.sent == ["job:0"]


async def test_a_window_that_never_comes_back_stops_blocking_the_job(env) -> None:
    await env.run(4, held=True)
    assert env.bridge.sent == ["job:0"]
    await env.run(2, held=False)
    assert env.bridge.sent[:2] == ["job:0", "job:1"]
