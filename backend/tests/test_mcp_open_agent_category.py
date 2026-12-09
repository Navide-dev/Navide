"""cli_open_agent's `category`: the pane opens on the task routing table's pick."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import cli_routing
from agent_team_backend.mcp_server import auth as plan_mcp_auth
from agent_team_backend.mcp_server import server as plan_mcp


def _host_ctx() -> Any:
    params = {"client": "host", "t": plan_mcp_auth.internal_token()}
    return SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(query_params=params)))


@pytest.fixture
def opened(monkeypatch: pytest.MonkeyPatch) -> Any:
    """The real cli_open_agent, with the inner open (after routing) recorded."""
    original = plan_mcp.cli_open_agent
    calls: list[dict[str, Any]] = []

    async def inner(**kw: Any) -> dict[str, Any]:
        calls.append(kw)
        return {"ok": True, "name": kw["name"], "pane_id": "p9"}

    monkeypatch.setattr(plan_mcp, "cli_open_agent", inner)
    return SimpleNamespace(open=original, calls=calls)


def _resolution(monkeypatch: pytest.MonkeyPatch, answer: dict[str, Any]) -> list[Any]:
    seen: list[Any] = []

    async def fake(category: str, workspace: str, command: Any, *, inherited: Any) -> dict[str, Any]:
        seen.append((category, workspace, command))
        return answer

    monkeypatch.setattr(cli_routing, "resolve_for_workspace", fake)
    return seen


def _call(opened: Any, **kw: Any) -> dict[str, Any]:
    args = {"agent": "", "name": "viewer", "task": "look", "workspace_path": "/ws", **kw}
    return asyncio.run(opened.open(ctx=_host_ctx(), **args))


def test_opens_on_the_chosen_pick_and_reports_why(opened: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    skipped = [{"rank": 1, "agent": "mcode", "model": "", "effort": "", "account": "", "reason": "signed-out"}]
    seen = _resolution(monkeypatch, {
        "ok": True, "matched": True, "category": "Images", "layer": "global", "rank": 2,
        "pick": {"agent": "antigravity", "model": "gem", "effort": "", "account": ""},
        "skipped": skipped, "overridden": [],
    })
    answer = _call(opened, category="Images", effort="high")
    assert seen == [("Images", "/ws", {"agent": "", "model": "", "effort": "high", "account": ""})]
    sent = opened.calls[0]
    assert (sent["agent"], sent["model"], sent["category"]) == ("antigravity", "gem", "")
    assert sent["name"] == "viewer" and sent["task"] == "look" and sent["workspace_path"] == "/ws"
    assert answer["routing"] == {"category": "Images", "layer": "global", "rank": 2, "skipped": skipped,
                                 "overridden": []}


def test_every_pick_unusable_opens_nothing(opened: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    refusal = {"ok": False, "error_code": "no-usable-pick", "error": "none", "category": "Images",
               "layer": "global", "skipped": []}
    _resolution(monkeypatch, refusal)
    assert _call(opened, category="Images") == refusal
    assert opened.calls == []


def test_unknown_category_without_an_agent_is_refused_with_the_categories(
    opened: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _resolution(monkeypatch, {"ok": True, "matched": False, "category": "Nope", "layer": None, "rank": None,
                              "pick": {"agent": "", "model": "", "effort": "", "account": ""},
                              "skipped": [], "overridden": []})
    monkeypatch.setattr(cli_routing, "read_global", lambda: {"categories": [{"name": "Images", "hint": "",
                                                                              "picks": [{"cli": "mcode"}]}]})
    monkeypatch.setattr(cli_routing, "read_project", lambda _ws: {"categories": []})
    answer = _call(opened, category="Nope")
    assert answer["error_code"] == "unknown-category" and answer["categories"] == ["Images"]
    assert opened.calls == []


def test_unknown_category_with_an_agent_opens_as_before(opened: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _resolution(monkeypatch, {"ok": True, "matched": False, "category": "Nope", "layer": "command", "rank": None,
                              "pick": {"agent": "codex", "model": "", "effort": "", "account": ""},
                              "skipped": [], "overridden": ["agent"]})
    answer = _call(opened, agent="codex", category="Nope")
    assert opened.calls[0]["agent"] == "codex"
    assert "routing" not in answer


def test_no_category_leaves_the_call_unchanged(opened: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _resolution(monkeypatch, {"ok": False})
    answer = _call(opened, agent="", category="")
    assert seen == [] and opened.calls == []
    assert answer["ok"] is False and "agent is required" in answer["error"]


def test_a_pick_without_an_account_is_checked_on_the_account_it_inherits(
    opened: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_team_backend.mcp_server import open_agent_account

    asked: list[Any] = []

    def fake_resolve(agent: str, account: str, caller_pane: str, caller_agent: str) -> Any:
        asked.append((agent, account))
        return open_agent_account.Resolved(open_agent_account.INHERIT, pin="acc-parent")

    monkeypatch.setattr(open_agent_account, "resolve", fake_resolve)
    checked: list[str] = []

    async def fake(category: str, workspace: str, command: Any, *, inherited: Any) -> dict[str, Any]:
        checked.append(await inherited("claude"))
        return {"ok": False, "error_code": "no-usable-pick", "error": "x", "skipped": []}

    monkeypatch.setattr(cli_routing, "resolve_for_workspace", fake)
    _call(opened, category="Code")
    assert asked == [("claude", "")] and checked == ["acc-parent"]


def test_the_spawn_carries_the_routing_and_a_backup_pick_tells_the_chats(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agent_team_backend import channels

    original = plan_mcp.cli_open_agent
    during: list[Any] = []

    async def inner(**kw: Any) -> dict[str, Any]:
        during.append(plan_mcp._spawn_routing.get())
        return {"ok": True, "name": "viewer-2", "pane_id": "p9"}

    monkeypatch.setattr(plan_mcp, "cli_open_agent", inner)
    notices: list[Any] = []

    class Manager:
        async def notify_routing_fallback(self, *a: Any, **kw: Any) -> None:
            notices.append((a, kw))

    monkeypatch.setattr(channels, "get_manager", lambda: Manager())
    skipped = [{"rank": 1, "agent": "mcode", "model": "", "effort": "", "account": "", "reason": "signed-out"}]
    _resolution(monkeypatch, {
        "ok": True, "matched": True, "category": "Images", "layer": "project", "rank": 2,
        "pick": {"agent": "antigravity", "model": "", "effort": "", "account": ""},
        "skipped": skipped, "overridden": [],
    })
    asyncio.run(original(ctx=_host_ctx(), agent="", name="viewer", task="look", workspace_path="/ws",
                         category="Images"))
    assert during == [{"category": "Images", "layer": "project", "rank": 2, "skipped": skipped,
                       "overridden": [], "agent": "antigravity"}]
    assert plan_mcp._spawn_routing.get() is None
    assert notices == [(("viewer-2", "p9", "/ws", ""),
                        {"category": "Images", "used": "antigravity", "skipped": skipped})]


def test_the_first_pick_sends_no_chat_notice(opened: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_team_backend import channels

    monkeypatch.setattr(channels, "get_manager", lambda: pytest.fail("no notice for a first pick"))
    _resolution(monkeypatch, {
        "ok": True, "matched": True, "category": "Images", "layer": "global", "rank": 1,
        "pick": {"agent": "mcode", "model": "", "effort": "", "account": ""}, "skipped": [], "overridden": [],
    })
    assert _call(opened, category="Images")["routing"]["rank"] == 1
