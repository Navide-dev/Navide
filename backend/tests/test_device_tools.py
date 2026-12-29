"""T9: the account window's trust actions on other machines, as gated tools."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging, change_gate, change_gate_text, server_link, user_commands, ws_handlers
from agent_team_backend.db import Database
from agent_team_backend.ipc import make_error, make_response
from agent_team_backend.mcp_server import device_tools
from agent_team_backend.mcp_server import auth as plan_mcp_auth
from agent_team_backend.mcp_server import wiring as plan_mcp_wiring


def _ctx(params: dict[str, str]) -> Any:
    return SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(query_params=params)))


PANE = {"pane": "pa", "t": ""}


@pytest.fixture
def env(tmp_path, monkeypatch):
    db = Database(tmp_path / "navide.db")
    agent_messaging._reset_for_test()
    change_gate._reset_for_test()
    user_commands._reset_for_test()
    change_gate._set_audit_for_test(change_gate.ChangeAudit(db))
    agent_messaging.register("pa", "builder", "/ws/alpha", agent_key="claude")
    ran: list[tuple[str, Any]] = []

    async def announce(req: dict) -> None:
        pass

    def handler(name: str):
        async def run(session, msg_id, msg_type, *args) -> None:
            ran.append((name, args))
            await session.send_json(make_response(msg_id, msg_type, {}))
        return run

    for name in ("block_device", "unblock_device", "unpair_device", "defer_device", "rebuild_trust"):
        monkeypatch.setattr(ws_handlers, name, handler(name))
    monkeypatch.setattr(change_gate, "announce_request", announce)
    monkeypatch.setattr(server_link, "device_name", lambda device_id: "Studio Mac" if device_id == "dev-1" else "")
    monkeypatch.setattr(server_link, "local_device_id", lambda: "me")
    PANE["t"] = plan_mcp_wiring.caller_token("pa")
    yield ran
    change_gate._reset_for_test()
    change_gate._set_audit_for_test(None)
    agent_messaging._reset_for_test()
    # The receipts issued for "pa" live 30 minutes: a later test's pane "pa" must not inherit them.
    user_commands._reset_for_test()
    db.close()


@pytest.mark.parametrize("tool, kind, handler", [
    ("devices_block", "device.block", "block_device"),
    ("devices_unblock", "device.unblock", "unblock_device"),
    ("devices_unpair", "device.unpair", "unpair_device"),
    ("devices_defer", "device.defer", "defer_device"),
])
async def test_without_an_instruction_the_user_is_asked_and_allow_runs_the_windows_action(
    env, tool: str, kind: str, handler: str,
) -> None:
    out = await getattr(device_tools, tool)("dev-1", _ctx(PANE))
    assert out["status"] == "pending_confirmation" and env == []
    [rec] = change_gate.requests.pending()
    assert rec.kind == kind
    text = change_gate_text.card_text(rec.public(), "zh-TW")
    assert "Studio Mac" in text and "裝置 ID：dev-1" in text
    await change_gate.decide(out["request_id"], True)
    assert [name for name, _ in env] == [handler]
    assert change_gate.requests.get(out["request_id"]).status == "completed"


async def test_dont_runs_nothing(env) -> None:
    out = await device_tools.devices_unpair("dev-1", _ctx(PANE))
    await change_gate.decide(out["request_id"], False)
    assert env == []


async def test_the_users_own_instruction_runs_it_at_once(env) -> None:
    rid = user_commands.issue("pa", "telegram", "封鎖 Studio Mac",
                              {"channel": "telegram", "account": "default", "sender_id": "1", "chat_id": "1"})
    out = await device_tools.devices_block("dev-1", _ctx(PANE), user_instruction=rid)
    assert out["status"] == "executed" and out["ok"] is True
    [(name, (payload,))] = env
    assert name == "block_device" and payload["deviceId"] == "dev-1" and payload["deviceName"] == "Studio Mac"


async def test_a_refusal_from_the_window_fails_the_request(env, monkeypatch) -> None:
    async def not_locked(session, msg_id, msg_type) -> None:
        await session.send_json(make_error(msg_id, msg_type, "NOT_LOCKED", "the trust record reads fine"))

    monkeypatch.setattr(ws_handlers, "rebuild_trust", not_locked)
    out = await device_tools.devices_rebuild_trust(_ctx(PANE))
    [rec] = change_gate.requests.pending()
    assert rec.kind == "device.rebuild_trust"
    assert "每台裝置都要重新配對" in change_gate_text.card_text(rec.public(), "zh-TW")
    await change_gate.decide(out["request_id"], True)
    assert change_gate.requests.get(out["request_id"]).result[0]["error"] == "the trust record reads fine"


async def test_this_machine_cannot_be_unpaired_and_a_device_is_required(env) -> None:
    assert (await device_tools.devices_unpair("me", _ctx(PANE)))["error_code"] == "forbidden"
    assert (await device_tools.devices_block("  ", _ctx(PANE)))["error_code"] == "bad-request"
    assert change_gate.requests.pending() == []


async def test_only_a_pane_can_ask(env) -> None:
    host = _ctx({"client": "host", "t": plan_mcp_auth.internal_token()})
    assert (await device_tools.devices_block("dev-1", host))["error_code"] == "pane-caller-required"
    assert change_gate.requests.pending() == []


def _said(text: str) -> str:
    return user_commands.issue("pa", "telegram", text,
                               {"channel": "telegram", "account": "default", "sender_id": "1", "chat_id": "1"})


@pytest.mark.parametrize("call", [
    lambda rid: device_tools.devices_unpair("dev-1", _ctx(PANE), user_instruction=rid),
    lambda rid: device_tools.devices_rebuild_trust(_ctx(PANE), user_instruction=rid),
])
async def test_what_cannot_be_undone_is_asked_on_the_card_even_when_the_user_said_so(env, call) -> None:
    out = await call(_said("取消配對 Studio Mac"))
    assert out["status"] == "pending_confirmation" and env == []
    [rec] = change_gate.requests.pending()
    assert "這些做了不能復原。" in change_gate_text.card_text(rec.public(), "zh-TW")
    assert "This can't be undone." in change_gate_text.card_text(rec.public(), "en")


async def test_unblocking_on_the_users_own_instruction_runs_at_once(env) -> None:
    out = await device_tools.devices_unblock("dev-1", _ctx(PANE), user_instruction=_said("解除封鎖 Studio Mac"))
    assert out["status"] == "executed" and [name for name, _ in env] == ["unblock_device"]


async def test_the_tools_say_what_cannot_be_undone_is_always_asked() -> None:
    from agent_team_backend.mcp_server import server as plan_mcp

    described = {tool.name: " ".join((tool.description or "").split()) for tool in await plan_mcp.server.list_tools()}
    for name in ("devices_unpair", "devices_rebuild_trust"):
        assert "always asked on the confirmation card, even with the receipt" in described[name], name
    for name in ("devices_block", "devices_unblock", "devices_defer"):
        assert "always asked" not in described[name], name
    core = " ".join(plan_mcp.CORE_INSTRUCTIONS.split())
    assert "devices_unpair and devices_rebuild_trust cannot be undone, so they always ask on the card" in core


@pytest.mark.parametrize("tool, verb, note", [
    ("devices_block", "已封鎖裝置", "封鎖後，這台裝置的所有要求都會被拒絕，等待中的要求也會清掉。"),
    ("devices_unblock", "已解除封鎖裝置", "解除封鎖不會給它任何權限，它的要求照規則判斷，預設拒絕。"),
    ("devices_defer", "已暫不處理裝置", "這台裝置能使用的範圍不變，只是它下次連線前不會再問你。"),
])
async def test_a_change_run_on_the_users_instruction_tells_the_chat_what_it_did(
    env, monkeypatch, tool: str, verb: str, note: str,
) -> None:
    told: list[str] = []

    async def summary(ref: dict, text: str, items: list) -> None:
        told.append(text)

    monkeypatch.setattr(change_gate, "post_summary_to_chat", summary)
    rid = user_commands.issue("pa", "telegram", "處理 Studio Mac", {"channel": "telegram", "account": "default",
                                                                 "sender_id": "1", "chat_id": "1", "lang": "zh-TW"})
    out = await getattr(device_tools, tool)("dev-1", _ctx(PANE), user_instruction=rid)
    assert out["status"] == "executed", out
    await change_gate.flush_all_summaries()
    [text] = told
    assert text.startswith(verb) and "Studio Mac" in text and text.endswith(note), text
