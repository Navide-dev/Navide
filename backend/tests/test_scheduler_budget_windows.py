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


def reading(agent_key: str, used: int, resets_at: str = "2099-01-01T00:00:00Z") -> dict:
    return usage_service._snapshot(
        agent_key, "ok", windows=[usage_service._window("weekly", "W", used, resets_at)])


def bridge_reading(monkeypatch, service: usage_service.UsageService, agent_key: str) -> scheduler.LiveBridge:
    monkeypatch.setattr(scheduler, "commander_target", lambda action: action)
    monkeypatch.setattr(agent_messaging, "current", lambda pane_id: SimpleNamespace(agent_key=agent_key))
    monkeypatch.setattr(usage_service, "service", service)
    return object.__new__(scheduler.LiveBridge)


# What a schedule due right after an account switch is judged by, before the new
# account has been read.
@pytest.mark.parametrize(("own", "limited"), [
    (None, False),  # never read
    (reading("claude", 12), False),
    # Its own old figure, though that window has reset since: held until the read.
    (reading("claude", 100, "2020-01-01T00:00:00Z"), True),
])
async def test_after_a_claude_switch_the_old_accounts_spent_quota_is_not_used(monkeypatch, own, limited):
    service = usage_service.UsageService()
    service._record_claude_snapshot("__default__", reading("claude", 100))
    if own is not None:
        service._record_claude_snapshot("b", own)
        service._record_parked_claude_slot("b")
    bridge = bridge_reading(monkeypatch, service, "claude")
    assert await bridge.budget_limited({"pane_id": "p"}) is True
    service.begin_switch_epoch("claude", "b")
    assert await bridge.budget_limited({"pane_id": "p"}) is limited


async def test_after_another_vendors_switch_the_old_reading_counts_until_the_next_one(monkeypatch):
    service = usage_service.UsageService()
    service.snapshots["codex"] = reading("codex", 100)
    bridge = bridge_reading(monkeypatch, service, "codex")
    service.begin_switch_epoch("codex", "b")
    assert await bridge.budget_limited({"pane_id": "p"}) is True
    service.snapshots["codex"] = reading("codex", 12)  # what the read asked for by the switch files
    assert await bridge.budget_limited({"pane_id": "p"}) is False
