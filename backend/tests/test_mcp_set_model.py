"""cli_set_model: switch a running pane's model through its window.

What these pin: the window is asked with the trimmed model and effort, a
switch it reports is persisted onto the pane id it answers with (the new id
after a restart) and audited, the window's refusal (a busy pane) comes back
with its code and hold, and the cases refused before the window is asked —
no model, the caller's own pane, a terminal, a CLI that takes no model.
"""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging, app
from agent_team_backend.mcp_server import pane_model_tool, server as core, wiring


@pytest.fixture(autouse=True)
def _clean_registry() -> Any:
    agent_messaging._reset_for_test()
    agent_messaging.register("pa", "commander", "/ws/alpha", agent_key="claude")
    agent_messaging.register("pc", "child", "/ws/alpha", agent_key="claude")
    agent_messaging.register("px", "codex-child", "/ws/alpha", agent_key="codex")
    agent_messaging.register("pt", "shell", "/ws/alpha", agent_key="terminal")
    agent_messaging.register("pd", "devin-child", "/ws/alpha", agent_key="devin")
    yield
    agent_messaging._reset_for_test()


@pytest.fixture(autouse=True)
def recorded(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[Any]]:
    """What the tool persisted and audited."""
    out: dict[str, list[Any]] = {"saved": [], "audited": []}

    def set_pane_model(workspace_path: str, **kwargs: Any) -> None:
        out["saved"].append({"workspace_path": workspace_path, **kwargs})

    monkeypatch.setattr(app, "project_store", SimpleNamespace(set_pane_model=set_pane_model), raising=False)
    monkeypatch.setattr(pane_model_tool, "_audit", lambda *a, **k: out["audited"].append(a))
    return out


def _ctx(pane_id: str = "pa") -> Any:
    params = {"pane": pane_id, "t": wiring.caller_token(pane_id)}
    return SimpleNamespace(
        request_context=SimpleNamespace(request=SimpleNamespace(query_params=params))
    )


def _window(monkeypatch: pytest.MonkeyPatch, result: dict[str, Any]) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    async def fake(workspace_path: str, op: str, **kwargs: Any) -> dict[str, Any]:
        calls.append({"workspace_path": workspace_path, "op": op, **kwargs})
        return {"ok": True, "result": result}

    monkeypatch.setattr(core, "_ui_request", fake)
    return calls


@pytest.mark.asyncio
async def test_slash_switch_asks_the_window_then_persists_and_audits(
    monkeypatch: pytest.MonkeyPatch, recorded: dict[str, list[Any]],
) -> None:
    calls = _window(monkeypatch, {"ok": True, "method": "slash", "paneId": "pc"})

    result = await pane_model_tool.cli_set_model("child", "  opus ", _ctx())

    assert result == {"ok": True, "target": "alpha/child", "pane_id": "pc", "model": "opus", "method": "slash"}
    assert calls[0]["action"] == "ui.pane.setModel"
    assert calls[0]["route_pane_id"] == "pc"
    assert calls[0]["args"] == {"paneId": "pc", "model": "opus", "effort": ""}
    assert recorded["saved"] == [{"workspace_path": "/ws/alpha", "pane_id": "pc", "model": "opus", "effort": ""}]
    assert recorded["audited"][0][2:] == ("opus", "", "slash")


@pytest.mark.asyncio
async def test_restart_persists_onto_the_replacement_pane_id(
    monkeypatch: pytest.MonkeyPatch, recorded: dict[str, list[Any]],
) -> None:
    _window(monkeypatch, {"ok": True, "method": "restart", "paneId": "pc-new"})

    result = await pane_model_tool.cli_set_model("child", "opus", _ctx(), effort="high")

    assert result["pane_id"] == "pc-new"
    assert result["method"] == "restart"
    assert result["effort"] == "high"
    assert recorded["saved"][0]["pane_id"] == "pc-new"
    assert recorded["saved"][0]["effort"] == "high"


@pytest.mark.asyncio
async def test_a_claude_picker_fallback_carries_its_reason(
    monkeypatch: pytest.MonkeyPatch, recorded: dict[str, list[Any]],
) -> None:
    _window(monkeypatch, {"ok": True, "method": "restart", "paneId": "pc-new", "fallback": "model-not-in-picker"})

    result = await pane_model_tool.cli_set_model("child", "claude-opus-4-1", _ctx())

    assert result["method"] == "restart"
    assert result["fallback"] == "model-not-in-picker"
    assert recorded["audited"][0][2:] == ("claude-opus-4-1", "", "restart")


@pytest.mark.asyncio
async def test_a_picker_switch_reports_its_method(
    monkeypatch: pytest.MonkeyPatch, recorded: dict[str, list[Any]],
) -> None:
    _window(monkeypatch, {"ok": True, "method": "picker", "paneId": "pc"})

    result = await pane_model_tool.cli_set_model("child", "sonnet", _ctx())

    assert result == {"ok": True, "target": "alpha/child", "pane_id": "pc", "model": "sonnet", "method": "picker"}


@pytest.mark.asyncio
async def test_a_busy_pane_is_refused_with_the_windows_code_and_hold(
    monkeypatch: pytest.MonkeyPatch, recorded: dict[str, list[Any]],
) -> None:
    _window(monkeypatch, {"ok": False, "error_code": "pane-busy", "error": "not idle", "hold": "mid-turn"})

    result = await pane_model_tool.cli_set_model("codex-child", "gpt-6", _ctx())

    assert result["ok"] is False
    assert result["error_code"] == "pane-busy"
    assert result["hold"] == "mid-turn"
    assert recorded["saved"] == [] and recorded["audited"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("target", "model", "caller", "code"),
    [
        ("child", "  ", "pa", "model-required"),
        ("commander", "opus", "pa", "self-set-model"),
        ("shell", "opus", "pa", "not-agent-pane"),
        ("devin-child", "opus", "pa", "model-unsupported"),
        ("child", "opus --dangerous", "pa", "model-unsupported"),
    ],
)
async def test_refused_before_the_window_is_asked(
    monkeypatch: pytest.MonkeyPatch, target: str, model: str, caller: str, code: str,
) -> None:
    calls = _window(monkeypatch, {"ok": True, "method": "slash", "paneId": "x"})

    result = await pane_model_tool.cli_set_model(target, model, _ctx(caller))

    assert result["ok"] is False
    assert result["error_code"] == code
    assert calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["agent", "channel", "user"])
async def test_only_the_users_own_pick_says_it_was_made_at_the_computer(
    monkeypatch: pytest.MonkeyPatch, source: str,
) -> None:
    calls = _window(monkeypatch, {"ok": False, "error_code": "model-extra-usage", "error": "x"})
    result = await pane_model_tool.switch_pane_model(
        agent_messaging.current("pc"), "fable", "", caller=None, who="x", source=source,
    )
    assert calls[0]["args"].get("atComputer", False) is (source == "user")
    assert result["error_code"] == "model-extra-usage"


def test_no_other_path_can_say_so() -> None:
    package = Path(pane_model_tool.__file__).parents[1]
    marks = {str(p.relative_to(package)) for p in package.rglob("*.py") if "atComputer" in p.read_text(encoding="utf-8")}
    assert {m.replace("\\", "/") for m in marks} == {"mcp_server/pane_model_tool.py"}
    users = {p.name for p in package.rglob("*.py")
             if re.search(r"(?:(?:switch|queue)_pane|_apply)_model\((?:[^()]|\([^()]*(?:\([^()]*\)[^()]*)*\))*source=\"user\"",
                          p.read_text(encoding="utf-8"))}
    # Both answer a Navide main window only (_refuse_unless_main).
    assert users == {"pane_model_ws.py", "commander_ws.py"}
    # An agent cannot invoke the window's action past cli_set_model.
    assert "ui.pane.setModel" in core._DEDICATED_CLOSE_ACTIONS


@pytest.mark.asyncio
async def test_a_commander_made_by_an_agent_does_not_say_so(monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_team_backend import commander_ws

    calls = _window(monkeypatch, {"ok": False, "error_code": "model-extra-usage", "error": "x"})
    # As commander_create calls it, then as the main window's request does.
    await commander_ws._apply_model("pc", "fable")
    await commander_ws._apply_model("pc", "fable", source="user")
    assert ["atComputer" in c["args"] for c in calls] == [False, True]


@pytest.mark.asyncio
async def test_the_chat_asks_for_no_restart_and_nothing_is_saved_on_needs_restart(
    monkeypatch: pytest.MonkeyPatch, recorded: dict[str, list[Any]],
) -> None:
    calls = _window(monkeypatch, {"ok": False, "error_code": "needs-restart", "error": "x"})
    pane = agent_messaging.current("pc")

    result = await pane_model_tool.switch_pane_model(
        pane, "claude-opus-4-8", "", caller=None, who="telegram:alice", source="channel", restart=False,
    )

    assert result["ok"] is False and result["error_code"] == "needs-restart"
    assert calls[0]["args"] == {"paneId": "pc", "model": "claude-opus-4-8", "effort": "", "restart": False,
                                "byUser": True}
    assert recorded["saved"] == [] and recorded["audited"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize(("source", "by_user"), [("user", True), ("channel", True), ("agent", False)])
async def test_the_window_is_told_when_the_user_asked_for_the_switch(
    monkeypatch: pytest.MonkeyPatch, recorded: dict[str, list[Any]], source: str, by_user: bool,
) -> None:
    calls = _window(monkeypatch, {"ok": True, "method": "restart", "paneId": "pc"})

    await pane_model_tool.switch_pane_model(
        agent_messaging.current("pc"), "opus", "", caller=None, who="x", source=source)

    assert calls[0]["args"].get("byUser", False) is by_user
