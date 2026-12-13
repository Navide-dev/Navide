"""Waking a pane from its chat where the computer would have had to step in: no Navide
window open, the resume setting "ask every time", a pane on a paid API key, and a
conversation already open in another window. Fake adapter, seams and window."""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest

import agent_team_backend.channels as channels_pkg
from agent_team_backend.channels import wake

from .test_manager import Env, _until, env, fast_timers  # noqa: F401 — fixtures
from .test_wake import _Entry, _press_wake, _wakeable, _zh, seam  # noqa: F401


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
    assert env.tg.texts()[-1] == wake.text("zh-TW", "scope_cancelled")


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
