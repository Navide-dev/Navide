"""The card asked before a CLI first starts in a folder stops coming to the chat by itself
after CHAT_ASKS_AGAIN more times, but still waits: the user's own /pending in the direct
chat brings it there, and only their press on that card starts anything."""

from __future__ import annotations

from typing import Any

import pytest

from agent_team_backend import change_gate, change_gate_text, folder_start
from agent_team_backend.channels import notices
from tests.test_folder_start import (  # noqa: F401 — fixtures and helpers of the folder check
    _guard, _open_pane, db, events, given, home, memory, roster,
)

from .test_manager import Env, env, fast_timers  # noqa: F401 — fixtures

ME, FRIEND, STRANGER = "7", "8", "99"
DM = {"channel": "telegram", "account": "default", "chat_id": ME, "lang": "zh-TW"}


@pytest.fixture
def cards(env: Env, events, monkeypatch) -> list[tuple[str, list[tuple[str, str]]]]:
    """Every message sent with buttons, in order: (chat id, buttons)."""
    async def find(_actor: dict[str, Any], _prefer: dict[str, Any] | None) -> dict[str, Any]:
        return dict(DM)

    monkeypatch.setattr(change_gate, "find_user_chat", find)
    monkeypatch.setattr(change_gate, "post_request_to_chat", env.m.post_change_request)
    sent: list[tuple[str, list[tuple[str, str]]]] = []
    send = env.tg.send_text

    async def send_text(loc, text, *, buttons=None, **kw):
        if buttons:
            sent.append((loc.chat_id, buttons))
        return await send(loc, text, buttons=buttons, **kw)

    monkeypatch.setattr(env.tg, "send_text", send_text)
    return sent


def _start_button(card: tuple[str, list[tuple[str, str]]]) -> str:
    return next(data for label, data in card[1] if label == "啟動")


async def _press(env: Env, data: str, sender: str, chat: str, *, direct: bool = True) -> str:
    """What the chat is told of the press."""
    await env.inbound("", callback=data, sender=sender, chat=chat, thread="" if direct else "50", direct=direct)
    return env.tg.texts()[-1]


async def test_pending_brings_the_folder_card_after_the_chat_had_its_last(
        env: Env, memory, given, cards, monkeypatch) -> None:
    async def opened() -> str:
        state = await _open_pane(given, memory, monkeypatch)
        await change_gate.cards_sent()
        return state

    # The first card and the ones sent again, each left unanswered until it runs out.
    for _ in range(1 + folder_start.CHAT_ASKS_AGAIN):
        assert await opened() == "waiting"
        [rec] = change_gate.requests.pending()
        rec.expires_at = 0
        await folder_start.lapsed(rec.request_id)
    assert [chat for chat, _ in cards] == [ME] * 4
    assert await opened() == "waiting"
    assert len(cards) == 4 and len(change_gate.requests.pending()) == 1  # it waits, the chat is not told

    # In a group, or from somebody else, /pending does not bring it.
    env.store.add_allow("telegram", FRIEND, "bob", 1)
    await env.inbound("/pending")
    await env.inbound("/pending", sender=STRANGER, chat=STRANGER, thread="", direct=True)
    await change_gate.cards_sent()
    assert len(cards) == 4

    await env.inbound("/pending", sender=ME, chat=ME, thread="", direct=True)
    await change_gate.cards_sent()
    assert [chat for chat, _ in cards[4:]] == [ME]
    start = _start_button(cards[-1])

    # Nobody else's press, none in a group and none on an earlier card starts it.
    told = {key: change_gate_text.s(key, "zh-TW") for key in ("press_in_dm", "press_not_listed", "wrong_chat", "spent")}
    assert await _press(env, start, ME, "-100", direct=False) == told["press_in_dm"]
    assert await _press(env, start, STRANGER, STRANGER) == told["press_not_listed"]
    assert await _press(env, start, FRIEND, FRIEND) == told["wrong_chat"]
    for old in cards[:4]:
        assert await _press(env, _start_button(old), ME, ME) == told["spent"]
    assert await opened() == "waiting" and len(cards) == 5

    assert await _press(env, start, ME, ME) == "已同意，正在啟動。"
    assert change_gate.requests.pending() == []
    assert await opened() == "started"
    assert await _press(env, start, ME, ME) == told["spent"]


async def test_with_guard_off_there_is_no_folder_card(env: Env, db, memory, given, cards, monkeypatch) -> None:
    _guard(db, monkeypatch, False)
    assert await _open_pane(given, memory, monkeypatch) == "started"
    await change_gate.cards_sent()
    await env.inbound("/pending", sender=ME, chat=ME, thread="", direct=True)
    await change_gate.cards_sent()
    assert cards == [] and change_gate.requests.pending() == []
    assert env.tg.texts()[-1] == notices.text("zh-TW", "pending_none")


async def _asked_then_guard_off(db, memory, given, monkeypatch) -> Any:
    guard = _guard(db, monkeypatch, True)
    assert await _open_pane(given, memory, monkeypatch) == "waiting"
    await change_gate.cards_sent()
    guard.set_enabled(False)
    await folder_start.guard_switched()
    return guard


async def test_a_pane_started_once_guard_is_off_takes_its_folder_card_back(
        env: Env, db, memory, given, cards, roster, monkeypatch) -> None:
    await _asked_then_guard_off(db, memory, given, monkeypatch)
    assert await _open_pane(given, memory, monkeypatch) == "started"
    assert change_gate.requests.pending() == []
    await env.inbound("/pending", sender=ME, chat=ME, thread="", direct=True)
    await change_gate.cards_sent()
    assert [chat for chat, _ in cards] == [ME]  # the first one only
    assert env.tg.texts()[-1] == notices.text("zh-TW", "pending_none")
    assert await _press(env, _start_button(cards[0]), ME, ME) == change_gate_text.s("spent", "zh-TW")


@pytest.mark.parametrize("again", [False, True])
async def test_with_guard_off_a_folder_card_still_starts_the_pane_that_has_not(
        env: Env, db, memory, events, given, cards, roster, monkeypatch, again: bool) -> None:
    guard = await _asked_then_guard_off(db, memory, given, monkeypatch)
    if again:  # the card /pending brings, instead of the first one
        await env.inbound("/pending", sender=ME, chat=ME, thread="", direct=True)
        await change_gate.cards_sent()
    assert [chat for chat, _ in cards] == [ME] * (1 + again)
    assert await _press(env, _start_button(cards[-1]), ME, ME) == "已同意，正在啟動。"
    assert change_gate.requests.pending() == []
    assert events[-1]["state"] == "approved"  # what the window starts the pane on
    guard.set_enabled(True)  # the press is what lets it start, not the switch
    assert await _open_pane(given, memory, monkeypatch) == "started"
