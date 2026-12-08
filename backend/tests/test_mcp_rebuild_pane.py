"""cli_rebuild_pane: rebuild named panes through their window.

What these pin: one pane is asked of its window by id with `force` passed
through, and the window's row comes back flattened with the pane's address;
pane_ids are grouped per workspace and each pane answers on its own row, an
unknown id and the caller's own pane included; a filter is sent to the
caller's workspace with the caller excluded; force is audited; the caller's
own pane and a window that does not answer are refused.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging
from agent_team_backend.mcp_server import pane_rebuild_tool, wiring
from agent_team_backend.mcp_server import server as core
from agent_team_backend.mcp_server.pane_rebuild_tool import RebuildFilter


@pytest.fixture(autouse=True)
def _clean_registry() -> Any:
    agent_messaging._reset_for_test()
    agent_messaging.register("pa", "commander", "/ws/alpha", agent_key="claude")
    agent_messaging.register("pc", "child", "/ws/alpha", agent_key="claude")
    agent_messaging.register("px", "codex-child", "/ws/alpha", agent_key="codex")
    agent_messaging.register("pb", "other", "/ws/beta", agent_key="claude")
    yield
    agent_messaging._reset_for_test()


@pytest.fixture(autouse=True)
def audited(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    out: list[Any] = []
    monkeypatch.setattr(pane_rebuild_tool, "_audit", lambda *a, **k: out.append(a))
    return out


def _ctx(pane_id: str = "pa") -> Any:
    params = {"pane": pane_id, "t": wiring.caller_token(pane_id)}
    return SimpleNamespace(
        request_context=SimpleNamespace(request=SimpleNamespace(query_params=params))
    )


def _window(monkeypatch: pytest.MonkeyPatch, rows_for: Any) -> list[dict[str, Any]]:
    """Each window answers with rows_for(workspace_path, args)."""
    calls: list[dict[str, Any]] = []

    async def fake(workspace_path: str, op: str, **kwargs: Any) -> dict[str, Any]:
        calls.append({"workspace_path": workspace_path, "op": op, **kwargs})
        return {"ok": True, "result": {"results": rows_for(workspace_path, kwargs["args"])}}

    monkeypatch.setattr(core, "_ui_request", fake)
    return calls


def _rebuilt(pane_id: str) -> dict[str, Any]:
    return {"paneId": pane_id, "ok": True, "rebuilt": True, "status": "error",
            "newPaneId": f"{pane_id}-new", "resumedSessionId": f"s-{pane_id}"}


@pytest.mark.asyncio
async def test_one_pane_is_rebuilt_by_its_window_and_answers_flat(
    monkeypatch: pytest.MonkeyPatch, audited: list[Any],
) -> None:
    calls = _window(monkeypatch, lambda ws, args: [_rebuilt(i) for i in args["paneIds"]])

    result = await pane_rebuild_tool.cli_rebuild_pane(_ctx(), target="child")

    assert result == {
        "target": "alpha/child", "pane_id": "pc", "ok": True, "rebuilt": True,
        "new_pane_id": "pc-new", "resumed_session_id": "s-pc", "reason": None, "status": "error",
    }
    assert calls[0]["action"] == "ui.pane.rebuild"
    assert calls[0]["route_pane_id"] == "pc"
    assert calls[0]["args"] == {"paneIds": ["pc"], "force": False}
    assert audited[0][0] == "pc"
    assert audited[0][4] is False


@pytest.mark.asyncio
async def test_a_busy_refusal_comes_back_as_the_windows_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    _window(monkeypatch, lambda ws, args: [{"paneId": "pc", "ok": False, "rebuilt": False, "reason": "pane-busy"}])

    result = await pane_rebuild_tool.cli_rebuild_pane(_ctx(), pane_id="pc")

    assert result["ok"] is False
    assert result["rebuilt"] is False
    assert result["reason"] == "pane-busy"


@pytest.mark.asyncio
async def test_a_mismatched_pane_answers_how_the_account_handling_settled_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _window(monkeypatch, lambda ws, args: [{"paneId": "pc", "ok": True, "rebuilt": False,
                                            "status": "account_mismatch", "mode": "copied",
                                            "resumedSessionId": "s-forked"}])

    result = await pane_rebuild_tool.cli_rebuild_pane(_ctx(), target="child")

    assert result["mode"] == "copied"
    assert result["rebuilt"] is False
    assert result["new_pane_id"] is None
    assert result["resumed_session_id"] == "s-forked"


@pytest.mark.asyncio
async def test_force_is_passed_to_the_window_and_audited(
    monkeypatch: pytest.MonkeyPatch, audited: list[Any],
) -> None:
    calls = _window(monkeypatch, lambda ws, args: [_rebuilt("pc")])

    await pane_rebuild_tool.cli_rebuild_pane(_ctx(), target="child", force=True)

    assert calls[0]["args"]["force"] is True
    assert audited[0][4] is True


@pytest.mark.asyncio
async def test_the_callers_own_pane_is_refused_before_the_window(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _window(monkeypatch, lambda ws, args: [])

    result = await pane_rebuild_tool.cli_rebuild_pane(_ctx(), target="commander")

    assert result["error_code"] == "self-rebuild"
    assert calls == []


@pytest.mark.asyncio
async def test_pane_ids_are_grouped_per_workspace_and_answered_per_pane(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _window(monkeypatch, lambda ws, args: [_rebuilt(i) for i in args["paneIds"]])

    result = await pane_rebuild_tool.cli_rebuild_pane(_ctx(), pane_ids=["pc", "pb", "nope", "pa", "px"])

    assert {c["workspace_path"]: c["args"]["paneIds"] for c in calls} == {
        "/ws/alpha": ["pc", "px"], "/ws/beta": ["pb"]}
    by_id = {r["pane_id"]: r for r in result["results"]}
    assert by_id["nope"]["reason"] == "unknown-pane-id"
    assert by_id["pa"]["reason"] == "self"
    assert by_id["pb"]["new_pane_id"] == "pb-new"
    assert result["rebuilt"] == 3
    assert result["ok"] is False


@pytest.mark.asyncio
async def test_a_filter_goes_to_the_callers_workspace_without_the_caller(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _window(monkeypatch, lambda ws, args: [_rebuilt("px")])

    result = await pane_rebuild_tool.cli_rebuild_pane(_ctx(), filter=RebuildFilter(status="exited"))

    assert calls[0]["workspace_path"] == "/ws/alpha"
    assert calls[0]["args"] == {
        "force": False, "excludePaneIds": ["pa"],
        "filter": {"status": ["exited"], "workspacePath": "/ws/alpha"},
    }
    assert result == {"ok": True, "rebuilt": 1, "results": [pane_rebuild_tool._row(_rebuilt("px"))]}


@pytest.mark.asyncio
async def test_a_window_that_does_not_answer_fails_each_named_pane(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake(workspace_path: str, op: str, **kwargs: Any) -> dict[str, Any]:
        return {"ok": False, "error": "timed out", "error_code": "ui_action_timeout"}

    monkeypatch.setattr(core, "_ui_request", fake)

    one = await pane_rebuild_tool.cli_rebuild_pane(_ctx(), target="child")
    many = await pane_rebuild_tool.cli_rebuild_pane(_ctx(), pane_ids=["pc"])

    assert one["error_code"] == "ui_action_timeout"
    assert many["results"][0]["reason"] == "ui_action_timeout"
    assert many["ok"] is False


def test_rebuild_is_a_dedicated_action_and_a_slow_one() -> None:
    assert core._DEDICATED_CLOSE_ACTIONS["ui.pane.rebuild"] == "cli_rebuild_pane"
    assert "ui.pane.rebuild" in core._UI_INVOKE_SLOW_ACTIONS


def test_a_stuck_pane_hint_names_the_rebuild_tool() -> None:
    assert core._stuck_pane_hint(SimpleNamespace(display_status="error"))["hint"].endswith("cli_rebuild_pane")
    assert core._stuck_pane_hint(SimpleNamespace(display_status="exited"))["status"] == "exited"
    assert core._stuck_pane_hint(SimpleNamespace(display_status="idle")) == {}
