"""The switch_account seam with a scope (plan tg_6e9f17): "pane" and "follow" name the
chat's pane to the window, "follow" says so, and every answer lands on the Guard audit
trail with its scope. The window is faked; no real window, account or chat."""

from __future__ import annotations

from typing import Any

import pytest

from agent_team_backend import channels

from .test_account_switch_seam import window  # noqa: F401 — fixture


@pytest.fixture
def audits(window: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str, str, str]]:
    seen: list[tuple[str, str, str, str]] = []
    monkeypatch.setattr(channels, "_audit_account_switch",
                        lambda pane, who, frm, to, status, scope="all": seen.append((pane.pane_id, to, status, scope)))
    return seen


@pytest.mark.asyncio
async def test_only_this_pane_names_the_pane_and_is_audited_with_its_scope(
        window: dict[str, Any], audits: list[tuple[str, str, str, str]]) -> None:
    window["answers"]["ui.accounts.switch"] = {"ok": True, "result": {"status": "switched-pane", "to": "Work"}}
    answer = await channels.default_seams().switch_account(
        "pane-1", "p-work", "__default__", "telegram:alice", scope="pane")
    assert answer["status"] == "switched-pane"
    [call] = window["calls"]
    assert call["args"]["paneId"] == "pane-1" and "follow" not in call["args"]
    assert audits == [("pane-1", "p-work", "switched-pane", "pane")]


@pytest.mark.asyncio
async def test_follow_again_asks_the_window_to_unfix_the_pane(
        window: dict[str, Any], audits: list[tuple[str, str, str, str]]) -> None:
    window["answers"]["ui.accounts.switch"] = {"ok": True, "result": {"status": "switched-pane"}}
    await channels.default_seams().switch_account(
        "pane-1", "__default__", "__default__", "telegram:alice", scope="follow")
    [call] = window["calls"]
    assert call["args"]["paneId"] == "pane-1" and call["args"]["follow"] is True
    assert audits == [("pane-1", "__default__", "switched-pane", "follow")]


@pytest.mark.asyncio
async def test_every_pane_still_names_no_pane(window: dict[str, Any], audits: list[tuple[str, str, str, str]]) -> None:
    window["answers"]["ui.accounts.switch"] = {"ok": True, "result": {"status": "switched"}}
    await channels.default_seams().switch_account("pane-1", "p-work", "__default__", "telegram:alice")
    [call] = window["calls"]
    assert "paneId" not in call["args"] and "follow" not in call["args"]
    assert audits == [("pane-1", "p-work", "switched", "all")]


def test_the_audit_record_says_the_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from agent_team_backend.guard import runtime as guard_runtime

    rows: list[dict[str, Any]] = []
    monkeypatch.setattr(guard_runtime, "store", lambda: SimpleNamespace(audit_add=rows.append))
    pane = SimpleNamespace(pane_id="pane-1", agent_key="claude")
    channels._audit_account_switch(pane, "telegram:alice", "__default__", "p-work", "switched-pane", scope="pane")
    channels._audit_account_switch(pane, "telegram:alice", "__default__", "p-work", "switched")
    assert [r["excerpt"] for r in rows] == [
        "account switched by telegram:alice via chat (switched-pane): account __default__ -> p-work, scope pane",
        "account switched by telegram:alice via chat (switched): account __default__ -> p-work, scope all",
    ]
    assert all(r["pane_id"] == "pane-1" and r["source"] == "channel" and r["tool"] == "account_switch" for r in rows)


@pytest.mark.asyncio
async def test_only_this_pane_is_refused_for_a_cli_other_than_claude(
        window: dict[str, Any], audits: list[tuple[str, str, str, str]]) -> None:
    from agent_team_backend import agent_messaging

    agent_messaging.register("pane-2", "codex", "/ws/alpha", agent_key="codex")
    window["answers"]["ui.accounts.switch"] = {"ok": True, "result": {"status": "switched-pane"}}
    answer = await channels.default_seams().switch_account(
        "pane-2", "p-work", "__default__", "telegram:alice", scope="pane")
    assert answer["status"] == "unsupported"
    assert window["calls"] == []


@pytest.mark.asyncio
async def test_follow_again_is_refused_for_a_cli_other_than_claude(
        window: dict[str, Any], audits: list[tuple[str, str, str, str]]) -> None:
    from agent_team_backend import agent_messaging

    agent_messaging.register("pane-2", "codex", "/ws/alpha", agent_key="codex")
    window["answers"]["ui.accounts.switch"] = {"ok": True, "result": {"status": "switched-pane"}}
    answer = await channels.default_seams().switch_account(
        "pane-2", "__default__", "__default__", "telegram:alice", scope="follow")
    assert answer["status"] == "unsupported"
    assert window["calls"] == []
