"""A chat switch the window would have asked about (the live sign-in changed and
cannot be checked) becomes a confirmation card in the chat instead of "use the
window": it names the account it switches to, and its approve runs the same switch
once more, confirmed. Fake adapter and seams, no real bot and no real switch."""

from __future__ import annotations

from typing import Any

import pytest

from agent_team_backend import change_gate, change_gate_text
from agent_team_backend.channels import account_menu as am

from .test_account_menu_flow import _buttons, _data, _press, _rows
from .test_manager import Env, _said, env, fast_timers  # noqa: F401 — fixtures


class Accounts:
    def __init__(self) -> None:
        self.menu: dict[str, Any] = {"status": "ok", "agentKey": "claude", "activeId": "__default__",
                                     "fixedCount": 0, "rows": _rows()}
        self.calls: list[dict[str, Any]] = []
        self.results: list[dict[str, Any]] = []

    async def read(self, pane_id: str) -> dict[str, Any]:
        return dict(self.menu)

    async def switch(self, pane_id: str, profile_id: str, from_id: str, who: str,
                     on_settled: Any = None, **kw: Any) -> dict[str, Any]:
        self.calls.append({"pane": pane_id, "to": profile_id, "from": from_id, **kw})
        if self.results:
            return self.results.pop(0)
        return {"status": "switched", "from": "Default", "to": "Work"}


@pytest.fixture
def gate(env: Env):
    change_gate._reset_for_test()
    change_gate.post_request_to_chat = env.m.post_change_request
    yield
    change_gate._reset_for_test()


def _setup(env: Env) -> Accounts:
    acc = Accounts()
    env.m._seams.account_menu = acc.read
    env.m._seams.switch_account = acc.switch
    return acc


async def _card(env: Env) -> tuple[str, list[tuple[str, str]]]:
    await change_gate.cards_sent()
    card = next(t for _, t in reversed(env.tg.sent) if t in env.tg.buttons and "nv4:cg:" in env.tg.buttons[t][0][1])
    return card, env.tg.buttons[card]


async def test_a_switch_the_window_would_ask_about_becomes_a_card_naming_the_account(env: Env, gate: None) -> None:
    acc = _setup(env)
    acc.results = [{"status": "needs-window", "code": "LIVE_DRIFT"}]
    await env.inbound("/account", direct=True)
    await _press(env, _data(_buttons(env), "Work"))
    card, buttons = await _card(env)
    lines = card.split("\n")
    assert lines[0] == "pane-1 想切換到下面這個帳號，要執行嗎？"
    assert lines[1] == "• Work"
    assert lines[2] == change_gate_text._NOTES["account.switch"]["zh-TW"]
    assert "視窗" not in card
    assert [label for label, _ in buttons] == ["執行", "不要"]
    assert len(acc.calls) == 1
    await _press(env, buttons[0][1])
    # The same switch, once more, with the user's yes.
    assert acc.calls[1] == {"pane": "pane-1", "to": "p-work", "from": "__default__", "live_is_current": "__default__"}
    assert _said(env, "✅")


async def test_turning_the_card_down_switches_nothing(env: Env, gate: None) -> None:
    acc = _setup(env)
    acc.results = [{"status": "needs-window", "code": "LIVE_DRIFT"}]
    await env.inbound("/account", direct=True)
    await _press(env, _data(_buttons(env), "Work"))
    _, buttons = await _card(env)
    await _press(env, buttons[1][1])
    assert len(acc.calls) == 1
    assert _said(env, change_gate_text.s("decided_no", "zh-TW"))


async def test_only_an_allowed_person_s_direct_press_counts(env: Env, gate: None) -> None:
    acc = _setup(env)
    acc.results = [{"status": "needs-window", "code": "LIVE_DRIFT"}]
    await env.inbound("/account", direct=True)
    await _press(env, _data(_buttons(env), "Work"))
    _, buttons = await _card(env)
    await _press(env, buttons[0][1], sender="99")
    await _press(env, buttons[0][1], direct=False)
    assert len(acc.calls) == 1


async def test_a_switch_that_needs_a_sign_in_on_the_computer_keeps_its_text(env: Env, gate: None) -> None:
    acc = _setup(env)
    acc.results = [{"status": "needs-user", "code": "needs-user"}]
    await env.inbound("/account", direct=True)
    await _press(env, _data(_buttons(env), "Work"))
    await change_gate.cards_sent()
    assert change_gate.requests.pending() == []
    assert env.tg.menu_edits[-1][1] == am.text("zh-TW", "needs_user", code="needs-user")
