"""cli_rescue_scan / cli_rescue_pane (plan_c798c5).

What these pin: the scan asks every main window and merges their rows,
commanders and chat-bound panes first, with the recent rescue records; a
window that does not answer is counted, not fatal. A rescue asks the pane's
own window by id and flattens its row with the pane's address; the caller's
own pane is refused before any window is asked.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging, app, pane_rescue
from agent_team_backend.mcp_server import pane_rescue_tool, wiring
from agent_team_backend.mcp_server import server as core


@pytest.fixture(autouse=True)
def _registry(monkeypatch: pytest.MonkeyPatch, tmp_path) -> Any:
    monkeypatch.setenv("AGENT_TEAM_DATA_DIR", str(tmp_path))
    agent_messaging._reset_for_test()
    agent_messaging.register("pa", "caller", "/ws/alpha", agent_key="claude")
    agent_messaging.register("pc", "child", "/ws/alpha", agent_key="claude")
    monkeypatch.setattr(pane_rescue_tool, "_commander_name", lambda pid: "IDA指揮" if pid == "cmd" else "")
    monkeypatch.setattr(pane_rescue_tool, "_chat_bound", lambda pid: pid == "tg")
    yield
    agent_messaging._reset_for_test()


def _ctx(pane_id: str = "pa") -> Any:
    params = {"pane": pane_id, "t": wiring.caller_token(pane_id)}
    return SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(query_params=params)))


def _row(pane_id: str, **over: Any) -> dict[str, Any]:
    return {"paneId": pane_id, "name": pane_id, "workspacePath": "/ws/alpha", "agentKey": "claude",
            "problems": ["exited"], "remedies": ["reopen"], "needsUser": [], "waiting": [],
            "suggestClose": False, "missed": 0, **over}


@pytest.mark.asyncio
async def test_the_scan_merges_every_window_commanders_first(monkeypatch: pytest.MonkeyPatch) -> None:
    w1, w2, w3 = object(), object(), object()
    monkeypatch.setattr(app, "main_window_sessions", lambda: [w1, w2, w3])
    asked: list[Any] = []

    async def fake(session: Any, action: str, args: Any, caller: Any, *, timeout: float) -> Any:
        asked.append((session, action, args))
        if session is w1:
            return {"ok": True, "result": {"rows": [_row("plain"), _row("tg")]}}
        if session is w2:
            return {"ok": True, "result": {"rows": [_row("cmd", missed=3), _row("plain")]}}
        return None

    monkeypatch.setattr(core, "_window_request", fake)
    await pane_rescue.record({"at": 5, "trigger": "manual", "pane_id": "old", "workspace_path": "/ws/alpha"})

    result = await pane_rescue_tool.cli_rescue_scan(_ctx())

    assert {a[1] for a in asked} == {"ui.pane.rescueScan"}
    assert [r["pane_id"] for r in result["panes"]] == ["cmd", "tg", "plain"]
    assert result["panes"][0]["commander"] == "IDA指揮"
    assert result["panes"][0]["missed_messages"] == 3
    assert result["panes"][1]["chat_bound"] is True
    assert result["windows_unanswered"] == 1
    assert [r["pane_id"] for r in result["recent_rescues"]] == ["old"]


@pytest.mark.asyncio
async def test_the_scan_names_a_pane_as_cli_get_status_does(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app, "main_window_sessions", lambda: [object()])

    async def fake(session: Any, action: str, args: Any, caller: Any, *, timeout: float) -> Any:
        return {"ok": True, "result": {"rows": [{**_row("pc"), "name": "a title it shares"}]}}

    monkeypatch.setattr(core, "_window_request", fake)
    result = await pane_rescue_tool.cli_rescue_scan(_ctx())
    assert [(p["pane_id"], p["name"]) for p in result["panes"]] == [("pc", "child")]


@pytest.mark.asyncio
async def test_the_scan_narrows_to_one_workspace(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app, "main_window_sessions", lambda: [object()])
    seen: list[Any] = []

    async def fake(session: Any, action: str, args: Any, caller: Any, *, timeout: float) -> Any:
        seen.append(args)
        return {"ok": True, "result": {"rows": []}}

    monkeypatch.setattr(core, "_window_request", fake)
    await pane_rescue_tool.cli_rescue_scan(_ctx(), workspace_path="/ws/beta")
    assert seen == [{"workspacePath": "/ws/beta"}]


@pytest.mark.asyncio
async def test_the_scan_lists_a_pane_auto_reclaimed_and_never_opened_again(monkeypatch: pytest.MonkeyPatch) -> None:
    # 2026-12-20 17:57: the live-CLI limit reclaimed two panes still waiting
    # for their commander's go; the scan did not list them for 80 minutes.
    from agent_team_backend import auto_reclaim

    monkeypatch.setattr(app, "main_window_sessions", lambda: [object()])

    async def fake(session: Any, action: str, args: Any, caller: Any, *, timeout: float) -> Any:
        return {"ok": True, "result": {"rows": [_row("plain")]}}

    monkeypatch.setattr(core, "_window_request", fake)
    agent_messaging.register("ios", "iOS原生App", "/ws/alpha", agent_key="claude", realized=False)
    agent_messaging.register("beta", "other-ws", "/ws/beta", agent_key="claude", realized=False)
    agent_messaging.register("open", "opened-again", "/ws/alpha", agent_key="claude")
    agent_messaging.register("swept", "swept", "/ws/alpha", agent_key="claude", realized=False)
    agent_messaging.register("restored", "restart-card", "/ws/alpha", agent_key="claude", realized=False)
    monkeypatch.setattr(auto_reclaim, "_AUTO_RECLAIMED", {
        "ios": {"name": "iOS原生App", "reason": "limit", "at": 100.0},
        "beta": {"name": "other-ws", "reason": "pressure", "at": 90.0},
        "open": {"name": "opened-again", "reason": "limit", "at": 80.0},
        # The timed idle sweep's are ordinary cards, as before.
        "swept": {"name": "swept", "reason": "idle", "at": 70.0},
    })

    result = await pane_rescue_tool.cli_rescue_scan(_ctx())

    assert [r["pane_id"] for r in result["panes"]] == ["plain", "beta", "ios"]
    ios = result["panes"][2]
    assert ios["problems"] == ["reclaimed"]
    assert ios["reclaimed"] == {"reason": "limit", "at": 100.0}
    assert ios["remedies"] == [] and ios["needs_user"] == [] and ios["name"] == "iOS原生App"
    assert "reclaimed" not in result["panes"][0]

    narrowed = await pane_rescue_tool.cli_rescue_scan(_ctx(), workspace_path="/ws/alpha")
    assert [r["pane_id"] for r in narrowed["panes"]] == ["plain", "ios"]


@pytest.mark.asyncio
async def test_a_rescue_is_asked_of_the_panes_window_and_answers_flat(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, Any]] = []

    async def fake(workspace_path: str, op: str, **kwargs: Any) -> dict[str, Any]:
        calls.append({"workspace_path": workspace_path, **kwargs})
        return {"ok": True, "result": {"results": [{
            "paneId": "pc", "ok": True, "rescued": True, "newPaneId": "pc2", "done": ["reopen"],
            "problems": ["exited"], "needsUser": [], "suggestClose": False, "missedSent": 2,
        }]}}

    audited: list[tuple[Any, ...]] = []
    monkeypatch.setattr(core, "_ui_request", fake)
    monkeypatch.setattr(pane_rescue_tool, "_audit", lambda *a: audited.append(a))
    result = await pane_rescue_tool.cli_rescue_pane(_ctx(), target="child")

    assert calls[0]["action"] == "ui.pane.rescue"
    assert calls[0]["route_pane_id"] == "pc"
    who = calls[0]["args"].pop("by")
    assert calls[0]["args"] == {"paneIds": ["pc"], "trigger": "agent"}
    # Navide Guard's audit trail says who rescued the pane and what was done.
    assert audited and audited[0][0] == "pc" and audited[0][2] == who and "caller" in who
    assert audited[0][3]["done"] == ["reopen"]
    assert result == {
        "target": "alpha/child", "pane_id": "pc", "ok": True, "rescued": True, "new_pane_id": "pc2",
        "done": ["reopen"], "problems": ["exited"], "needs_user": [], "suggest_close": False,
        "missed_sent": 2, "reason": None,
    }


@pytest.mark.asyncio
async def test_the_callers_own_pane_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    async def never(*a: Any, **k: Any) -> Any:
        raise AssertionError("no window may be asked")

    monkeypatch.setattr(core, "_ui_request", never)
    result = await pane_rescue_tool.cli_rescue_pane(_ctx(), target="caller")
    assert result["error_code"] == "self-rescue"


def test_the_rescue_action_points_raw_invokes_at_the_tool() -> None:
    assert core._DEDICATED_CLOSE_ACTIONS["ui.pane.rescue"] == "cli_rescue_pane"
    assert "ui.pane.rescue" in core._UI_INVOKE_SLOW_ACTIONS
