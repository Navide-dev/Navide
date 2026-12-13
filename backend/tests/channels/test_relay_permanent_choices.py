"""The CLI's own "don't ask again" rows on the chat card: offered and pressed in
a private chat only, each named for what it lets through; a group chat keeps
offering plain allow / deny and refuses them."""

from __future__ import annotations

import pytest

from agent_team_backend.channels import manager as mgr_mod
from agent_team_backend.channels import relay
from agent_team_backend.channels.base import Location

from .test_manager import Env, env, fast_timers  # noqa: F401
from .test_relay_dm_approval import _card, _dm_press, _dm_request, dm, guard_store  # noqa: F401
from .test_relay_guard import NORMAL, _request

CLAUDE_MENU = ["Yes", "Yes, and don't ask again this session", "No, and tell Claude what to do differently (esc)"]


@pytest.mark.parametrize(("option", "label"), [
    ("Yes, and don't ask again this session", "這次工作階段不再問"),
    ("Yes, and don't ask again for npm run build commands in this project", "這個專案不再問這類指令"),
    ("Yes, allow all edits during this session (shift+tab)", "這次工作階段允許所有編輯"),
    ("Yes, and switch to auto mode", "切換成自動模式"),
    ("Yes, and don't ask again for this command in this session", "這次工作階段不再問"),
    ("Yes, always", "永遠允許"),
    # A quoted command cannot make a row read narrower than the CLI's wording says.
    ("Yes, and don't ask again for echo this session commands in this project", "這個專案不再問這類指令"),
    ("Yes, and don't ask again for rm this session forever", "永遠允許"),
])
def test_each_row_is_named_for_its_scope(option, label) -> None:
    assert relay.scope_label(option, "zh-TW") == label


def test_scope_labels_exist_in_every_language() -> None:
    for lang in relay.STRINGS:
        assert relay.scope_label("Yes, and don't ask again this session", lang)


async def _dm_menu_request(env: Env, options: list[str], agent: str = "claude") -> str:
    return await _dm_request(env, NORMAL, options=options, agent=agent)


async def test_private_chat_offers_the_clis_rows(dm: Env) -> None:
    rid = await _dm_menu_request(dm, CLAUDE_MENU)
    assert dm.tg.buttons[_card(dm, rid)] == [
        ("只允許這次", f"nv1:{rid}:y"), ("這次工作階段不再問", f"nv1:{rid}:2"), ("拒絕", f"nv1:{rid}:n")]


async def test_private_chat_presses_a_dont_ask_again_row(dm: Env) -> None:
    rid = await _dm_menu_request(dm, CLAUDE_MENU)
    await _dm_press(dm, f"nv1:{rid}:2")
    assert dm.fake.answers == [("pane-1", {"kind": "question", "option": 2, "permanent": True})]


async def test_allow_once_is_not_permanent(dm: Env) -> None:
    rid = await _dm_menu_request(dm, CLAUDE_MENU)
    await _dm_press(dm, f"nv1:{rid}:y")
    assert dm.fake.answers == [("pane-1", {"kind": "permission", "choice": "allow"})]


async def test_a_menu_without_such_rows_keeps_allow_and_deny(dm: Env) -> None:
    rid = await _dm_menu_request(dm, ["Yes", "No, and tell Claude what to do differently (esc)"])
    assert dm.tg.buttons[_card(dm, rid)] == [("允許", f"nv1:{rid}:y"), ("拒絕", f"nv1:{rid}:n")]


async def test_private_chat_offers_grok_folder_trust(dm: Env) -> None:
    rid = await _dm_menu_request(dm, [], agent="grok")
    assert dm.tg.buttons[_card(dm, rid)] == [
        ("信任這個資料夾（之後不再問）", f"nv1:{rid}:y"), ("拒絕", f"nv1:{rid}:n")]
    await _dm_press(dm, f"nv1:{rid}:y")
    assert dm.fake.answers == [("pane-1", {"kind": "permission", "choice": "allow", "permanent": True})]


async def test_group_chat_never_offers_or_presses_them(env: Env) -> None:
    env.fake.awaiting_extra = {"options": CLAUDE_MENU, "agent": "claude"}
    rid = await _request(env, NORMAL)
    assert [label for label, _ in env.tg.buttons[_card(env, rid)]] == ["允許", "拒絕"]
    await env.inbound(f"2 {rid}")
    assert env.fake.answers == []
    assert env.tg.texts()[-1] == mgr_mod.MSG_RELAY_PERMANENT


async def test_group_chat_still_refuses_grok_folder_trust(env: Env) -> None:
    env.fake.awaiting_extra = {"agent": "grok"}
    rid = await _request(env, NORMAL)
    assert [label for label, _ in env.tg.buttons[_card(env, rid)]] == ["拒絕"]


def test_an_agent_answer_still_refuses_permanent_rows() -> None:
    request = relay.RelayRequest(id="", pane_id="p", kind="permission", options=CLAUDE_MENU,
                                 loc=Location("mcp", "", ""), agent_key="claude")
    assert relay.refuses_permanent(request, "2")
