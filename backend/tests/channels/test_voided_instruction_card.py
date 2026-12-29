"""An instruction from a chat that no longer counts is asked again there: its
card goes back to the chat it was given in, with whichever bot that was, as
long as the person is still allowed. It decides only where the card goes."""

from __future__ import annotations

from typing import Any

import pytest

from agent_team_backend import change_gate, user_commands
from agent_team_backend.channels import manager as mgr_mod
from agent_team_backend.channels.base import Location

from .test_manager import Env, _second_bot, env, fast_timers  # noqa: F401 — fixtures shared with the manager suite

BOTS = {"main": "default", "other": "bot-b1"}


@pytest.fixture(autouse=True)
def fresh() -> Any:
    change_gate._reset_for_test()
    user_commands._reset_for_test()
    yield
    change_gate._reset_for_test()
    user_commands._reset_for_test()


async def _bot(env: Env, account: str) -> Any:  # noqa: F811
    bot = env.tg if account == "default" else await _second_bot(env)
    env.store.remember_chat("telegram", mgr_mod._bot_key(bot), "7", "alice", "direct", False, 5, "7")
    env.store.add_allow("telegram", "7", "alice", 1, account)
    change_gate.post_request_to_chat = env.m.post_change_request
    change_gate.find_user_chat = env.m.find_change_chat
    change_gate.main_bot_name = env.m.main_bot_name
    return bot


def _voided(account: str = "default", chat: str = "7", thread: str = "", pane: str = "pane-9") -> str:
    """An instruction ``pane`` (bound to no chat, opened by none that is) held until other words came."""
    rid = user_commands.issue(pane, "telegram", "tidy the schedule", {
        "channel": "telegram", "account": account, "chat_id": chat, "thread_id": thread, "sender_id": "7", "lang": "en-US"})
    user_commands.handed_over(pane, "other words", "h-1")
    return rid


async def _ask(receipt: str, pane: str = "pane-9") -> tuple[Any, list[str]]:
    applied: list[str] = []

    async def apply(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        applied.extend(i["id"] for i in items)
        return [{"id": i["id"], "ok": True} for i in items]

    decision = await change_gate.authorize({"kind": "pane", "pane_id": pane, "pane_name": "worker", "workspace": "/w"},
                                           "scheduler.remove", "", [{"id": "j1", "label": "nightly"}], "/w", receipt,
                                           apply=apply)
    assert decision.decision == "request"  # it never runs by itself
    await change_gate.cards_sent()
    return change_gate.requests.get(decision.request_id), applied


def _yes(rec: Any) -> str:
    return next(token for token, does in rec.button_tokens.items() if does == "approve")


@pytest.mark.parametrize("account", BOTS.values(), ids=BOTS)
async def test_the_card_comes_back_to_the_chat_and_is_answered_there(env: Env, account: str) -> None:  # noqa: F811
    bot = await _bot(env, account)
    before = len(bot.sent)
    rec, applied = await _ask(_voided(account))
    assert {loc.chat_id for loc, _ in bot.sent[before:]} == {"7"}
    await env.inbound("", callback="nv4:cg:" + _yes(rec), direct=True, chat="7", thread="", account=account)
    assert applied == ["j1"]


@pytest.mark.parametrize("account", BOTS.values(), ids=BOTS)
async def test_a_person_no_longer_allowed_gets_no_card(env: Env, account: str) -> None:  # noqa: F811
    bot = await _bot(env, account)
    rid = _voided(account)
    env.store.remove_allow("telegram", "7", account)
    before = len(bot.sent)
    rec, _ = await _ask(rid)
    assert rec.chat_ref is None and bot.sent[before:] == []


@pytest.mark.parametrize("account", BOTS.values(), ids=BOTS)
async def test_one_given_in_a_group_is_asked_in_that_persons_own_chat(env: Env, account: str) -> None:  # noqa: F811
    bot = await _bot(env, account)
    env.store.remember_chat("telegram", mgr_mod._bot_key(bot), "8", "bob", "direct", False, 9, "8")
    env.store.add_allow("telegram", "8", "bob", 1, account)
    before = len(bot.sent)
    rec, applied = await _ask(_voided(account, chat="-100", thread="50"))
    assert {loc.chat_id for loc, _ in bot.sent[before:]} == {"7"} and rec.chat_ref["thread_id"] == ""
    for sender, chat, direct in (("8", "8", True), ("7", "-100", False), ("8", "-100", False)):
        await env.inbound("", callback="nv4:cg:" + _yes(rec), sender=sender, direct=direct, chat=chat, thread="",
                          account=account)
    assert applied == []
    await env.inbound("", callback="nv4:cg:" + _yes(rec), direct=True, chat="7", thread="", account=account)
    assert applied == ["j1"]


async def test_a_group_with_no_chat_of_that_person_shows_nothing(env: Env) -> None:  # noqa: F811
    bot = await _bot(env, "default")
    env.store.remove_allow("telegram", "7")
    before = len(bot.sent)
    rec, _ = await _ask(_voided(chat="-100", thread="50"))
    assert rec.chat_ref is None and bot.sent[before:] == []


async def test_each_card_goes_only_to_the_chat_of_its_own_instruction(env: Env) -> None:  # noqa: F811
    """One pane held an instruction from each of two people: a card follows the one it
    names, and one that names none, or another pane's, goes to neither."""
    bot = await _bot(env, "default")
    env.store.remember_chat("telegram", mgr_mod._bot_key(bot), "8", "bob", "direct", False, 9, "8")
    env.store.add_allow("telegram", "8", "bob", 1)
    of_alice, of_bob, elsewhere = _voided(chat="7"), _voided(chat="8"), _voided(chat="8", pane="pane-7")
    for receipt, chats in ((of_alice, ["7"]), (of_bob, ["8"]), ("", []), (elsewhere, []), ("not-one", [])):
        before = len(bot.sent)
        rec, _ = await _ask(receipt)
        assert sorted({loc.chat_id for loc, _ in bot.sent[before:]}) == chats, receipt
        assert (rec.chat_ref or {}).get("chat_id") == (chats[0] if chats else None)


@pytest.mark.parametrize("account", BOTS.values(), ids=BOTS)
async def test_pending_brings_a_card_only_the_window_had(env: Env, account: str) -> None:  # noqa: F811
    """No instruction came with it (or it was passed on too often): no chat to go back to."""
    bot = await _bot(env, account)
    rec, applied = await _ask("")
    assert rec.chat_ref is None
    before = len(bot.sent)
    await env.inbound("/pending", direct=True, chat="7", thread="", account=account)
    await change_gate.cards_sent()
    assert {loc.chat_id for loc, _ in bot.sent[before:]} == {"7"}
    await env.inbound("", callback="nv4:cg:" + _yes(rec), direct=True, chat="7", thread="", account=account)
    assert applied == ["j1"]


async def _note(pane: str, receipt: str = "", kind: str = "scheduler.remove") -> str:
    async def apply(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return []

    out = await change_gate.run({"kind": "pane", "pane_id": pane, "pane_name": "worker", "workspace": "/w"}, kind, "",
                                [{"id": "j1", "label": "nightly"}], "/w", receipt, apply)
    assert out["status"] == "pending_confirmation"
    return out["note"]


async def test_pending_is_told_of_for_the_main_bot_by_its_name(env: Env) -> None:  # noqa: F811
    bot = await _bot(env, "default")
    env.store.bind("pane-2", Location("telegram", "default", "7", ""))
    assert "/pending" not in await _note("pane-2")  # a bot whose name is not known is not pointed to
    bot.status.identity = "@navide_bot"
    env.m._seams.pane_directory = lambda: [{"pane_id": "pane-3", "spawned_by": "pane-2"}]
    for pane, receipt in (("pane-2", ""), ("pane-3", ""), ("pane-9", _voided())):
        note = await _note(pane, receipt)
        assert "/pending" in note and "@navide_bot" in note, pane


async def test_pending_is_not_told_of_anywhere_else(env: Env) -> None:  # noqa: F811
    main, other = await _bot(env, "default"), await _bot(env, "bot-b1")
    main.status.identity, other.status.identity = "@navide_bot", "@client_bot"
    env.store.bind("pane-2", Location("telegram", "default", "7", ""))
    env.store.bind("pane-3", Location("telegram", "bot-b1", "7", ""))
    notes = [await _note("pane-9"), await _note("pane-3"), await _note("pane-9", _voided("bot-b1"))]
    notes += [await _note("pane-2", kind=kind) for kind in sorted(change_gate.WINDOW_ONLY_KINDS | change_gate.NOTICE_ONLY_KINDS)]
    at = {"channel": "telegram", "account": "default", "chat_id": "7"}
    assert env.m.main_bot_name(at) == "@navide_bot" and env.m.main_bot_name({**at, "chat_id": "-100"}) == ""
    with pytest.MonkeyPatch.context() as gone:
        gone.setattr(env.m, "bot_login_states", dict)
        assert env.m.main_bot_name(at) == ""  # a bot taken off meanwhile
    env.store.remove_allow("telegram", "7")
    assert env.m.main_bot_name(at) == ""  # the person was let go after their instruction came
    notes.append(await _note("pane-2"))
    for note in notes:
        assert "/pending" not in note and "bot" not in note and "on the computer" in note, note
