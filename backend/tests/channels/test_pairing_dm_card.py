"""Master list #3: letting a person in is a card only the user presses.

Someone writing to a bot (or redeeming a link code) files a pairing card that
names them by name and @username, never their id; the card goes to the user's
direct messages only, no instruction of the user's runs it, and pressing it
lets the person in (or, turned down, leaves them out).
"""

from __future__ import annotations

import dataclasses
import time

import pytest

from agent_team_backend import change_gate, change_gate_text
from agent_team_backend.channels.base import InboundMessage
from agent_team_backend.mcp_server import channel_tools

from tests.gate_hooks_support import button, gate_hooks, receipt  # noqa: F401 — gate_hooks is a fixture

from .test_manager import Env, env, fast_timers  # noqa: F401 — fixtures shared with the manager suite
from .test_mcp_channel_tools import acting, live  # noqa: F401 — fixtures


def _stranger(text: str = "hi") -> InboundMessage:
    return InboundMessage(
        platform="telegram", account="default", chat_id="70417", thread_id="", sender_id="70417",
        sender_name="ann_l", text=text, message_id=f"m{time.monotonic_ns()}", is_direct=True, ts=time.time(),
        sender_username="ann_l", sender_display="Ann Lee",
    )


async def test_a_strangers_message_files_a_card_that_names_them(env: Env) -> None:  # noqa: F811
    asked: list[dict] = []

    async def pairing_card(info: dict) -> None:
        asked.append(info)

    env.m._seams = dataclasses.replace(env.m._seams, pairing_card=pairing_card)
    await env.m.handle_inbound(_stranger())
    await env.m.wait_idle()
    [info] = asked
    assert info["label"] == "Ann Lee @ann_l" and "70417" not in info["label"]
    assert info["code"] == env.store.list_pairing("telegram")[0].code
    # Writing again asks nothing new: the same request is still waiting.
    await env.m.handle_inbound(_stranger("again"))
    await env.m.wait_idle()
    assert len(asked) == 1


def test_letting_someone_in_is_pressed_in_direct_messages_only() -> None:
    assert "pairing.approve" in change_gate.DM_ONLY_KINDS
    assert "pairing.approve" in change_gate.BUTTON_ONLY_KINDS


async def test_pressing_execute_lets_them_in(acting, gate_hooks) -> None:  # noqa: F811
    env, _, _ = acting
    req = env.m.gate.request_pairing("telegram", "70417", "ann_l", "70417", username="ann_l", display="Ann Lee").request
    out = await channel_tools.file_pairing_card({"platform": "telegram", "account": "default", "code": req.code,
                                                 "label": env.m.gate.label(req), "chat_id": "70417"})
    assert out["status"] == "pending_confirmation", out
    [card] = gate_hooks["announced"]
    assert change_gate_text.card_text(card, "zh-TW").split("\n")[0] == "Ann Lee @ann_l 想透過機器人下指令，要執行嗎？"
    assert not env.m.gate.is_allowed("telegram", "70417", "default")
    await change_gate.decide(out["request_id"], True)
    assert env.m.gate.is_allowed("telegram", "70417", "default")


async def test_turning_it_down_leaves_them_out(acting, gate_hooks) -> None:  # noqa: F811
    env, _, _ = acting
    req = env.m.gate.request_pairing("telegram", "70417", "ann_l", "70417").request
    out = await channel_tools.file_pairing_card({"platform": "telegram", "account": "default", "code": req.code,
                                                 "label": "ann_l", "chat_id": "70417"})
    await change_gate.decide(out["request_id"], False)
    assert not env.m.gate.is_allowed("telegram", "70417", "default")
    assert env.store.list_pairing("telegram") == []


async def test_an_instruction_of_the_users_never_lets_anyone_in(acting, gate_hooks) -> None:  # noqa: F811
    env, _, _ = acting
    req = env.m.gate.request_pairing("telegram", "70417", "ann_l", "70417").request
    actor = {"kind": "pane", "pane_id": "p-41", "pane_name": "lead", "workspace": ""}
    decision = await change_gate.authorize(actor, "pairing.approve", "let ann_l in",
                                           [{"id": f"telegram/default/{req.code}", "label": "ann_l"}],
                                           user_instruction=receipt("p-41"))
    assert decision.decision == "request"
    assert not env.m.gate.is_allowed("telegram", "70417", "default")


async def test_an_agent_asking_again_gets_the_card_already_waiting(acting, gate_hooks) -> None:  # noqa: F811
    env, _, _ = acting
    req = env.m.gate.request_pairing("telegram", "70417", "ann_l", "70417").request
    first = await channel_tools.file_pairing_card({"platform": "telegram", "account": "default", "code": req.code,
                                                   "label": "ann_l", "chat_id": "70417"})
    again = await channel_tools.channels_pairing_approve_request("telegram", req.code, None)
    assert again["request_id"] == first["request_id"]
    assert len({r["request_id"] for r in gate_hooks["announced"]}) == 1


async def test_a_card_that_also_binds_names_the_pane_and_who_asked(acting, gate_hooks) -> None:  # noqa: F811
    env, _, _ = acting
    req = env.m.gate.request_pairing("telegram", "70417", "ann_l", "70417").request
    first = await channel_tools.file_pairing_card({"platform": "telegram", "account": "default", "code": req.code,
                                                   "label": "ann_l", "chat_id": "70417"})
    out = await channel_tools.channels_pairing_approve_request("telegram", req.code, None, bind_pane="dev")
    assert out["request_id"] != first["request_id"]
    cards = {}
    for request in gate_hooks["announced"]:
        cards[request["request_id"]] = request
    # The first card stops working; it let nobody in and the request still waits.
    assert cards[first["request_id"]]["status"] == "superseded"
    assert env.store.list_pairing("telegram") != []
    lines = change_gate_text.card_text(cards[out["request_id"]], "zh-TW").split("\n")
    assert "  允許後也會把對方的聊天室綁到分格「dev」（lead 的請求）" in lines, lines


async def test_an_instruction_never_binds_a_group_or_a_new_chat_even_for_an_own_pane(acting, gate_hooks) -> None:  # noqa: F811
    env, _, _ = acting
    await env.m.unbind("pane-1")
    env.store.remove_allow("telegram", "7", "default")
    for chat_id in ("7", "-100"):
        out = await channel_tools.channels_bind("telegram", chat_id, None, pane_id="p-42",
                                                user_instruction=receipt("p-41"))
        assert out.get("status") != "executed", out
    assert [b for b in env.store.bindings() if b.pane_id == "p-42"] == []
    assert sorted(r.kind for r in change_gate.requests.pending()) == ["channel.bind_group", "channel.bind_new_chat"]


# ── behaviour through the agent's tool, the same on the code before this change ──


def _waiting_to_let_in() -> list:
    """Every confirmation still waiting to let someone in, whichever registry holds it."""
    from agent_team_backend.channels import agent_requests

    return ([r for r in change_gate.requests.pending() if r.kind == "pairing.approve"]
            + [r for r in agent_requests.registry.pending() if r["kind"] == "pairing-approve"])


async def test_an_agents_pairing_request_is_a_card_the_user_presses_in_a_chat(acting, gate_hooks) -> None:  # noqa: F811
    env, _, _ = acting
    req = env.m.gate.request_pairing("telegram", "70417", "ann_l", "70417").request
    out = await channel_tools.channels_pairing_approve_request("telegram", req.code, None)
    assert out.get("status") == "pending_confirmation", out
    [card] = _waiting_to_let_in()
    assert card.kind == "pairing.approve" and card.public()["button_only"] is True
    assert not env.m.gate.is_allowed("telegram", "70417", "default")


async def test_a_pairing_card_goes_to_a_direct_chat_never_to_a_group(acting, gate_hooks) -> None:  # noqa: F811
    env, _, _ = acting
    change_gate.find_user_chat = env.m.find_change_chat
    await env.m.unbind("pane-1")
    assert (await env.m.bind("p-41", "lead", "telegram", "existing", "-100", ""))["ok"] is True
    assert (await env.m.bind("p-42", "dev", "telegram", "existing", "7", ""))["ok"] is True
    req = env.m.gate.request_pairing("telegram", "70417", "ann_l", "70417").request
    await channel_tools.channels_pairing_approve_request("telegram", req.code, None)
    if hasattr(change_gate, "cards_sent"):  # the code before this change had no background send
        await change_gate.cards_sent()
    assert gate_hooks["chat"], "the card reached no chat"
    assert [ref["chat_id"] for ref, _ in gate_hooks["chat"]] == ["7"]


async def test_asking_again_with_a_pane_leaves_one_card_to_press(acting, gate_hooks) -> None:  # noqa: F811
    env, _, _ = acting
    req = env.m.gate.request_pairing("telegram", "70417", "ann_l", "70417").request
    await channel_tools.channels_pairing_approve_request("telegram", req.code, None)
    await channel_tools.channels_pairing_approve_request("telegram", req.code, None, bind_pane="dev")
    assert len(_waiting_to_let_in()) == 1


async def test_a_name_with_a_direction_override_reaches_the_card_cleaned(acting, gate_hooks) -> None:  # noqa: F811
    env, _, _ = acting
    req = env.m.gate.request_pairing("telegram", "70417", "ann_l", "70417", username="ann_l",
                                     display="Ann‮eeL​" + "x" * 200).request
    await channel_tools.channels_pairing_approve_request("telegram", req.code, None)
    [card] = gate_hooks["announced"]
    for lang in ("zh-TW", "en"):
        text = change_gate_text.card_text(card, lang)
        assert "‮" not in text and "​" not in text, text
        assert "x" * 100 not in text  # cut to a name's length
    assert "‮" not in card["summary"] and "‮" not in card["requester"]["pane_name"]


#: Words that send a reader to a place the card may not be (card, the user's DMs,
#: Settings, one platform), in each language. A pairing notice is read by the person
#: asking to come in, and the card may only be in the Navide window.
_PLACE_WORDS = {
    "zh-TW": ("卡片", "私訊裡", "私訊的", "上核准"), "zh-CN": ("卡片", "私信里", "私信的", "上批准"),
    "en-US": ("card", "direct messages"), "ja-JP": ("カード",), "ko-KR": ("카드",), "es-ES": ("tarjeta",),
    "fr-FR": ("carte",), "de-DE": ("Karte",), "pt-BR": ("cartão",), "ru-RU": ("карточк",), "vi-VN": ("thẻ",),
}


def test_a_pairing_notice_says_it_was_sent_for_approval_not_where_to_press() -> None:
    from agent_team_backend.channels import notices

    for lang, words in _PLACE_WORDS.items():
        for key in ("approve_code", "approve_send_first", "link_pending", "pairing_needed"):
            line = notices.text(lang, key, code="ABCD-EFGH")
            for word in (*words, "Telegram", "Settings", "Navide"):
                assert word not in line, (lang, key, word, line)
            if lang.startswith("zh"):
                assert "在 " not in line, (lang, key, line)  # no space left where a platform name was


@pytest.mark.parametrize("approved", [True, False], ids=["approved", "rejected"])
async def test_deciding_in_settings_closes_the_card(acting, gate_hooks, approved: bool) -> None:  # noqa: F811
    env, _, _ = acting
    if hasattr(channel_tools, "pairing_decided"):  # wired by channels.setup in the app
        env.m._seams = dataclasses.replace(env.m._seams, pairing_decided=channel_tools.pairing_decided)
    req = env.m.gate.request_pairing("telegram", "70417", "ann_l", "70417").request
    out = await channel_tools.channels_pairing_approve_request("telegram", req.code, None)
    if approved:
        await env.m.pairing_approve("telegram", req.code)
    else:
        await env.m.pairing_reject("telegram", req.code)
    # Its buttons stop working, and a later ask files a new card rather than this one.
    assert change_gate.requests.get(out["request_id"]).status == ("completed" if approved else "rejected")
    assert ("telegram", req.code) not in channel_tools._PAIRING_CARDS
    assert env.m.gate.is_allowed("telegram", "70417", "default") is approved


async def test_someone_already_let_in_may_press_their_own_pairing_card(acting, gate_hooks) -> None:  # noqa: F811
    """The commander's call (no owner tiers, permissions decide): someone on the main
    bot's allowed list who asks another bot to let them in gets the card in their own
    direct chat, and their own press counts."""
    env, _, _ = acting
    change_gate.find_user_chat = env.m.find_change_chat
    await env.m.unbind("pane-1")
    assert (await env.m.bind("p-41", "lead", "telegram", "existing", "7", ""))["ok"] is True
    assert env.m.gate.is_allowed("telegram", "7", "default")
    req = env.m.gate.request_pairing("telegram", "7", "alice", "7", account="bot-x").request
    out = await channel_tools.file_pairing_card({"platform": "telegram", "account": "bot-x", "code": req.code,
                                                 "label": "alice", "chat_id": "7"})
    await change_gate.cards_sent()
    ref = gate_hooks["chat"][-1][0]
    assert (ref["account"], ref["chat_id"]) == ("default", "7")
    pressed = await change_gate.decide_by_button(button(gate_hooks), presser_is_allowed=True, pressed_in=ref)
    assert pressed["ok"] is True, pressed
    assert change_gate.requests.get(out["request_id"]).status == "completed"
    assert env.m.gate.is_allowed("telegram", "7", "bot-x")
