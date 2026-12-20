"""The changes the window already offers, as agent tools through the change
gate (0.2.58, mcp_server/ui_parity_tools.py): with a receipt for the user's
instruction each runs at once and is audited; without one nothing changes
and the user is asked first."""

from __future__ import annotations

import asyncio
import json
import secrets
from pathlib import Path
from typing import Any

import pytest

from agent_team_backend import agent_account_changes, agent_messaging, app, change_gate, change_gate_text, server_link, user_commands, ws_handlers
from agent_team_backend.db import Database
from agent_team_backend.mcp_server import server as mcp
from agent_team_backend.mcp_server import ui_parity_tools as tools
from agent_team_backend.plugins import agent_tools_contract as contract
from agent_team_backend.profiles_store import CliProfilesStore
from agent_team_backend.projects import ProjectStore
from agent_team_backend.recent_workspaces import RecentWorkspacesStore

LINK_ID = "ab" * 16


@pytest.fixture
def gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db = Database(tmp_path / "navide.db")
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
    yield {"seen": seen, "ws": ws, "db": db, "tmp": tmp_path}
    change_gate._reset_for_test()
    change_gate._set_audit_for_test(None)
    user_commands._reset_for_test()
    agent_messaging._reset_for_test()


def _receipt() -> str:
    return user_commands.issue("p-1", "local", "do what I asked")


def _executed(out: dict[str, Any], kind: str) -> None:
    assert out["ok"] is True and out["status"] == "executed", out
    rows = change_gate.audit().recent()
    assert len(rows) == 1 and rows[0]["kind"] == kind


def _pending(out: dict[str, Any], gate: dict[str, Any]) -> None:
    assert out["ok"] is True and out["status"] == "pending_confirmation" and out["request_id"], out
    assert change_gate.audit().recent() == []
    request = gate["seen"]["announced"][-1]
    assert request["status"] == "pending"
    # The card names who asks: the pane by name, or an outside client.
    who = request["requester"]
    assert who == {"kind": "pane", "pane_id": "p-1", "pane_name": "lead", "workspace": str(gate["ws"])} \
        or who == {"kind": "external", "pane_id": "", "pane_name": "", "workspace": ""}, who


# ── share links ─────────────────────────────────────────────────────────────


@pytest.fixture
def links(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict]]:
    calls: list[tuple[str, dict]] = []
    monkeypatch.setattr(server_link, "link_state", lambda: server_link.STATE_CONNECTED)

    async def links_request(verb: str, payload: dict) -> dict:
        calls.append((verb, payload))
        if verb == "extend":
            return {"ok": True, "payload": {"linkId": payload["linkId"], "expiresAt": "2026-12-20T00:00:00Z"}}
        if verb == "list":
            return {"ok": True, "payload": {"links": [{"linkId": c * 32} for c in "abc"]}}
        if verb == "revoke":
            return {"ok": True, "payload": {"linkId": payload["linkId"]}}
        return {"ok": False, "error": {"code": "UNKNOWN_TYPE", "message": verb}}

    monkeypatch.setattr(server_link, "links_request", links_request)
    return calls


async def test_share_extend_with_a_receipt_runs_at_once(gate, links) -> None:
    out = await tools.share_extend(link_id=LINK_ID, ctx=None, ttl_days=3, user_instruction=_receipt())
    _executed(out, "share.extend")
    assert out["expiresAt"] == "2026-12-20T00:00:00Z"
    assert _changes(links) == [("extend", {"linkId": LINK_ID, "ttlSeconds": 3 * 86400})]


def _changes(links: list[tuple[str, dict]]) -> list[tuple[str, dict]]:
    """What was asked of the server beyond listing (which only names the link)."""
    return [call for call in links if call[0] != "list"]


async def test_share_extend_without_a_receipt_asks(gate, links) -> None:
    out = await tools.share_extend(link_id=LINK_ID, ctx=None, ttl_days=3)
    _pending(out, gate)
    assert _changes(links) == []


def _revoked(links: list[tuple[str, dict]]) -> list[str]:
    return [payload["linkId"] for verb, payload in links if verb == "revoke"]


async def test_share_revoke_all_asks_even_with_a_receipt(gate, links) -> None:
    # A revoked link cannot be brought back: the user sees the card first.
    out = await tools.share_revoke_all(ctx=None, user_instruction=_receipt())
    _pending(out, gate)
    assert _revoked(links) == []
    done = await change_gate.decide(out["request_id"], True)
    assert done["status"] == "completed" and _revoked(links) == [c * 32 for c in "abc"]
    rows = change_gate.audit().recent()
    assert len(rows) == 3 and {r["kind"] for r in rows} == {"share.purge"}


async def test_share_revoke_all_without_a_receipt_asks(gate, links) -> None:
    out = await tools.share_revoke_all(ctx=None)
    _pending(out, gate)
    assert _revoked(links) == []


async def test_share_revoke_all_revokes_only_the_links_the_user_ticks(gate, links) -> None:
    out = await tools.share_revoke_all(ctx=None)
    _pending(out, gate)
    done = await change_gate.decide(out["request_id"], True, ["b" * 32])
    assert done["status"] == "completed" and _revoked(links) == ["b" * 32]


# ── CLI accounts ────────────────────────────────────────────────────────────


@pytest.fixture
def accounts(gate, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    tmp = gate["tmp"]
    store = CliProfilesStore(path=tmp / "cli-profiles.json", profiles_root=tmp / "profiles", db=gate["db"])
    monkeypatch.setattr(app, "cli_profiles_store", store, raising=False)
    sent: list[str] = []

    async def changed(reason: str, *_a: Any, **_k: Any) -> None:
        sent.append(reason)

    monkeypatch.setattr(ws_handlers, "_broadcast_profiles_changed", changed)
    profile = store.create(agent_key="claude", name="Work")
    return {"store": store, "profile": profile, "sent": sent}


async def test_cli_account_rename_with_a_receipt_runs_at_once(gate, accounts) -> None:
    pid = accounts["profile"]["id"]
    out = await tools.cli_account_rename(agent="claude", profile_id=pid, name="Home", ctx=None,
                                       user_instruction=_receipt())
    _executed(out, "account.rename")
    assert accounts["store"].get(pid)["name"] == "Home" and accounts["sent"] == ["rename"]


async def test_cli_account_rename_without_a_receipt_asks(gate, accounts) -> None:
    pid = accounts["profile"]["id"]
    out = await tools.cli_account_rename(agent="claude", profile_id=pid, name="Home", ctx=None)
    _pending(out, gate)
    assert accounts["store"].get(pid)["name"] == "Work" and accounts["sent"] == []


@pytest.fixture
def told(gate, monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """What agent_account_changes records and tells, in the gate's database."""
    agent_account_changes._set_log_for_test(agent_account_changes.ChangeLog(gate["db"]))
    sent: list[dict[str, Any]] = []

    async def tell(payload: dict[str, Any]) -> None:
        sent.append(payload)

    async def windows(_event: dict[str, Any]) -> None:
        return None

    monkeypatch.setattr(agent_account_changes, "_tell_chats", tell)
    monkeypatch.setattr(app, "broadcast_main_windows", windows, raising=False)
    yield sent
    agent_account_changes._reset_for_test()


# The user's decision (2026-12-20): agents reorder accounts directly, receipt or
# not; the change is recorded and told. With it turned off, the old gate rule.
async def test_cli_account_reorder_with_a_receipt_runs_at_once(gate, accounts, told) -> None:
    order = [accounts["profile"]["id"], "__default__"]
    out = await tools.cli_account_reorder(agent="claude", slot_ids=order, ctx=None, user_instruction=_receipt())
    assert out["ok"] is True and out["status"] == "executed", out
    assert accounts["store"].list()["slotOrder"]["claude"] == order and accounts["sent"] == ["reorder"]
    [row] = agent_account_changes.change_log().recent()
    assert (row["source"], row["requester"], row["field"], row["after"]) == ("local", "lead", "slotOrder", order)
    assert told == [{"notice": "account_order_set", "pane": "lead", "cli": "Claude Code"}]


async def test_cli_account_reorder_without_a_receipt_runs_at_once_too(gate, accounts, told) -> None:
    order = [accounts["profile"]["id"], "__default__"]
    out = await tools.cli_account_reorder(agent="claude", slot_ids=order, ctx=None)
    assert out["ok"] is True and out["status"] == "executed", out
    assert accounts["store"].list()["slotOrder"]["claude"] == order and gate["seen"]["announced"] == []
    assert agent_account_changes.change_log().recent()[0]["source"] == "agent"
    out = await tools.cli_account_reorder(agent="claude", slot_ids=[], ctx=None)
    assert out["status"] == "executed" and told[-1]["notice"] == "account_order_clear"


async def test_cli_account_reorder_to_the_order_it_has_records_and_tells_nothing(gate, accounts, told) -> None:
    # No order yet, cleared again: nothing changes.
    out = await tools.cli_account_reorder(agent="claude", slot_ids=[], ctx=None)
    assert out["ok"] is True and out["status"] == "executed", out
    assert agent_account_changes.change_log().recent() == [] and told == []
    order = [accounts["profile"]["id"], "__default__"]
    await tools.cli_account_reorder(agent="claude", slot_ids=order, ctx=None)
    assert len(agent_account_changes.change_log().recent()) == 1 and len(told) == 1
    # The same order again: still one record, one notice.
    out = await tools.cli_account_reorder(agent="claude", slot_ids=list(order), ctx=None)
    assert out["ok"] is True and out["status"] == "executed", out
    assert len(agent_account_changes.change_log().recent()) == 1 and len(told) == 1


async def test_cli_account_reorder_asks_when_direct_changes_are_off(gate, accounts, told, monkeypatch) -> None:
    monkeypatch.setattr(agent_account_changes, "DIRECT_APPLY", False)
    order = [accounts["profile"]["id"], "__default__"]
    _pending(await tools.cli_account_reorder(agent="claude", slot_ids=order, ctx=None), gate)
    assert "claude" not in accounts["store"].list()["slotOrder"] and accounts["sent"] == []
    out = await tools.cli_account_reorder(agent="claude", slot_ids=order, ctx=None, user_instruction=_receipt())
    _executed(out, "account.reorder")
    assert told == [] and agent_account_changes.change_log().recent() == []


# ── workspace ───────────────────────────────────────────────────────────────


@pytest.fixture
def workspace(gate, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    store = ProjectStore()
    monkeypatch.setattr(app, "project_store", store, raising=False)
    monkeypatch.setattr(app, "recent_workspaces_store",
                        RecentWorkspacesStore(path=gate["tmp"] / "recent-workspaces.json"), raising=False)
    sent: list[dict[str, Any]] = []

    async def broadcast(event: dict[str, Any], *, exclude: Any = None) -> None:
        sent.append(event)

    monkeypatch.setattr(app, "broadcast", broadcast, raising=False)
    return {"store": store, "sent": sent}


def _display_name(path: Path) -> str:
    project = ProjectStore().peek(str(path))
    return project.display_name if project is not None else ""


async def test_workspace_set_display_name_with_a_receipt_runs_at_once(gate, workspace) -> None:
    out = await tools.workspace_set_display_name(display_name="Client Portal", ctx=None, user_instruction=_receipt())
    _executed(out, "workspace.rename")
    assert out["display_name"] == "Client Portal" and _display_name(gate["ws"]) == "Client Portal"
    assert [e["type"] for e in workspace["sent"]] == ["project.ui_state_changed", "workspace.recent_changed"]


async def test_workspace_set_display_name_without_a_receipt_asks(gate, workspace) -> None:
    out = await tools.workspace_set_display_name(display_name="Client Portal", ctx=None)
    _pending(out, gate)
    assert _display_name(gate["ws"]) == "" and workspace["sent"] == []


async def test_another_workspace_asks_even_with_a_receipt(gate, workspace) -> None:
    other = gate["tmp"] / "other"
    other.mkdir()
    out = await tools.workspace_set_display_name(display_name="Elsewhere", ctx=None, workspace_path=str(other),
                                               user_instruction=_receipt())
    _pending(out, gate)
    assert _display_name(other) == "" and workspace["sent"] == []


# ── pane order ──────────────────────────────────────────────────────────────


@pytest.fixture
def window(gate, monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    agent_messaging.register("p-2", "worker", str(gate["ws"]), agent_key="claude")
    calls: list[dict[str, Any]] = []

    async def ui_request(workspace_path: str, op: str, **kwargs: Any) -> dict[str, Any]:
        calls.append({"workspace_path": workspace_path, "op": op, "action": kwargs.get("action"),
                      "args": kwargs.get("args")})
        return {"ok": True, "result": {"placed": True}}

    monkeypatch.setattr(mcp, "_ui_request", ui_request)
    return calls


async def test_cli_reorder_pane_with_a_receipt_runs_at_once(gate, window) -> None:
    out = await tools.cli_reorder_pane(target="", pane_id="p-2", before="p-1", ctx=None, user_instruction=_receipt())
    _executed(out, "pane.reorder")
    assert out["pane_id"] == "p-2" and out["before"] == "p-1"
    [call] = window
    assert call["op"] == "invoke" and call["action"] == "ui.pane.place"
    assert call["args"] == {"paneId": "p-2", "before": "p-1"}


async def test_cli_reorder_pane_without_a_receipt_asks(gate, window) -> None:
    out = await tools.cli_reorder_pane(target="", pane_id="p-2", before="p-1", ctx=None)
    _pending(out, gate)
    assert window == []


# ── plugin settings ─────────────────────────────────────────────────────────


@pytest.fixture
def host(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []

    async def unicast_host(event: dict[str, Any]) -> bool:
        payload = event["payload"]
        if payload["action"] == "settingInfo":
            answer = {"ok": True, "settingInfo": True, "pluginName": "Acme Notes", "settingTitle": "Autosave",
                      "type": "boolean"}
        else:
            events.append(event)
            answer = {"ok": True, "setting": True, "pluginId": payload["plugin_id"], "key": payload["key"],
                      "before": False, "value": payload["value"]}
        asyncio.get_running_loop().call_soon(mcp.resolve_plugin_agent_action, payload["request_id"], answer)
        return True

    monkeypatch.setattr(app, "unicast_host", unicast_host)
    return events


async def test_plugins_settings_set_with_a_receipt_runs_at_once(gate, host) -> None:
    out = await tools.plugins_settings_set(namespace="acme", name="notes", key="autosave", value=True, ctx=None,
                                         user_instruction=_receipt())
    _executed(out, "plugin.setting")
    assert out["pluginId"] == "acme.notes" and out["key"] == "autosave" and out["value"] is True
    [event] = host
    assert event["type"] == contract.PLUGIN_AGENT_ACTION_REQUEST_EVENT
    payload = event["payload"]
    assert set(payload) == {"request_id", "action", "plugin_id", "requester", "key", "value"}
    assert (payload["action"], payload["plugin_id"], payload["key"], payload["value"]) == (
        "setting", "acme.notes", "autosave", True)
    [row] = change_gate.audit().recent()
    assert row["before"] == {"value": False} and row["after"] == {"value": True}


def _old_value_host(monkeypatch: pytest.MonkeyPatch, old: str) -> None:
    async def unicast_host(event: dict[str, Any]) -> bool:
        payload = event["payload"]
        answer = {"ok": True, "setting": True, "pluginId": payload["plugin_id"], "key": payload["key"],
                  "before": old, "value": payload["value"]}
        asyncio.get_running_loop().call_soon(mcp.resolve_plugin_agent_action, payload["request_id"], answer)
        return True

    monkeypatch.setattr(app, "unicast_host", unicast_host)


async def test_a_string_settings_old_value_never_reaches_the_agent(gate, monkeypatch) -> None:
    old = "old-" + "value-" + secrets.token_hex(8)
    _old_value_host(monkeypatch, old)
    out = await tools.plugins_settings_set(namespace="acme", name="notes", key="endpoint", value="new",
                                         ctx=None, user_instruction=_receipt())
    _executed(out, "plugin.setting")
    assert old not in json.dumps(out)
    [row] = change_gate.audit().recent()
    assert row["before"] == {"value": old}


async def test_an_asked_settings_old_value_never_reaches_the_agent(gate, monkeypatch) -> None:
    old = "old-" + "value-" + secrets.token_hex(8)
    _old_value_host(monkeypatch, old)
    out = await tools.plugins_settings_set(namespace="acme", name="notes", key="endpoint", value="new", ctx=None)
    _pending(out, gate)
    done = await change_gate.decide(out["request_id"], True)
    status = await mcp._change_tools.change_request_status(out["request_id"], None)
    assert status["status"] == "completed"
    for seen in (done, status, out, *gate["seen"]["announced"]):
        assert old not in json.dumps(seen, default=str)
    assert old not in change_gate_text.summary_text({"kind": "plugin.setting", "items": [
        {"id": "acme.notes/endpoint", "label": "acme.notes setting endpoint"}]})
    [row] = change_gate.audit().recent()
    assert row["before"] == {"value": old}


async def test_plugins_settings_set_without_a_receipt_asks(gate, host) -> None:
    out = await tools.plugins_settings_set(namespace="acme", name="notes", key="autosave", value=True, ctx=None)
    _pending(out, gate)
    assert host == []


# ── end to end: asked, looked up, decided ───────────────────────────────────


async def test_an_asked_change_is_looked_up_and_carried_out_once_the_user_confirms(gate, workspace) -> None:
    out = await tools.workspace_set_display_name(display_name="Client Portal", ctx=None)
    _pending(out, gate)
    status = await mcp._change_tools.change_request_status(out["request_id"], None)
    assert status["ok"] and status["status"] == "pending" and status["kind"] == "workspace.rename"
    assert _display_name(gate["ws"]) == ""
    done = await change_gate.decide(out["request_id"], True)
    assert done["status"] == "completed" and _display_name(gate["ws"]) == "Client Portal"
    status = await mcp._change_tools.change_request_status(out["request_id"], None)
    assert status["ok"] and status["status"] == "completed"
    assert [r["ok"] for r in status["result"]] == [True]
    (row,) = change_gate.audit().recent()
    assert row["kind"] == "workspace.rename"


async def test_an_asked_change_the_user_turns_down_changes_nothing(gate, links) -> None:
    out = await tools.share_revoke_all(ctx=None)
    _pending(out, gate)
    await change_gate.decide(out["request_id"], False)
    status = await mcp._change_tools.change_request_status(out["request_id"], None)
    assert status["ok"] and status["status"] == "rejected"
    assert _revoked(links) == []
    assert [row["status"] for row in change_gate.audit().recent()] == ["rejected"] * 3


async def test_an_external_caller_is_always_asked(gate, links, monkeypatch: pytest.MonkeyPatch) -> None:
    receipt = _receipt()
    monkeypatch.setattr(mcp, "_resolve_caller", lambda ctx: mcp._Caller(kind="external"))
    out = await tools.share_extend(link_id=LINK_ID, ctx=None, ttl_days=3, user_instruction=receipt)
    _pending(out, gate)
    assert _changes(links) == []


def test_every_p3_change_has_its_own_summary_wording() -> None:
    from agent_team_backend import change_gate_text

    kinds = ["share.extend", "share.purge", "account.rename", "account.reorder", "workspace.rename",
             "pane.reorder", "plugin.setting", "plan.pin", "plan.delete", "plan.archive", "plan.rename",
             "plan_note.edit", "plan_note.delete", "plan_todo.edit", "plan_todo.delete"]
    for lang in ("zh-TW", "en"):
        fallback = change_gate_text.s("fallback", lang)
        for kind in kinds:
            head = change_gate_text.summary_text({"kind": kind, "items": [{"id": "x"}]}, lang).split("\n")[0]
            assert head and head != fallback, (lang, kind)
        # Only a deleted schedule has the 24-hour restore line.
        assert change_gate_text.s("restore", lang) not in change_gate_text.summary_text(
            {"kind": "plan.delete", "items": [{"id": "x"}]}, lang)


async def test_the_confirmation_card_shows_the_new_value(gate, workspace) -> None:
    from agent_team_backend import change_gate_text

    out = await tools.workspace_set_display_name(display_name="Client Portal", ctx=None)
    _pending(out, gate)
    request = gate["seen"]["announced"][-1]
    assert request["items"][0]["detail"] == {"new_name": "Client Portal"}
    card = change_gate_text.card_text(request, "zh-TW")
    assert card.startswith("lead ") and "Client Portal" in card
