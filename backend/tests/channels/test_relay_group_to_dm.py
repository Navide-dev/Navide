"""A prompt a group chat may not allow (Guard grades it high or critical, or
cannot screen it) is confirmed in a private chat: the group card offers to send
it there, and whoever presses gets the card in their own private chat with the
bot. Nothing tells the user to go back to the computer."""

from __future__ import annotations

import time

import pytest

from agent_team_backend.channels import manager as mgr_mod
from agent_team_backend.channels import notices, relay
from agent_team_backend.channels.base import InboundMessage, Location
from agent_team_backend.db import Database
from agent_team_backend.guard import runtime
from agent_team_backend.guard.store import GuardStore

from .test_manager import NO_BUTTONS, Env, env, fast_timers  # noqa: F401
from .test_relay_dm_approval import _dm_press
from .test_relay_guard import CRITICAL, HIGH, NORMAL, _press, _request
from .test_relay_permanent_choices import _imessage_request


@pytest.fixture(autouse=True)
def guard_store(tmp_path):
    store = GuardStore(Database(tmp_path / "guard.db"))
    runtime.set_store_for_test(store)
    yield store
    runtime.set_store_for_test(None)


@pytest.fixture
def named(env: Env) -> Env:
    """The group and the pane have names, and alice has a private chat with the bot."""
    env.m._seams.pane_directory = lambda: [{"pane_id": "pane-1", "name": "後端"}]  # noqa: SLF001
    env.store.unbind("pane-1")
    env.store.bind("pane-1", Location("telegram", "default", "-100", "50", "開發群"), verbosity="full")
    env.store.remember_chat("telegram", mgr_mod._bot_key(env.tg), "7", "alice", "direct", False,  # noqa: SLF001
                            int(time.time()), sender_id="7")
    return env


def _card(env: Env, rid: str) -> str:
    return next(t for t in env.tg.texts() if rid in t)


def _dm_request(env: Env) -> relay.RelayRequest | None:
    return next((r for r in env.m.relay.all() if r.loc.chat_id == "7"), None)


def _sent_to(env: Env, chat_id: str) -> list[str]:
    return [t for loc, t in env.tg.sent if loc.chat_id == chat_id]


@pytest.mark.parametrize("prompt", [CRITICAL, HIGH, ""])
async def test_a_group_card_offers_confirming_in_a_private_chat_not_the_computer(env: Env, prompt) -> None:
    rid = await _request(env, prompt)
    card = _card(env, rid)
    assert "電腦" not in card, card
    assert env.tg.buttons[card] == [(relay.text("zh-TW", "confirm_in_dm"), f"nv1:{rid}:y"),
                                    (relay.text("zh-TW", "deny"), f"nv1:{rid}:n")]
    assert "電腦" not in relay.answer_hint(env.m.relay.get(rid), "zh-TW")


@pytest.mark.parametrize("how", ["button", "typed"])
async def test_the_presser_gets_the_card_in_their_private_chat(named: Env, how) -> None:
    rid = await _request(named, HIGH)
    if how == "button":
        await _press(named, f"nv1:{rid}:y")
    else:
        await named.inbound(f"yes {rid}")
    assert named.fake.answers == []
    assert _sent_to(named, "-100")[-1] == notices.text("zh-TW", "relay_sent_to_dm")
    dm = _dm_request(named)
    assert dm is not None and dm.direct
    card = _sent_to(named, "7")[-1]
    assert card.splitlines()[0] == notices.text("zh-TW", "relay_from_group", group="開發群", pane="後端")
    assert "git push origin feature" in card and "電腦" not in card
    assert any(data == f"nv1:{dm.id}:y" for _, data in named.tg.buttons[card])
    await _dm_press(named, f"nv1:{dm.id}:y")
    assert named.fake.answers == [("pane-1", {"kind": "permission", "choice": "allow"})]
    # Answered once: the group card is settled, and pressing it again does nothing.
    assert named.m.relay.get(rid) is None


async def test_one_not_on_the_allowed_list_gets_no_card(named: Env) -> None:
    """The allowlist drops their press before it reaches the prompt; and were it to
    reach it, they are told why, without a card."""
    named.store.add_allow("telegram", "8", "bob", 1)
    rid = await _request(named, HIGH)
    named.store.remove_allow("telegram", "8")
    bob = InboundMessage(platform="telegram", account="default", chat_id="-100", thread_id="50", sender_id="8",
                         sender_name="bob", text="", message_id="cb:bob", is_direct=False, ts=time.time(),
                         callback_data=f"nv1:{rid}:y")
    await named.m.handle_inbound(bob)
    await named.m.wait_idle()
    assert named.fake.answers == [] and _dm_request(named) is None
    await named.m._confirm_in_dm(bob, named.m.relay.get(rid), "zh-TW")  # noqa: SLF001
    assert _dm_request(named) is None
    assert _sent_to(named, "-100")[-1] == notices.text("zh-TW", "relay_dm_not_allowed")


async def test_a_platform_without_buttons_is_told_so_and_gets_no_card(named: Env) -> None:
    named.tg.capabilities = NO_BUTTONS
    rid = await _request(named, HIGH)
    await named.inbound(f"yes {rid}")
    assert named.fake.answers == [] and _dm_request(named) is None
    assert _sent_to(named, "-100")[-1] == notices.text("zh-TW", "relay_dm_no_buttons")


async def test_without_a_private_chat_it_says_to_write_to_the_bot_first(env: Env) -> None:
    rid = await _request(env, HIGH)
    await env.inbound(f"yes {rid}")
    assert env.fake.answers == [] and _dm_request(env) is None
    assert env.tg.texts()[-1] == notices.text("zh-TW", "relay_dm_first")
    assert env.m.relay.get(rid) is not None  # left to be pressed again, or answered elsewhere


async def test_a_card_that_does_not_reach_the_private_chat_says_to_press_again(named: Env, monkeypatch) -> None:
    rid = await _request(named, HIGH)
    send = named.m.mirror.send

    async def failing(loc, text, **kw):
        if loc.chat_id == "7":
            raise RuntimeError("down")
        return await send(loc, text, **kw)

    monkeypatch.setattr(named.m.mirror, "send", failing)
    await _press(named, f"nv1:{rid}:y")
    assert named.fake.answers == [] and _dm_request(named) is None
    assert _sent_to(named, "-100")[-1] == notices.text("zh-TW", "relay_dm_send_failed")
    assert named.m.relay.get(rid) is not None


async def test_a_refusal_in_the_private_chat_that_is_no_rule_of_yours_says_guard_did_not_clear_it(
    named: Env, monkeypatch,
) -> None:
    from agent_team_backend import guard

    rid = await _request(named, HIGH)
    monkeypatch.setattr(named.m, "_screen", lambda request, **kw: guard.Decision("deny", "high", (), "x", False))
    await _press(named, f"nv1:{rid}:y")
    assert named.fake.answers == [] and _dm_request(named) is None
    assert _sent_to(named, "-100")[-1] == notices.text("zh-TW", "relay_needs_local")
    assert named.m.relay.get(rid) is not None


WINDOW = ("視窗", "窗口", "window", "Window", "ウィンドウ", "창", "ventana", "fenêtre", "Fenster", "janela", "окно",
          "cửa sổ")


@pytest.mark.parametrize("key", ["relay_dm_first", "relay_dm_send_failed", "relay_needs_local"])
@pytest.mark.parametrize("lang", sorted(notices.STRINGS))
def test_no_reply_sends_the_user_to_the_window_or_the_computer(lang, key) -> None:
    said = notices.text(lang, key)
    assert not any(word in said for word in WINDOW + COMPUTER), said


async def test_a_block_rule_holds_in_the_private_chat_and_says_why(named: Env, guard_store) -> None:
    guard_store.rules_add("deny", "git push*", level="high")
    rid = await _request(named, HIGH)
    await _press(named, f"nv1:{rid}:y")
    assert named.fake.answers == [] and _dm_request(named) is None
    assert _sent_to(named, "-100")[-1] == notices.text("zh-TW", "relay_sent_to_dm")
    assert _sent_to(named, "7")[-1] == notices.text("zh-TW", "relay_dm_user_deny", rule="git push*")


async def test_a_block_rule_set_after_the_card_went_holds_when_it_is_pressed(named: Env, guard_store) -> None:
    rid = await _request(named, HIGH)
    await _press(named, f"nv1:{rid}:y")
    dm = _dm_request(named)
    guard_store.rules_add("deny", "git push*", level="high")
    await _dm_press(named, f"nv1:{dm.id}:y")
    assert named.fake.answers == []
    assert _sent_to(named, "7")[-1] == notices.text("zh-TW", "relay_dm_user_deny", rule="git push*")


async def test_the_first_answer_counts_and_the_other_card_goes_void(named: Env) -> None:
    rid = await _request(named, HIGH)
    await _press(named, f"nv1:{rid}:y")
    dm = _dm_request(named)
    await _press(named, f"nv1:{rid}:n")
    assert named.fake.answers == [("pane-1", {"kind": "permission", "choice": "deny"})]
    assert named.m.relay.get(dm.id) is None
    await _dm_press(named, f"nv1:{dm.id}:y")
    assert named.fake.answers == [("pane-1", {"kind": "permission", "choice": "deny"})]


async def test_a_prompt_that_changed_voids_the_private_card(named: Env, monkeypatch) -> None:
    rid = await _request(named, HIGH)
    await _press(named, f"nv1:{rid}:y")
    dm = _dm_request(named)

    async def hold(*_a) -> None:
        return None

    monkeypatch.setattr(named.m, "_check_awaiting", hold)
    monkeypatch.setattr(named.m, "_follow_up", hold)
    named.fake.prompt = "Bash command\n\n  git push origin main --force\n\nDo you want to proceed?"
    await _dm_press(named, f"nv1:{dm.id}:y")
    assert named.fake.answers == []
    assert mgr_mod.MSG_RELAY_PROMPT_CHANGED in _sent_to(named, "7")


async def test_pressing_twice_leaves_one_private_card(named: Env) -> None:
    rid = await _request(named, HIGH)
    await _press(named, f"nv1:{rid}:y")
    first = _dm_request(named)
    await _press(named, f"nv1:{rid}:y")
    live = [r for r in named.m.relay.all() if r.loc.chat_id == "7"]
    assert len(live) == 1 and live[0].id != first.id


async def test_a_group_card_whose_allow_lasts_for_good_is_confirmed_in_a_private_chat(named: Env) -> None:
    """Grok's 允許 trusts the folder for good: a group may not press it, so its card
    offers the private chat, where the folder trust can be pressed."""
    named.fake.awaiting_extra = {"agent": "grok"}
    rid = await _request(named, NORMAL)
    card = _card(named, rid)
    assert "電腦" not in card
    assert named.tg.buttons[card] == [("到私訊確認", f"nv1:{rid}:y"), ("拒絕", f"nv1:{rid}:n")]
    await _press(named, f"nv1:{rid}:y")
    assert named.fake.answers == []
    dm = _dm_request(named)
    assert named.tg.buttons[_sent_to(named, "7")[-1]] == [
        ("信任這個資料夾（之後不再問）", f"nv1:{dm.id}:y"), ("拒絕", f"nv1:{dm.id}:n")]
    await _dm_press(named, f"nv1:{dm.id}:y")
    assert named.fake.answers == [("pane-1", {"kind": "permission", "choice": "allow", "permanent": True})]


async def test_an_imessage_private_chat_gets_no_private_chat_button_and_no_computer(env: Env) -> None:
    """An iMessage sender can be forged (counts_as_user): its card offers 拒絕 only,
    and says why in plain words."""
    im, _sms, rid = await _imessage_request(env, {"agent": "grok"})
    card = next(t for t in im.texts() if rid in t)
    assert [label for label, _ in im.buttons.get(card, [])] in ([], ["拒絕"])
    assert relay.text("zh-TW", "reply_no_permanent", id=rid) in card and "電腦" not in card


COMPUTER = ("電腦", "电脑", "computer", "Computer", "コンピューター", "컴퓨터", "ordenador", "ordinateur",
            "computador", "компьютер", "máy tính")


@pytest.mark.parametrize("key", ["reply_no_local", "hint_no_computer", "reply_no_permanent", "reply_dm_confirm"])
@pytest.mark.parametrize("lang", sorted(relay.STRINGS))
def test_no_card_line_sends_the_user_to_the_computer(lang, key) -> None:
    said = relay.text(lang, key, id="x")
    assert not any(word in said for word in COMPUTER), said
