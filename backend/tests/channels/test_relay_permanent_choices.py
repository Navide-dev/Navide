"""The CLI's own "don't ask again" rows on the chat card: offered and pressed in
a private chat only, each named for what it lets through; a group chat keeps
offering plain allow / deny and refuses them."""

from __future__ import annotations

import pytest

from agent_team_backend.channels import manager as mgr_mod
from agent_team_backend.channels import relay
from agent_team_backend.channels.base import Location

from .test_manager import Env, _until, env, fast_timers  # noqa: F401
from .test_relay_dm_approval import _card, _dm_press, _dm_request, dm, guard_store  # noqa: F401
from .test_relay_guard import NORMAL, _request

CLAUDE_MENU = ["Yes", "Yes, and don't ask again this session", "No, and tell Claude what to do differently (esc)"]


@pytest.mark.parametrize(("option", "label"), [
    ("Yes, and don't ask again this session", "這次工作階段不再問"),
    ("Yes, and don't ask again for npm run build commands in this project", "這個專案不再問這類指令"),
    ("Yes, allow all edits during this session (shift+tab)", "這次工作階段允許所有編輯"),
    ("Yes, and switch to auto mode", "切換成自動模式"),
    ("Yes, and don't ask again for this command in this session", "這次工作階段不再問"),
    ("Yes, always", "永遠允許：Yes, always"),
    # A quoted command cannot make a row read narrower than the CLI's wording says.
    ("Yes, and don't ask again for echo this session commands in this project", "這個專案不再問這類指令"),
    ("Yes, and don't ask again for rm this session forever", "永遠允許：Yes, and don't ask again for rm this session forever"),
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
    # The CLI's other rows sit behind "More options", with the same callbacks.
    assert dm.tg.buttons[_card(dm, rid)] == [
        ("允許執行（只這次）", f"nv1:{rid}:y"), ("不要執行", f"nv1:{rid}:n"), ("更多選項 ▾", f"nv1:{rid}:more")]
    assert relay.more_buttons(dm.m.relay.get(rid), "zh-TW") == [
        ("這次工作階段不再問", f"nv1:{rid}:2"), ("‹ 返回", f"nv1:{rid}:back")]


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
    assert dm.tg.buttons[_card(dm, rid)] == [("允許執行（只這次）", f"nv1:{rid}:y"), ("不要執行", f"nv1:{rid}:n")]


async def test_private_chat_offers_grok_folder_trust(dm: Env) -> None:
    rid = await _dm_menu_request(dm, [], agent="grok")
    assert dm.tg.buttons[_card(dm, rid)] == [
        ("信任這個資料夾（之後不再問）", f"nv1:{rid}:y"), ("拒絕", f"nv1:{rid}:n")]
    await _dm_press(dm, f"nv1:{rid}:y")
    assert dm.fake.answers == [("pane-1", {"kind": "permission", "choice": "allow", "permanent": True})]


async def test_group_chat_never_offers_or_presses_them(env: Env) -> None:
    """Pressed by name in a group, a row that lasts goes to a private chat to be
    confirmed (here there is none yet, so it says to write to the bot first)."""
    env.fake.awaiting_extra = {"options": CLAUDE_MENU, "agent": "claude"}
    rid = await _request(env, NORMAL)
    assert [label for label, _ in env.tg.buttons[_card(env, rid)]] == ["允許", "拒絕"]
    await env.inbound(f"2 {rid}")
    assert env.fake.answers == []
    assert env.tg.texts()[-1] == mgr_mod.notices.text("zh-TW", "relay_dm_first")


async def test_group_chat_sends_grok_folder_trust_to_a_private_chat(env: Env) -> None:
    env.fake.awaiting_extra = {"agent": "grok"}
    rid = await _request(env, NORMAL)
    assert [label for label, _ in env.tg.buttons[_card(env, rid)]] == ["到私訊確認", "拒絕"]


def test_an_agent_answer_still_refuses_permanent_rows() -> None:
    request = relay.RelayRequest(id="", pane_id="p", kind="permission", options=CLAUDE_MENU,
                                 loc=Location("mcp", "", ""), agent_key="claude")
    assert relay.refuses_permanent(request, "2")


# --- the CLI's own scope for each row (awaitingOptionScopes) ----------------------

PI_TRUST = ["Trust", "Trust parent folder (/work)", "Trust (this session only)", "Do not trust",
            "Do not trust (this session only)"]
PI_SCOPES = ["permanent", "permanent", "once", "once", "once"]


def _pi(scopes, *, direct: bool = False) -> relay.RelayRequest:
    return relay.RelayRequest(id="ab12", pane_id="p", kind="question", options=PI_TRUST,
                              loc=Location("telegram", "default", "7"), agent_key="pi", direct=direct,
                              scopes=relay.option_scopes(scopes, PI_TRUST))


def test_option_scopes_line_up_with_the_options_or_count_for_none() -> None:
    assert relay.option_scopes(PI_SCOPES, PI_TRUST) == PI_SCOPES
    assert relay.option_scopes(["permanent"], PI_TRUST) == []
    assert relay.option_scopes("permanent", PI_TRUST) == []
    assert relay.option_scopes(["always", None, "once", 3, "permanent"], PI_TRUST) == [None, None, "once", None, "permanent"]


def test_a_row_marked_once_still_lasts_when_its_wording_says_so() -> None:
    # Either the CLI's mark or the row's own words saying it lasts is enough.
    request = _pi(PI_SCOPES)
    assert relay.permanent_row(request, 3) and relay.refuses_permanent(request, "3")
    assert not relay.permanent_row(request, 4) and not relay.refuses_permanent(request, "4")


def test_a_row_marked_permanent_is_permanent_whatever_it_says() -> None:
    request = _pi(PI_SCOPES)
    assert relay.permanent_row(request, 1) and relay.permanent_row(request, 2)
    assert relay.refuses_permanent(request, "1")


def test_a_row_without_a_scope_goes_by_its_wording() -> None:
    request = _pi(None)
    assert relay.permanent_row(request, 3)  # "this session" reads as permanent
    assert not relay.permanent_row(request, 1)


def test_a_group_chat_is_offered_only_the_rows_that_last_once() -> None:
    assert [i for i, _ in relay._offered(_pi(PI_SCOPES))] == [4]
    assert [i for i, _ in relay._offered(_pi(PI_SCOPES, direct=True))] == [1, 2, 3, 4, 5]


def test_a_permanent_row_no_template_fits_names_itself() -> None:
    assert relay.scope_label("Trust parent folder (/work)", "zh-TW") == "永遠允許：Trust parent folder (/work)"
    assert relay.scope_label("Trust parent folder (/work)", "en-US") == "Always allow: Trust parent folder (/work)"
    assert relay.scope_label("Trust\u202e (x)", "zh-TW") == "永遠允許：Trust (x)"


def test_scope_rows_exist_in_every_language() -> None:
    for lang in relay.STRINGS:
        assert "Trust" in relay.scope_label("Trust", lang)


async def test_the_card_reads_the_scopes_the_window_reports(dm: Env) -> None:
    dm.fake.prompt = "Trust this folder?"
    dm.fake.kind = "question"
    dm.fake.options = ["Yes", "Yes, keep going", "No"]
    dm.fake.awaiting_extra = {"option_scopes": ["once", "permanent", "once"]}
    await dm.inbound("go", chat="7", thread="", direct=True)
    dm.fake.verdicts["k1"] = {"status": "delivered"}
    dm.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "awaiting"}
    await _until(lambda: dm.m.relay._by_id)
    (request,) = dm.m.relay._by_id.values()
    assert request.scopes == ["once", "permanent", "once"]
    assert relay.permanent_row(request, 2)


def test_a_first_row_that_lasts_is_named_for_its_scope_in_a_private_chat() -> None:
    request = relay.RelayRequest(id="ab12", pane_id="p", kind="permission", options=["Yes", "No"],
                                 loc=Location("telegram", "default", "7"), agent_key="claude", direct=True,
                                 scopes=["permanent", "once"])
    assert relay.buttons_for(request, "zh-TW")[0] == ("永遠允許：Yes", "nv1:ab12:y")


# --- only a sender who counts as the user in person (counts_as_user) ---------------


async def _imessage_request(env: Env, extra: dict | None = None):
    """pane-1 bound to an iMessage private chat with a number on its list, and a
    "don't ask again" menu relayed there."""
    import time

    from .test_manager import _relay_id, _relay_posted

    assert (await env.m.configure("imessage", {}, {"token": "tok-I"}))["ok"]
    im = env.adapters["imessage"]
    sms = "+1555" + "0100"
    env.store.add_allow("imessage", sms, "carol", 1)
    env.store.unbind("pane-1")
    env.store.bind("pane-1", Location("imessage", "default", sms, ""), verbosity="full")
    env.store.remember_chat("imessage", mgr_mod._bot_key(im), sms, "carol", "direct", False, int(time.time()))
    env.fake.prompt = NORMAL
    env.fake.kind = "permission"
    env.fake.options = []
    env.fake.awaiting_extra = extra or {"options": CLAUDE_MENU, "agent": "claude"}
    await env.inbound("go", platform="imessage", sender=sms, chat=sms, thread="", direct=True)
    env.fake.verdicts["k1"] = {"status": "delivered"}
    env.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "awaiting"}
    await _until(lambda: env.m.relay._by_id)
    rid = _relay_id(env)
    await _until(lambda: any(rid in t for t in im.texts()) and _relay_posted(env))
    return im, sms, rid


async def test_an_imessage_private_chat_never_presses_them(env: Env) -> None:
    """iMessage takes SMS too, whose sender number can be forged: a sender on its
    list is not the user in person (counts_as_user), so no "don't ask again"."""
    im, sms, rid = await _imessage_request(env)
    await env.inbound(f"2 {rid}", platform="imessage", sender=sms, chat=sms, thread="", direct=True)
    assert env.fake.answers == []
    assert im.texts()[-1] == mgr_mod.MSG_RELAY_PERMANENT


async def test_an_imessage_card_does_not_list_them(env: Env) -> None:
    im, _sms, rid = await _imessage_request(env)
    card = next(t for t in im.texts() if rid in t)
    assert [label for label, _ in im.buttons.get(card, [])] in ([], ["允許", "拒絕"])
    assert "這次工作階段不再問" not in card


@pytest.mark.parametrize("lang", sorted(mgr_mod.notices.STRINGS))
def test_the_refusal_says_where_to_press_not_to_go_to_the_computer(lang) -> None:
    said = mgr_mod.notices.text(lang, "relay_permanent")
    for word in ("電腦", "电脑", "computer", "Computer", "コンピューター", "컴퓨터", "ordenador", "ordinateur",
                 "computador", "компьютер", "máy tính"):
        assert word not in said
