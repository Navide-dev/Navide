"""plan_set_pinned (0.2.58, plan_tools.py): one plan's pin in the Plans list,
through the change gate. With a receipt for the user's instruction the Host
is asked at once (`plugins.agent_action.request`, action planPin) and the
change is audited; without one the Host is never called and the user is
asked first."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from agent_team_backend import app, change_gate
from agent_team_backend.mcp_server import server as mcp
from agent_team_backend.plugins import agent_tools_contract as contract
from agent_team_backend.plugins.builtin.navide_plans import plan_tools

from .test_ui_parity_tools import _executed, _pending, _receipt, gate  # noqa: F401 - gate is a fixture

PLAN = ".agent-team/plans/alpha_1a2b3c.html"


@pytest.fixture
def host(gate, monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:  # noqa: F811
    monkeypatch.setattr(plan_tools, "resolve_caller", lambda ctx: mcp._Caller(kind="pane", pane_id="p-1"))
    events: list[dict[str, Any]] = []

    async def unicast_host(event: dict[str, Any]) -> bool:
        events.append(event)
        payload = event["payload"]
        before = ["other_4d5e6f.html"]
        after = [*before, payload["rel_path"]] if payload["pinned"] else before
        answer = {"ok": True, "planPin": True, "relPath": payload["rel_path"], "pinned": payload["pinned"],
                  "before": before, "after": after}
        asyncio.get_running_loop().call_soon(mcp.resolve_plugin_agent_action, payload["request_id"], answer)
        return True

    monkeypatch.setattr(app, "unicast_host", unicast_host)
    return events


async def test_with_a_receipt_the_host_pins_at_once(gate, host) -> None:  # noqa: F811
    out = await plan_tools.plan_set_pinned(rel_path=PLAN, pinned=True, ctx=None, user_instruction=_receipt())
    _executed(out, "plan.pin")
    assert out["rel_path"] == PLAN and out["pinned"] is True
    assert out["pinned_plans"] == ["other_4d5e6f.html", PLAN]
    [event] = host
    assert event["type"] == contract.PLUGIN_AGENT_ACTION_REQUEST_EVENT
    payload = event["payload"]
    assert set(payload) == {"request_id", "action", "plugin_id", "requester", "workspace_path", "rel_path", "pinned"}
    assert (payload["action"], payload["plugin_id"], payload["rel_path"], payload["pinned"]) == (
        "planPin", "navide.plans", PLAN, True)
    assert payload["workspace_path"] == str(gate["ws"])
    [row] = change_gate.audit().recent()
    assert row["target_id"] == PLAN
    assert row["before"] == {"pinned": False} and row["after"] == {"pinned": True}


async def test_without_a_receipt_the_host_is_not_called(gate, host) -> None:  # noqa: F811
    out = await plan_tools.plan_set_pinned(rel_path=PLAN, pinned=False, ctx=None)
    _pending(out, gate)
    assert host == []
    assert change_gate.audit().recent() == []


async def test_a_host_without_plans_storage_is_reported(gate, host, monkeypatch) -> None:  # noqa: F811
    async def unavailable(event: dict[str, Any]) -> bool:
        answer = {"ok": False, "error": "Plans storage is unavailable", "error_code": "ACTION_FAILED"}
        asyncio.get_running_loop().call_soon(mcp.resolve_plugin_agent_action, event["payload"]["request_id"], answer)
        return True

    monkeypatch.setattr(app, "unicast_host", unavailable)
    out = await plan_tools.plan_set_pinned(rel_path=PLAN, pinned=True, ctx=None, user_instruction=_receipt())
    assert out["ok"] is False and out["error"] == "Plans storage is unavailable"
    assert out["error_code"] == "ACTION_FAILED"
    # Recorded as failed: every outcome is on record, not only a change.
    assert [row["status"] for row in change_gate.audit().recent()] == ["failed"]


def test_the_first_docstring_line_is_a_full_sentence() -> None:
    first = (plan_tools.plan_set_pinned.__doc__ or "").strip().splitlines()[0]
    assert first == "Pin a plan to the top of the Plans list (pinned=true) or unpin it."
    assert "user_instruction" in (plan_tools.plan_set_pinned.__doc__ or "")
