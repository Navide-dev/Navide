"""Waking a pane from its chat where the computer would have had to step in: no Navide
window open, the resume setting "ask every time", a pane on a paid API key, and a
conversation already open in another window. Fake adapter, seams and window."""

from __future__ import annotations

import asyncio
import dataclasses
from typing import Any

import pytest

import agent_team_backend.channels as channels_pkg
from agent_team_backend import change_gate, change_gate_text
from agent_team_backend.channels import manager as mgr_mod
from agent_team_backend.channels import wake

from .test_manager import Env, _until, clocked, env, fast_timers  # noqa: F401 — fixtures
from .test_wake import _Entry, _Record, _key, _pane_default, _pane_on, _press_wake, _wakeable, _zh, seam  # noqa: F401


class Wakes:
    """The wake seams, recording the options each wake was asked with."""

    def __init__(self, env: Env) -> None:
        self.env = env
        self.calls: list[dict[str, Any]] = []
        self.fresh_calls: list[dict[str, Any]] = []
        self.results: list[dict[str, Any]] = []

    async def wake(self, pane_id: str, workspace_path: str, session_id: str, **kw: Any) -> dict[str, Any]:
        self.calls.append({"pane": pane_id, **kw})
        result = self.results.pop(0) if self.results else {"ok": True, "pane_id": "pane-1b"}
        if result.get("ok"):
            self.env.fake.gone.discard(result["pane_id"])
        return result

    async def wake_fresh(self, pane_id: str, workspace_path: str, agent: str, name: str,
                         **kw: Any) -> dict[str, Any]:
        self.fresh_calls.append({"pane": pane_id, **kw})
        self.env.fake.gone.discard("fresh-1")
        return {"ok": True, "pane_id": "fresh-1"}


def _install(env: Env, **seams: Any) -> Wakes:
    _wakeable(env)
    w = Wakes(env)
    env.m._seams = dataclasses.replace(env.m._seams, wake=w.wake, wake_fresh=w.wake_fresh, **seams)
    env.store.set_wake_target("pane-1", "/ws", "sess-1", "claude")
    return w


# ── no Navide window: the backend asks for one, then wakes ───────────────────


async def test_a_wake_with_no_window_opens_one_and_then_wakes(env: Env) -> None:
    windows = {"open": False}
    asked: list[str] = []

    async def open_window(workspace_path: str) -> bool:
        asked.append(workspace_path)
        windows["open"] = True
        return True

    w = _install(env, windows_open=lambda: windows["open"], open_window=open_window)
    await _press_wake(env)
    assert asked == ["/ws"]
    assert w.calls and _zh("woke") in env.tg.texts()


async def test_a_window_that_does_not_come_keeps_the_no_window_reply(env: Env) -> None:
    async def open_window(workspace_path: str) -> bool:
        return False

    w = _install(env, windows_open=lambda: False, open_window=open_window)
    await _press_wake(env)
    assert env.tg.texts()[-1] == _zh("no_window") and w.calls == []


async def test_the_window_seam_asks_the_host_and_waits_for_a_window(monkeypatch) -> None:
    from agent_team_backend import app

    sent: list[dict[str, Any]] = []
    windows: set[str] = set()

    async def unicast(event: dict[str, Any]) -> bool:
        sent.append(event)
        windows.add("w1")
        return True

    monkeypatch.setattr(app, "unicast_host", unicast)
    monkeypatch.setattr(app, "live_main_window_ids", lambda: set(windows))
    monkeypatch.setattr(channels_pkg, "WINDOW_OPEN_POLL_S", 0.01)
    assert await channels_pkg.open_window("/ws") is True
    assert [(e["type"], e["payload"]) for e in sent] == [
        (channels_pkg.WINDOW_OPEN_REQUEST, {"workspace_path": "/ws"})]


async def test_the_window_seam_gives_up_without_a_host_or_a_window(monkeypatch) -> None:
    from agent_team_backend import app

    async def no_host(event: dict[str, Any]) -> bool:
        return False

    monkeypatch.setattr(app, "unicast_host", no_host)
    monkeypatch.setattr(app, "live_main_window_ids", lambda: set())
    assert await channels_pkg.open_window("/ws") is False

    async def silent(event: dict[str, Any]) -> bool:
        return True

    monkeypatch.setattr(app, "unicast_host", silent)
    monkeypatch.setattr(channels_pkg, "WINDOW_OPEN_WAIT_S", 0.05)
    monkeypatch.setattr(channels_pkg, "WINDOW_OPEN_POLL_S", 0.01)
    assert await channels_pkg.open_window("/ws") is False


async def test_concurrent_window_requests_for_one_workspace_share_one_ask(monkeypatch) -> None:
    from agent_team_backend import app

    sent: list[dict[str, Any]] = []

    async def silent(event: dict[str, Any]) -> bool:
        sent.append(event)
        return True

    monkeypatch.setattr(app, "unicast_host", silent)
    monkeypatch.setattr(app, "live_main_window_ids", lambda: set())
    monkeypatch.setattr(channels_pkg, "WINDOW_OPEN_WAIT_S", 0.05)
    monkeypatch.setattr(channels_pkg, "WINDOW_OPEN_POLL_S", 0.01)
    got = await asyncio.gather(*(channels_pkg.open_window("/ws") for _ in range(3)))
    assert got == [False, False, False]
    assert [e["type"] for e in sent] == [channels_pkg.WINDOW_OPEN_REQUEST]


async def test_three_wakes_with_no_window_ask_the_app_once(env: Env, monkeypatch) -> None:
    from agent_team_backend import app

    sent: list[dict[str, Any]] = []

    async def silent(event: dict[str, Any]) -> bool:
        sent.append(event)
        return True

    monkeypatch.setattr(app, "unicast_host", silent)
    monkeypatch.setattr(app, "live_main_window_ids", lambda: set())
    monkeypatch.setattr(channels_pkg, "WINDOW_OPEN_WAIT_S", 0.05)
    monkeypatch.setattr(channels_pkg, "WINDOW_OPEN_POLL_S", 0.01)
    w = _install(env, windows_open=lambda: False, open_window=channels_pkg.open_window)
    for _ in range(3):
        await _press_wake(env, wait=False)
    await env.m.wait_idle()
    assert [e["type"] for e in sent if e["type"] == channels_pkg.WINDOW_OPEN_REQUEST] == [
        channels_pkg.WINDOW_OPEN_REQUEST]
    assert w.calls == []


# ── "ask every time": the chat picks what comes back ─────────────────────────


def _scope_buttons(env: Env) -> list[tuple[str, str]]:
    return env.tg.buttons[wake.text("zh-TW", "ask_scope")]


async def test_an_ask_refusal_becomes_a_card_with_every_desktop_choice(env: Env) -> None:
    w = _install(env, windows_open=lambda: True)
    w.results = [{"ok": False, "code": "ask-refused", "started": False}]
    await _press_wake(env)
    # Asked in the person's own direct chat, where a press counts as theirs.
    loc = next(l for l, t in env.tg.sent if t == wake.text("zh-TW", "ask_scope"))
    assert (loc.chat_id, loc.thread_id) == ("7", "")
    labels = [label for label, _ in _scope_buttons(env)]
    assert labels == [wake.text("zh-TW", k) for k in (
        "scope_single", "scope_page", "scope_tab", "scope_all", "scope_fresh", "scope_cancel")]


@pytest.mark.parametrize("choice", ["single", "page", "tab", "all"])
async def test_a_scope_press_wakes_with_that_scope(env: Env, choice: str) -> None:
    w = _install(env, windows_open=lambda: True)
    w.results = [{"ok": False, "code": "ask-refused", "started": False}]
    await _press_wake(env)
    data = dict((d, l) for l, d in _scope_buttons(env))
    press = next(d for d in data if d.endswith(":" + choice))
    await env.inbound("", callback=press, direct=True, chat="7", thread="")
    assert w.calls[-1] == {"pane": "pane-1", "restore": choice}
    assert _zh("woke") in env.tg.texts()


async def test_the_new_conversation_choice_opens_a_new_one(env: Env) -> None:
    w = _install(env, windows_open=lambda: True)
    w.results = [{"ok": False, "code": "ask-refused", "started": False}]
    await _press_wake(env)
    press = next(d for _, d in _scope_buttons(env) if d.endswith(":fresh"))
    await env.inbound("", callback=press, direct=True, chat="7", thread="")
    assert w.fresh_calls == [{"pane": "pane-1", "restore": "fresh"}]


async def test_cancel_and_presses_from_others_wake_nothing(env: Env) -> None:
    from agent_team_backend.channels import notices

    w = _install(env, windows_open=lambda: True)
    w.results = [{"ok": False, "code": "ask-refused", "started": False}]
    await _press_wake(env)
    buttons = _scope_buttons(env)
    page = next(d for _, d in buttons if d.endswith(":page"))
    await env.inbound("", callback=page, direct=True, chat="7", thread="", sender="99")  # not on the allowlist
    await env.inbound("", callback=page, direct=False)  # a press in the group the wake came from
    cancel = next(d for _, d in buttons if d.endswith(":cancel"))
    await env.inbound("", callback=cancel, direct=True, chat="7", thread="")
    await env.inbound("", callback=page, direct=True, chat="7", thread="")  # the card answered once
    assert len(w.calls) == 1 and w.fresh_calls == []
    # Cancelled, and the press after it is answered as an expired card, not left silent.
    assert env.tg.texts()[-2:] == [wake.text("zh-TW", "scope_cancelled"), notices.text("zh-TW", "relay_expired")]


async def test_a_scope_card_pressed_after_the_hold_expired_wakes_nothing(clocked) -> None:
    from agent_team_backend.channels import notices

    env, clock = clocked
    w = _install(env, windows_open=lambda: True)
    w.results = [{"ok": False, "code": "ask-refused", "started": False}]
    await _press_wake(env)
    page = next(d for _, d in _scope_buttons(env) if d.endswith(":page"))
    clock.t += 2 * 60 + 1  # the window holds a chat's restore answer for two minutes
    await env.inbound("", callback=page, direct=True, chat="7", thread="")
    assert len(w.calls) == 1
    assert env.tg.texts()[-1] == notices.text("zh-TW", "relay_expired")


async def test_the_seam_answers_the_restore_question_for_the_window(seam) -> None:
    seam.probe = False
    seam.settings = {"agentTeam.resumeBehavior": "ask"}
    seam.registry["old-1"] = _Entry(pane_id="old-1", realized=False)
    assert await channels_pkg.wake_pane("old-1", "/ws", "sess-1", restore="page") == {
        "ok": True, "pane_id": "new-1"}
    answers = [e["payload"] for e in seam.broadcasts if e["type"] == channels_pkg.RESTORE_ANSWER_EVENT]
    assert answers == [{"workspace_path": "/ws", "selection": "page"}]
    assert seam.opened_ws == ["/ws"]


async def test_the_seam_leaves_the_question_alone_when_not_asked(seam) -> None:
    seam.registry["old-1"] = _Entry(pane_id="old-1", realized=False)
    assert (await channels_pkg.wake_pane("old-1", "/ws", "sess-1", restore="page"))["ok"]
    assert [e for e in seam.broadcasts if e["type"] == channels_pkg.RESTORE_ANSWER_EVENT] == []


# ── paid API key and a conversation open elsewhere ───────────────────────────


async def test_the_wake_button_says_it_uses_the_paid_api_key(env: Env) -> None:
    _install(env, windows_open=lambda: True, wake_paid=lambda ws, sid: True)
    await env.inbound("hello")
    notice = _zh("offline_wake", minutes=int(wake.STASH_TTL_S // 60))
    assert env.tg.buttons[notice][0] == (wake.text("zh-TW", "button_paid"), mgr_mod.WAKE_CALLBACK)


async def test_the_wake_button_is_plain_without_a_key(env: Env) -> None:
    _install(env, windows_open=lambda: True, wake_paid=lambda ws, sid: False)
    await env.inbound("hello")
    notice = _zh("offline_wake", minutes=int(wake.STASH_TTL_S // 60))
    assert env.tg.buttons[notice] == mgr_mod.WAKE_BUTTONS


def test_the_paid_seam_reads_the_pane_s_account(seam) -> None:
    assert channels_pkg.wake_paid("/ws", "sess-1") is False
    key = _key()
    _pane_on(seam, key)
    _pane_default(key)
    assert channels_pkg.wake_paid("/ws", "sess-1") is True
    assert channels_pkg.wake_paid("/ws", "other-session") is False


@pytest.fixture
def gate(env: Env):
    change_gate._reset_for_test()
    change_gate.post_request_to_chat = env.m.post_change_request
    yield
    change_gate._reset_for_test()


async def test_a_conversation_open_in_another_window_asks_on_a_card(env: Env, gate: None) -> None:
    w = _install(env, windows_open=lambda: True)
    # The open pane drives another chat, so the chat cannot just follow it there.
    env.store.bind("other-1", mgr_mod.Location("telegram", "default", "-100", "60", "x"), verbosity="full")
    w.results = [{"ok": False, "code": "session-open-elsewhere", "started": False,
                  "open_pane_id": "other-1", "open_pane_name": "Other"}]
    await _press_wake(env)
    await change_gate.cards_sent()
    card = next(t for _, t in reversed(env.tg.sent) if t in env.tg.buttons
                and env.tg.buttons[t][0][1].startswith("nv4:cg:"))
    assert card.split("\n")[0] == change_gate_text.ask_line("pane.wake_elsewhere", 1, "api", "zh-TW")
    assert change_gate_text._NOTES["pane.wake_elsewhere"]["zh-TW"] in card
    # The card goes to the person's own direct chat; a press there counts.
    loc = next(l for l, t in env.tg.sent if t == card)
    assert (loc.chat_id, loc.thread_id) == ("7", "")
    await env.inbound("", callback=env.tg.buttons[card][0][1], direct=True, chat="7", thread="")
    assert w.calls[-1] == {"pane": "pane-1", "elsewhere": True}


async def test_a_confirmed_open_elsewhere_wake_does_not_ask_again_after_the_scope_card(
        env: Env, gate: None) -> None:
    w = _install(env, windows_open=lambda: True)
    env.store.bind("other-1", mgr_mod.Location("telegram", "default", "-100", "60", "x"), verbosity="full")
    w.results = [{"ok": False, "code": "session-open-elsewhere", "started": False,
                  "open_pane_id": "other-1", "open_pane_name": "Other"},
                 {"ok": False, "code": "ask-refused", "started": False}]
    await _press_wake(env)
    await change_gate.cards_sent()

    def elsewhere_cards() -> list[str]:
        ask = change_gate_text.ask_line("pane.wake_elsewhere", 1, "api", "zh-TW")
        return [t for _, t in env.tg.sent if t.split("\n")[0] == ask]

    [card] = elsewhere_cards()
    await env.inbound("", callback=env.tg.buttons[card][0][1], direct=True, chat="7", thread="")
    scope = next(t for _, t in reversed(env.tg.sent) if t in env.tg.buttons
                 and env.tg.buttons[t][0][1].startswith(mgr_mod.WAKE_SCOPE_PREFIX))
    page = next(data for _, data in env.tg.buttons[scope] if data.endswith(":page"))
    await env.inbound("", callback=page, direct=True, chat="7", thread="")
    await change_gate.cards_sent()
    assert w.calls[-1] == {"pane": "pane-1", "restore": "page", "elsewhere": True}
    assert len(elsewhere_cards()) == 1 and _zh("woke") in env.tg.texts()


async def test_approving_the_open_elsewhere_card_after_a_rebind_wakes_nothing(env: Env, gate: None) -> None:
    w = _install(env, windows_open=lambda: True)
    env.store.bind("other-1", mgr_mod.Location("telegram", "default", "-100", "60", "x"), verbosity="full")
    w.results = [{"ok": False, "code": "session-open-elsewhere", "started": False,
                  "open_pane_id": "other-1", "open_pane_name": "Other"}]
    await _press_wake(env)
    await change_gate.cards_sent()
    card = next(t for _, t in reversed(env.tg.sent) if t in env.tg.buttons
                and env.tg.buttons[t][0][1].startswith("nv4:cg:"))
    loc = next(b for b in env.store.bindings() if b.pane_id == "pane-1").location()
    env.store.bind("pane-9", loc, verbosity="full")
    await env.inbound("", callback=env.tg.buttons[card][0][1], direct=True, chat="7", thread="")
    assert w.calls == [{"pane": "pane-1"}]
    assert _zh("card_pane_changed") in env.tg.texts()


async def test_the_seam_wakes_past_another_open_pane_when_told_to(seam) -> None:
    seam.records.append(_Record(pane_id="live-2", agent="claude", session_id="sess-1",
                                spawn_status="spawned", custom_name="api", auto_name=""))
    seam.registry["old-1"] = _Entry(pane_id="old-1", realized=False)
    seam.registry["live-2"] = _Entry(pane_id="live-2", realized=True)
    assert (await channels_pkg.wake_pane("old-1", "/ws", "sess-1"))["code"] == "session-open-elsewhere"
    assert await channels_pkg.wake_pane("old-1", "/ws", "sess-1", elsewhere=True) == {
        "ok": True, "pane_id": "new-1"}
