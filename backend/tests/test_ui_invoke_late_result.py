"""A ui_invoke that times out keeps running in the window. Its answer used to
be dropped on arrival, so callers redid work that had gone through (12-04
Windows report). Now the timeout carries an invocation_id and the late answer
can be read back with ui_invoke_result."""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging, app
from agent_team_backend.mcp_server import auth as plan_mcp_auth, server as plan_mcp


@pytest.fixture(autouse=True)
def _clean(monkeypatch: pytest.MonkeyPatch) -> Any:
    agent_messaging._reset_for_test()
    plan_mcp._ui_invoke_pending.pending.clear()
    plan_mcp._ui_late_results.clear()

    async def fake_broadcast(event: dict[str, Any], **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr(app, "broadcast", fake_broadcast)
    monkeypatch.setattr(plan_mcp, "_UI_INVOKE_TIMEOUT_S", 0.05)
    # A connected window for the workspace: the timeout is an action timeout.
    agent_messaging.register("p1", "worker", "/ws/gamma", owner=object())
    yield
    agent_messaging._reset_for_test()
    plan_mcp._ui_late_results.clear()


def _ctx() -> Any:
    params = {"client": "host", "t": plan_mcp_auth.internal_token()}
    return SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(query_params=params)))


async def _timed_out() -> str:
    reply = await plan_mcp.ui_invoke("/ws/gamma", "editor.save", _ctx(), None)
    assert reply["ok"] is False
    assert reply["error_code"] == "ui_action_timeout"
    assert "not a failure" in reply["error"]
    assert "ui_invoke_result" in reply["error"]
    return reply["invocation_id"]


@pytest.mark.asyncio
async def test_a_success_after_the_timeout_can_be_read_back() -> None:
    invocation = await _timed_out()

    running = await plan_mcp.ui_invoke_result(invocation, _ctx())
    assert running == {"ok": True, "status": "running", "action": "editor.save"}

    late = {"ok": True, "result": {"saved": True}, "error": None}
    assert plan_mcp.resolve_ui_invoke(invocation, late) is True

    done = await plan_mcp.ui_invoke_result(invocation, _ctx())
    assert done == {"ok": True, "status": "done", "action": "editor.save", "result": late}


@pytest.mark.asyncio
async def test_a_failure_after_the_timeout_keeps_its_error() -> None:
    invocation = await _timed_out()
    late = {"ok": False, "result": None, "error": "file is read-only", "error_code": "ro"}
    plan_mcp.resolve_ui_invoke(invocation, late)

    done = await plan_mcp.ui_invoke_result(invocation, _ctx())
    assert done["status"] == "done"
    assert done["result"]["ok"] is False
    assert done["result"]["error"] == "file is read-only"
    # A second answer for the same id does not overwrite the first.
    assert plan_mcp.resolve_ui_invoke(invocation, {"ok": True, "result": None, "error": None}) is False
    assert (await plan_mcp.ui_invoke_result(invocation, _ctx()))["result"] is late


@pytest.mark.asyncio
async def test_an_unknown_id_is_refused() -> None:
    reply = await plan_mcp.ui_invoke_result("never-issued", _ctx())
    assert reply["ok"] is False
    assert reply["error_code"] == "ui_invocation_unknown"
    # An answer nobody waits for and nobody expects is still dropped.
    assert plan_mcp.resolve_ui_invoke("never-issued", {"ok": True, "result": None, "error": None}) is False


@pytest.mark.asyncio
async def test_an_id_older_than_an_hour_has_expired(monkeypatch: pytest.MonkeyPatch) -> None:
    invocation = await _timed_out()
    real = plan_mcp.time.time
    monkeypatch.setattr(plan_mcp.time, "time", lambda: real() + plan_mcp._UI_LATE_RESULT_TTL_S + 1)
    reply = await plan_mcp.ui_invoke_result(invocation, _ctx())
    assert reply["error_code"] == "ui_invocation_unknown"


@pytest.mark.asyncio
async def test_the_store_keeps_only_the_newest(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plan_mcp, "_UI_LATE_RESULT_MAX", 2)
    first = await _timed_out()
    await _timed_out()
    last = await _timed_out()
    assert first not in plan_mcp._ui_late_results
    assert (await plan_mcp.ui_invoke_result(last, _ctx()))["status"] == "running"


@pytest.mark.asyncio
async def test_a_withdrawn_sign_in_gets_no_invocation_id() -> None:
    # Withdrawn on timeout, so it will not finish: nothing to look up.
    reply = await plan_mcp._ui_request("/ws/gamma", "invoke", action="ui.accounts.signIn")
    assert reply["error_code"] == "ui_action_timeout"
    assert "invocation_id" not in reply
