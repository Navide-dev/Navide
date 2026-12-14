"""A switch onto a CLI that cannot resume waits for the user to accept a new
conversation: besides the window's dialog, each bound direct chat of the moved panes
gets a card. Approve confirms the switch, turning it down cancels it. Fake adapter."""

from __future__ import annotations

from typing import Any

import pytest

from agent_team_backend import change_gate, change_gate_text
from agent_team_backend.channels.base import Location
from agent_team_backend.channels.manager import _bot_key

from .test_manager import Env, env, fast_timers  # noqa: F401 — fixtures

ME = "7"


@pytest.fixture
def gate(env: Env):
    change_gate._reset_for_test()
    change_gate.post_request_to_chat = env.m.post_change_request
    yield
    change_gate._reset_for_test()


def _direct(env: Env, pane_id: str = "pane-2") -> None:
    env.store.remember_chat("telegram", _bot_key(env.tg), ME, "me", "direct", False, 1)
    env.store.bind(pane_id, Location("telegram", "default", ME, "", "me"), verbosity="full")


class Answers:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def confirm(self) -> None:
        self.calls.append("confirm")

    async def cancel(self) -> None:
        self.calls.append("cancel")


async def _ask(env: Env, answers: Answers) -> tuple[list[str], str, list[tuple[str, str]]]:
    ids = await env.m.ask_new_conversation(agent_key="codex", pane_ids=["pane-2"], to_label="Work",
                                           confirm=answers.confirm, cancel=answers.cancel)
    await change_gate.cards_sent()
    card = next(t for _, t in reversed(env.tg.sent) if t in env.tg.buttons)
    return ids, card, env.tg.buttons[card]


async def test_the_card_says_a_new_conversation_starts_and_approve_confirms(env: Env, gate: None) -> None:
    _direct(env)
    answers = Answers()
    ids, card, buttons = await _ask(env, answers)
    assert len(ids) == 1
    lines = card.split("\n")
    assert lines[0] == change_gate_text.ask_line("pane.new_conversation", 1, "pane-2", "zh-TW")
    assert lines[1] == "• Work"
    assert lines[2] == change_gate_text._NOTES["pane.new_conversation"]["zh-TW"]
    await env.inbound("", callback=buttons[0][1], sender=ME, chat=ME, thread="", direct=True)
    assert answers.calls == ["confirm"]


async def test_turning_it_down_cancels_the_switch(env: Env, gate: None) -> None:
    _direct(env)
    answers = Answers()
    _, _, buttons = await _ask(env, answers)
    await env.inbound("", callback=buttons[1][1], sender=ME, chat=ME, thread="", direct=True)
    assert answers.calls == ["cancel"]


async def test_answered_in_the_window_the_card_no_longer_answers(env: Env, gate: None) -> None:
    _direct(env)
    answers = Answers()
    ids, _, buttons = await _ask(env, answers)
    assert await change_gate.settle(ids[0], "completed")
    await env.inbound("", callback=buttons[0][1], sender=ME, chat=ME, thread="", direct=True)
    assert answers.calls == []


async def test_group_chats_get_no_card(env: Env, gate: None) -> None:
    # pane-1 is bound to the fixture's group topic only.
    ids = await env.m.ask_new_conversation(agent_key="codex", pane_ids=["pane-1"], to_label="Work",
                                           confirm=Answers().confirm, cancel=Answers().cancel)
    assert ids == []
