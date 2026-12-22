"""A change an agent asks for with no instruction of the user's is confirmed in
the user's chat as well as in Navide, whichever area files it (mcp-agent n27):
the settings, plugin, channel and skill requests that go through gate_bridge
included. What would lower this machine's protection is confirmed in Navide
only (n26): turning Guard off, turning off a plugin's declared-hosts-only
network, running a webhook trigger unattended."""

from __future__ import annotations

from typing import Any

import pytest

from agent_team_backend import change_gate, gate_bridge
from agent_team_backend import settings_changes as changes
from agent_team_backend.guard import runtime as guard_runtime
from agent_team_backend.mcp_server import settings_tools as tools
from tests.gate_hooks_support import button, gate_hooks, receipt, where  # noqa: F401 — gate_hooks is a fixture
from tests.test_settings_mcp_tools import RECLAIM, Env, env  # noqa: F401 — env is a fixture

#: The user's own direct chat, which find_user_chat picks for a card no chat asked for.
DM = {"channel": "telegram", "chat_id": "7", "lang": "en-US"}


@pytest.fixture
def user_chat(gate_hooks, monkeypatch):
    async def find(actor: dict[str, Any], prefer: dict[str, Any] | None) -> dict[str, Any]:
        return dict(DM)

    monkeypatch.setattr(change_gate, "find_user_chat", find)
    return gate_hooks


def _actor() -> dict[str, Any]:
    return {"kind": "pane", "pane_id": "p-41", "workspace": "/ws"}


async def test_a_setting_asked_with_no_instruction_is_a_card_in_the_users_chat(env: Env, user_chat) -> None:
    out = await tools.settings_set(RECLAIM, False, "tidy up", None)
    assert out["status"] == "needs-user", out
    await change_gate.cards_sent()
    [(ref, card)] = user_chat["chat"]
    assert ref["chat_id"] == "7" and card["kind"] == "setting.set" and card["unasked"] is True
    pressed = await change_gate.decide_by_button(button(user_chat), presser_is_allowed=True, pressed_in=where(user_chat))
    assert pressed["ok"] is True and pressed["status"] == "completed", pressed
    assert env.ui.get()[RECLAIM] is False
    assert (await tools.settings_request_status(out["approval_id"], None))["status"] == "completed"


async def test_a_setting_turned_down_in_the_chat_is_turned_down_in_navide(env: Env, user_chat) -> None:
    out = await tools.settings_set(RECLAIM, False, "tidy up", None)
    await change_gate.cards_sent()
    pressed = await change_gate.decide_by_button(button(user_chat, "reject"), presser_is_allowed=True,
                                                 pressed_in=where(user_chat))
    assert pressed["ok"] is True, pressed
    assert RECLAIM not in env.ui.get()
    assert (await tools.settings_request_status(out["approval_id"], None))["status"] == "rejected"


@pytest.mark.parametrize("to", [False, True])
async def test_guard_asked_with_no_instruction_never_reaches_a_chat(env: Env, user_chat, to: bool) -> None:
    guard_runtime.store().set_enabled(not to)
    out = await tools.settings_set("guard.enabled", to, "the user asked", None)
    assert out["status"] == "needs-user", out
    await change_gate.cards_sent()
    assert user_chat["chat"] == []


async def test_any_bridged_area_asked_with_no_instruction_sends_its_card(user_chat) -> None:
    """The bridge every older registry goes through (settings, plugins, channels, skills)."""
    approved: list[str] = []

    async def direct(items):
        return [{"id": i["id"], "ok": True} for i in items]

    async def via_area(area_id, items):
        approved.append(area_id)
        return [{"id": i["id"], "ok": True} for i in items]

    async def reject_area(area_id):
        return True

    routed = await gate_bridge.route(_actor(), "plugin.install", "", [{"id": "acme.tool", "label": "Acme"}], "/ws",
                                     "", area="plugins", direct=direct, via_area=via_area, reject_area=reject_area)
    assert routed is not None and routed.answer is None and routed.in_chat
    routed.link("area-1")
    await change_gate.cards_sent()
    pressed = await change_gate.decide_by_button(button(user_chat), presser_is_allowed=True, pressed_in=where(user_chat))
    assert pressed["ok"] is True and approved == ["area-1"], pressed


@pytest.mark.parametrize("kind", ["plugin.network_off", "webhook.unattended_on"])
async def test_what_lowers_protection_is_confirmed_in_navide_only(user_chat, kind: str) -> None:
    applied: list[Any] = []

    async def apply(items):
        applied.extend(items)
        return [{"id": i["id"], "ok": True} for i in items]

    out = await change_gate.run(_actor(), kind, "x", [{"id": "t1", "label": "thing"}], "/ws", "", apply)
    assert out["status"] == "pending_confirmation" and applied == [], out
    await change_gate.cards_sent()
    assert user_chat["chat"] == [] and [r["kind"] for r in user_chat["announced"]] == [kind]


def test_the_window_only_kinds_are_the_ones_that_lower_protection() -> None:
    # Besides those, a plugin's confirmation for actions on this computer.
    assert change_gate.WINDOW_ONLY_KINDS == frozenset({"plugin.network_off", "webhook.unattended_on",
                                                       "plugin.action_confirm"})


async def test_a_plugins_action_confirmation_never_reaches_a_chat(user_chat) -> None:
    async def apply(items):
        return [{"id": i["id"], "ok": True} for i in items]

    out = await change_gate.run(_actor(), "plugin.action_confirm", "x", [{"id": "t1", "label": "Click Save"}],
                                "/ws", "", apply)
    assert out["status"] == "pending_confirmation", out
    await change_gate.cards_sent()
    assert user_chat["chat"] == [] and [r["kind"] for r in user_chat["announced"]] == ["plugin.action_confirm"]


async def test_a_plugins_action_confirmation_is_left_out_of_a_resend(user_chat) -> None:
    async def apply(items):
        return [{"id": i["id"], "ok": True} for i in items]

    for kind in ("plugin.action_confirm", "plugin.network_on"):
        await change_gate.run(_actor(), kind, "x", [{"id": "t1", "label": "thing"}], "/ws", "", apply)
    await change_gate.cards_sent()
    user_chat["chat"].clear()
    assert await change_gate.resend_all_to(dict(DM)) == 1
    await change_gate.cards_sent()
    assert [card["kind"] for _, card in user_chat["chat"]] == ["plugin.network_on"]


@pytest.mark.parametrize("kind", ["plugin.network_on", "webhook.attended"])
async def test_raising_protection_back_still_reaches_the_chat(user_chat, kind: str) -> None:
    async def apply(items):
        return [{"id": i["id"], "ok": True} for i in items]

    await change_gate.run(_actor(), kind, "x", [{"id": "t1", "label": "thing"}], "/ws", "", apply)
    await change_gate.cards_sent()
    assert [ref["chat_id"] for ref, _ in user_chat["chat"]] == ["7"]


async def test_pending_in_a_direct_chat_leaves_out_what_lowers_protection(user_chat) -> None:
    async def apply(items):
        return [{"id": i["id"], "ok": True} for i in items]

    for kind in ("plugin.network_off", "plugin.network_on"):
        await change_gate.run(_actor(), kind, "x", [{"id": "t1", "label": "thing"}], "/ws", "", apply)
    await change_gate.cards_sent()
    user_chat["chat"].clear()
    assert await change_gate.resend_all_to(dict(DM)) == 1
    await change_gate.cards_sent()
    assert [card["kind"] for _, card in user_chat["chat"]] == ["plugin.network_on"]


@pytest.mark.parametrize("kind", ["plugin.network_off", "webhook.unattended_on"])
@pytest.mark.parametrize("source", ["telegram", "discord", "slack"])
async def test_what_lowers_protection_is_refused_for_an_instruction_from_a_chat(user_chat, kind: str,
                                                                                source: str) -> None:
    """As switching Guard off: a chat's instruction cannot do it, and no card is filed."""
    applied: list[Any] = []

    async def apply(items):
        applied.extend(items)
        return [{"id": i["id"], "ok": True} for i in items]

    out = await change_gate.run(_actor(), kind, "x", [{"id": "t1", "label": "thing"}], "/ws",
                                receipt("p-41", source), apply)
    assert out["ok"] is False and out["code"] == "CHANGE_REFUSED" and applied == [], out
    await change_gate.cards_sent()
    assert user_chat["chat"] == [] and user_chat["announced"] == []


@pytest.mark.parametrize("kind", ["plugin.network_off", "webhook.unattended_on"])
async def test_what_lowers_protection_runs_on_an_instruction_typed_here(user_chat, kind: str) -> None:
    applied: list[Any] = []

    async def apply(items):
        applied.extend(items)
        return [{"id": i["id"], "ok": True} for i in items]

    out = await change_gate.run(_actor(), kind, "x", [{"id": "t1", "label": "thing"}], "/ws",
                                receipt("p-41", "local"), apply)
    assert out["ok"] is True and out["status"] == "executed" and [i["id"] for i in applied] == ["t1"], out


@pytest.mark.parametrize("kind", ["plugin.network_on", "webhook.attended"])
async def test_raising_protection_back_still_runs_on_a_chats_instruction(user_chat, kind: str) -> None:
    applied: list[Any] = []

    async def apply(items):
        applied.extend(items)
        return [{"id": i["id"], "ok": True} for i in items]

    out = await change_gate.run(_actor(), kind, "x", [{"id": "t1", "label": "thing"}], "/ws",
                                receipt("p-41", "telegram"), apply)
    assert out["ok"] is True and out["status"] == "executed" and applied, out


async def test_the_command_check_is_never_switched_from_a_chat(env: Env, user_chat) -> None:
    guard_runtime.store().set_commands_enabled(True)
    out = await tools.settings_set("guard.commands_enabled", False, "the user asked", None,
                                   user_instruction=receipt("p-41"))
    assert out["ok"] is False and out["error_code"] == "not-from-a-chat", out
    assert guard_runtime.store().commands_enabled() is True


@pytest.mark.parametrize("key", ["guard.enabled", "guard.commands_enabled"])
async def test_a_guard_switch_asked_from_another_workspace_never_reaches_a_chat(env: Env, user_chat, tmp_path,
                                                                                key: str) -> None:
    """A local instruction relayed from another workspace files the Guard switch as a request
    (the change reaches outside that workspace). Its card stays the main window's: /pending in
    the user's direct chat does not send it there."""
    from agent_team_backend import user_commands
    from tests.gate_hooks_support import move_pane

    guard_runtime.store().set_enabled(True)
    guard_runtime.store().set_commands_enabled(True)
    move_pane("p-9", "other", tmp_path / "other-ws")
    relayed = user_commands.relay(receipt("p-9", "local"), "p-9", "p-41")
    out = await tools.settings_set(key, False, "the user asked", None, user_instruction=relayed.receipt_id)
    assert out["status"] == "needs-user", out
    await change_gate.cards_sent()
    assert user_chat["chat"] == []
    assert await change_gate.resend_all_to(dict(DM)) == 0
    await change_gate.cards_sent()
    assert user_chat["chat"] == []
    assert guard_runtime.store().enabled() is True and guard_runtime.store().commands_enabled() is True
