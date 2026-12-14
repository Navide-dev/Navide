"""Which spent quota window skips a scheduled job."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from agent_team_backend import agent_messaging, scheduler, usage_service


@pytest.mark.parametrize(("kind", "limited"), [
    ("weekly", True),
    ("session", True),
    # One model group's quota: the pane may well run on another.
    ("weekly-model", False),
    ("session-model", False),
])
async def test_only_an_account_window_marks_the_pane_limited(monkeypatch, kind, limited):
    snap = usage_service._snapshot(
        "antigravity", "ok", windows=[usage_service._window(kind, "W", 100, None)])
    monkeypatch.setattr(scheduler, "commander_target", lambda action: action)
    monkeypatch.setattr(
        agent_messaging, "current", lambda pane_id: SimpleNamespace(agent_key="antigravity"))
    monkeypatch.setattr(
        usage_service.service, "payload", lambda: {"providers": {"antigravity": snap}})
    bridge = object.__new__(scheduler.LiveBridge)
    assert await bridge.budget_limited({"pane_id": "p"}) is limited
