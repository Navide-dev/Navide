"""A wake from a chat whose API key account Navide cannot confirm belongs to the pane: the
chat asks on a confirmation card instead of refusing, for both the wake and the "new
conversation" wake. Fake adapter, seams and window."""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest

import agent_team_backend.channels as channels_pkg
from agent_team_backend import change_gate, change_gate_text
from agent_team_backend.channels import manager as mgr_mod

from .test_manager import Env, _until, clocked, env, fast_timers  # noqa: F401 — fixtures
from .test_wake import _key, _pane_default, _pane_on, _press_wake, _wakeable, _zh, seam  # noqa: F401

KIND = "pane.wake_key_unclear"
UNCLEAR = {"ok": False, "code": "key-account-unclear", "started": False}


class Wakes:
    """Both wake seams: unclear until the wake comes with the key confirmed."""

    def __init__(self, env: Env) -> None:
        self.env = env
        self.calls: list[dict[str, Any]] = []
        self.fresh_calls: list[dict[str, Any]] = []

    async def wake(self, pane_id: str, workspace_path: str, session_id: str, **kw: Any) -> dict[str, Any]:
        self.calls.append({"pane": pane_id, **kw})
        if not kw.get("key_confirmed"):
            return dict(UNCLEAR)
        self.env.fake.gone.discard("pane-1b")
        return {"ok": True, "pane_id": "pane-1b", "paid": True}

    async def wake_fresh(self, pane_id: str, workspace_path: str, agent: str, name: str,
                         **kw: Any) -> dict[str, Any]:
        self.fresh_calls.append({"pane": pane_id, **kw})
        if not kw.get("key_confirmed"):
            return dict(UNCLEAR)
        self.env.fake.gone.discard("fresh-1")
        return {"ok": True, "pane_id": "fresh-1", "paid": True}


def _install(env: Env) -> Wakes:
    _wakeable(env)
    w = Wakes(env)
    env.m._seams = dataclasses.replace(env.m._seams, wake=w.wake, wake_fresh=w.wake_fresh,
                                       windows_open=lambda: True)
    env.store.set_wake_target("pane-1", "/ws", "sess-1", "claude")
    return w


@pytest.fixture
def gate(env: Env):
    change_gate._reset_for_test()
    change_gate.post_request_to_chat = env.m.post_change_request
    yield
    change_gate._reset_for_test()


def _card(env: Env) -> str:
    return next(t for _, t in reversed(env.tg.sent) if t in env.tg.buttons
                and env.tg.buttons[t][0][1].startswith("nv4:cg:"))


async def _fresh(env: Env) -> None:
    await env.inbound(sorted(mgr_mod.FRESH_WORDS)[0])


async def test_an_unclear_key_asks_on_a_card_and_approving_wakes_it(env: Env, gate: None) -> None:
    w = _install(env)
    await _press_wake(env)
    await change_gate.cards_sent()
    card = _card(env)
    assert card.split("\n")[0] == change_gate_text.ask_line(KIND, 1, "api", "zh-TW")
    assert "無法確認這把金鑰是否屬於這個分格。" in card
    assert _zh("key_account_confirm") in env.tg.texts()
    assert _zh("key_account") not in env.tg.texts()
    # The card goes to the person's own direct chat; a press there wakes it on the key.
    loc = next(l for l, t in env.tg.sent if t == card)
    assert (loc.chat_id, loc.thread_id) == ("7", "")
    await env.inbound("", callback=env.tg.buttons[card][0][1], direct=True, chat="7", thread="")
    assert w.calls[-1] == {"pane": "pane-1", "key_confirmed": True}
    assert _zh("woke_paid") in env.tg.texts()


async def test_an_unclear_key_on_a_new_conversation_asks_and_approving_opens_it(env: Env, gate: None) -> None:
    w = _install(env)
    await _fresh(env)
    await change_gate.cards_sent()
    card = _card(env)
    assert card.split("\n")[0] == change_gate_text.ask_line(KIND, 1, "api", "zh-TW")
    assert _zh("key_account_confirm") in env.tg.texts()
    await env.inbound("", callback=env.tg.buttons[card][0][1], direct=True, chat="7", thread="")
    assert w.fresh_calls[-1] == {"pane": "pane-1", "key_confirmed": True}
    assert w.calls == [] and _zh("woke_paid") in env.tg.texts()


async def test_rejecting_the_card_wakes_nothing(env: Env, gate: None) -> None:
    w = _install(env)
    await _press_wake(env)
    await change_gate.cards_sent()
    card = _card(env)
    await env.inbound("", callback=env.tg.buttons[card][-1][1], direct=True, chat="7", thread="")
    assert w.calls == [{"pane": "pane-1"}] and w.fresh_calls == []


async def test_without_a_card_the_refusal_stays(env: Env) -> None:
    change_gate._reset_for_test()
    w = _install(env)
    await _press_wake(env)
    assert env.tg.texts()[-1] == _zh("key_account")
    assert w.calls == [{"pane": "pane-1"}]


def test_the_card_note_reads_for_users() -> None:
    note = change_gate_text._NOTES[KIND]
    assert {"zh-TW": note["zh-TW"], "en": note["en"]} == {
        "zh-TW": "無法確認這把金鑰是否屬於這個分格。",
        "en": "Navide cannot confirm this key belongs to this pane.",
    }
    assert not change_gate.is_trust_kind(KIND)


async def test_the_seam_wakes_an_unclear_key_pane_on_the_key_once_confirmed(seam) -> None:
    _pane_on(seam, _key())
    seam.exhausted = True  # a confirmed key wake does not spend the subscription's quota
    assert await channels_pkg.wake_pane("old-1", "/ws", "sess-1") == UNCLEAR
    assert await channels_pkg.wake_pane("old-1", "/ws", "sess-1", key_confirmed=True) == {
        "ok": True, "pane_id": "new-1", "paid": True}


async def test_the_seam_opens_a_new_conversation_on_an_unclear_key_once_confirmed(seam) -> None:
    _pane_default(_key())
    seam.exhausted = True
    assert await channels_pkg.wake_fresh_pane("old-1", "/ws", "claude", "api") == UNCLEAR
    assert await channels_pkg.wake_fresh_pane("old-1", "/ws", "claude", "api", key_confirmed=True) == {
        "ok": True, "pane_id": "spawned-1", "paid": True}


async def test_a_confirmed_key_carries_over_the_restore_question(env: Env, gate: None) -> None:
    w = _install(env)
    answers = [dict(UNCLEAR), {"ok": False, "code": "ask-refused", "started": False}]

    async def wake_seam(pane_id: str, workspace_path: str, session_id: str, **kw: Any) -> dict[str, Any]:
        w.calls.append({"pane": pane_id, **kw})
        if answers:
            return answers.pop(0)
        env.fake.gone.discard("pane-1b")
        return {"ok": True, "pane_id": "pane-1b", "paid": True}

    env.m._seams = dataclasses.replace(env.m._seams, wake=wake_seam)
    await _press_wake(env)
    await change_gate.cards_sent()
    card = _card(env)
    await env.inbound("", callback=env.tg.buttons[card][0][1], direct=True, chat="7", thread="")
    scope = next(t for _, t in reversed(env.tg.sent) if t in env.tg.buttons
                 and env.tg.buttons[t][0][1].startswith(mgr_mod.WAKE_SCOPE_PREFIX))
    page = next(data for _, data in env.tg.buttons[scope] if data.endswith(":page"))
    await env.inbound("", callback=page, direct=True, chat="7", thread="")
    assert w.calls[-1] == {"pane": "pane-1", "restore": "page", "key_confirmed": True}


async def test_approving_after_the_chat_moved_to_another_pane_wakes_nothing(env: Env, gate: None) -> None:
    w = _install(env)
    await _press_wake(env)
    await change_gate.cards_sent()
    card = _card(env)
    loc = next(b for b in env.store.bindings() if b.pane_id == "pane-1").location()
    env.store.bind("pane-9", loc, verbosity="full")
    await env.inbound("", callback=env.tg.buttons[card][0][1], direct=True, chat="7", thread="")
    assert w.calls == [{"pane": "pane-1"}] and w.fresh_calls == []
    assert _zh("card_pane_changed") in env.tg.texts()
