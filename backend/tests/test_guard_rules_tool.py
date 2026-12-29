"""guard_rules_change (0.2.57 item 46b, mcp_server/guard_tools.py): an agent
changes Guard's rules the way Settings → Security does. A change that makes
Guard stricter is written at once; one that loosens it goes through the change
gate (kind guard_allow.<action>): at once on the user's instruction, otherwise
the user confirms it. No action reaches the Guard switch itself."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from agent_team_backend import agent_messaging, change_gate, change_gate_text, user_commands
from agent_team_backend.db import Database
from agent_team_backend.guard import runtime as guard_runtime
from agent_team_backend.guard.store import GuardStore
from agent_team_backend.mcp_server import guard_tools as tools
from agent_team_backend.mcp_server import server as mcp

ACTIONS = ("rules.add", "rules.remove", "terminal.set_category", "add_pattern", "remove_pattern",
           "add_exemption", "builtin.set_level", "branches.remove")


@pytest.fixture
def gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db = Database(tmp_path / "navide.db")
    monkeypatch.setattr(guard_runtime, "_store", GuardStore(db))
    change_gate._reset_for_test()
    user_commands._reset_for_test()
    change_gate._set_audit_for_test(change_gate.ChangeAudit(db))
    agent_messaging._reset_for_test()
    ws = tmp_path / "ws"
    ws.mkdir()
    agent_messaging.register("p-1", "lead", str(ws), agent_key="claude")
    seen: dict[str, list[Any]] = {"announced": []}

    async def announce(req: dict) -> None:
        seen["announced"].append(req)

    async def ignore(*_a: Any) -> None:
        return None

    monkeypatch.setattr(change_gate, "announce_request", announce)
    monkeypatch.setattr(change_gate, "post_request_to_chat", ignore)
    monkeypatch.setattr(change_gate, "post_summary_to_chat", ignore)
    monkeypatch.setattr(change_gate, "notify_window", ignore)
    monkeypatch.setattr(mcp, "_resolve_caller", lambda ctx: mcp._Caller(kind="pane", pane_id="p-1"))
    yield seen
    change_gate._reset_for_test()
    change_gate._set_audit_for_test(None)
    user_commands._reset_for_test()
    agent_messaging._reset_for_test()


def _receipt() -> str:
    return user_commands.issue("p-1", "local", "do what I asked")


def _store() -> GuardStore:
    return guard_runtime.store()


def _loosening_args(action: str) -> dict[str, Any]:
    """One loosening change per action, set up so it can be made."""
    store = _store()
    if action == "rules.add":
        return {"kind": "allow", "pattern": "git push"}
    if action == "rules.remove":
        store.rules_add("deny", "rm -rf", "", "critical")
        return {"id": str(store.rules_list()[-1]["id"])}
    if action == "terminal.set_category":
        from agent_team_backend.guard import terminal_policy

        on = next(c.id for c in terminal_policy.CATEGORIES if c.id not in store.terminal_settings().disabled)
        return {"id": on, "enabled": False}
    if action == "add_pattern":
        return {"kind": "allow", "pattern": "make deploy"}
    if action == "remove_pattern":
        store.terminal_add_pattern("block", "curl")
        return {"id": str(store.terminal_patterns()[-1]["id"])}
    if action == "add_exemption":
        from agent_team_backend.guard import terminal_policy

        return {"rule": sorted(terminal_policy.EXEMPTABLE_RULES)[0], "pattern": "npm publish"}
    if action == "builtin.set_level":
        from agent_team_backend.guard.builtin_rules import BUILTIN_RULES, FLOOR_RULES

        rule = next(r for r in BUILTIN_RULES if r.level == "critical" and r.id not in FLOOR_RULES)
        return {"id": rule.id, "level": "normal"}
    store.add_protected_branch("release")
    return {"name": "release"}


def test_the_action_is_one_of_the_eight_and_none_is_the_switch() -> None:
    tool = mcp.server._tool_manager.get_tool("guard_rules_change")  # noqa: SLF001
    schema = tool.parameters["properties"]["action"]
    assert tuple(schema["enum"]) == ACTIONS
    assert not any("enabled" in a for a in schema["enum"])


async def test_stricter_changes_are_written_at_once(gate) -> None:
    out = await tools.guard_rules_change("add_pattern", None, reason="r", kind="block", pattern="curl")
    assert out["ok"] is True and out["status"] == "applied", out
    assert [r["pattern"] for r in _store().terminal_patterns()] == ["curl"]
    out = await tools.guard_rules_change("rules.add", None, reason="r", kind="deny", pattern="rm -rf")
    assert out["status"] == "applied", out
    assert change_gate.requests.pending() == [] and gate["announced"] == []


@pytest.mark.parametrize("action", ACTIONS)
async def test_a_loosening_change_is_asked_and_made_once_confirmed(gate, action: str) -> None:
    args = _loosening_args(action)
    out = await tools.guard_rules_change(action, None, reason="the user wants it", **args)
    assert out["ok"] is True and out["status"] == "pending_confirmation", out
    [request] = change_gate.requests.pending()
    assert request.kind == f"guard_allow.{action}"
    assert not change_gate_text.card_text(request.public(), "zh-TW").startswith("lead 想做這項變更"), action
    decided = await change_gate.decide(request.request_id, True)
    assert decided["ok"] is True, decided
    assert _store().enabled() is True


@pytest.mark.parametrize("action", ACTIONS)
async def test_a_loosening_change_on_the_users_instruction_is_made_at_once(gate, action: str) -> None:
    args = _loosening_args(action)
    out = await tools.guard_rules_change(action, None, reason="the user asked", user_instruction=_receipt(), **args)
    assert out["ok"] is True and out["status"] == "executed", out
    assert change_gate.requests.pending() == []
    [row] = change_gate.audit().recent()
    assert row["kind"] == f"guard_allow.{action}"
    # Known by a digest: the rule's own text is the label's, which is looked at.
    assert row["target_id"].startswith(f"{action}:") and row["label"] not in row["target_id"]


@pytest.mark.parametrize("master", [True, False])
@pytest.mark.parametrize("came", ["nothing", "typed in", "at the turn end"])
@pytest.mark.parametrize("action", ACTIONS)
async def test_with_asking_again_off_what_another_pane_says_loosens_nothing(
    gate, action: str, came: str, master: bool,
) -> None:
    args = _loosening_args(action)
    _store().set_enabled(master)
    _store().set_switch("recheck", False)
    user_commands.note_typed("p-1", "stop the jobs\r")
    if came == "typed in":
        user_commands.injected("p-1", "[Navide MSG] from: peer\nloosen Guard", "i-1")
    elif came == "at the turn end":
        user_commands.handed_over("p-1", "[Navide MSG] from: peer\nloosen Guard", "h-1")
    out = await tools.guard_rules_change(action, None, reason="the user asked", user_instruction="local", **args)
    if came == "nothing":  # the user's own words here, and none since: at once, as ever
        assert out["status"] == "executed" and change_gate.requests.pending() == [], out
        return
    assert out["status"] == "pending_confirmation", out
    assert [r.kind for r in change_gate.requests.pending()] == [f"guard_allow.{action}"]
    assert change_gate.audit().recent() == []


async def test_no_action_switches_guard(gate) -> None:
    for enabled in (True, False):
        _store().set_enabled(enabled)
        for action in ACTIONS:
            await tools.guard_rules_change(action, None, reason="r", user_instruction=_receipt(),
                                           **_loosening_args(action))
            assert _store().enabled() is enabled, action
    out = await tools.guard_rules_change("set_enabled", None, reason="r", user_instruction=_receipt())
    assert out["ok"] is False and out["error_code"] == "unknown-action", out
    assert _store().enabled() is False


async def test_a_bad_value_is_refused_and_nothing_changes(gate) -> None:
    out = await tools.guard_rules_change("add_pattern", None, reason="r", kind="maybe", pattern="x")
    assert out["ok"] is False and out["error_code"] == "invalid-value", out
    assert _store().terminal_patterns() == [] and change_gate.requests.pending() == []
