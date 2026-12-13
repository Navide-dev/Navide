"""A chat message for a pane whose window just disconnected is held, not lost (12-13)."""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest

from agent_team_backend.channels import manager as mgr_mod

from .test_manager import Env, _said, _until, env, fast_timers  # noqa: F401 — shared fixtures

OFFLINE_ERROR = ('target "proj/main" is offline — the Navide window that owns it disconnected '
                 "38s ago and may be reconnecting.")


@pytest.fixture(autouse=True)
def quick_offline_poll(monkeypatch):
    monkeypatch.setattr(mgr_mod, "OFFLINE_POLL_S", 0.01, raising=False)
    monkeypatch.setattr(mgr_mod, "OFFLINE_HOLD_S", 0.5, raising=False)


def _offline_window(env: Env) -> dict[str, bool]:
    """The pane stays registered; its window is gone until ``state["live"]`` turns true."""
    state = {"live": False}
    real_deliver = env.fake.deliver

    async def deliver(pane_id: str, text: str, from_display: str, msg_key: str = "") -> dict[str, Any]:
        if not state["live"]:
            return {"ok": False, "error": OFFLINE_ERROR}
        return await real_deliver(pane_id, text, from_display, msg_key)

    env.m._seams = dataclasses.replace(env.m._seams, deliver=deliver,
                                       pane_live=lambda _pane_id: state["live"])
    return state


async def test_message_sent_while_the_window_reconnects_goes_in_once_it_is_back(env: Env) -> None:
    state = _offline_window(env)
    await env.inbound("B+D")
    assert env.fake.delivered == []
    state["live"] = True
    await _until(lambda: [d[1] for d in env.fake.delivered] == ["B+D"])
    assert not _said(env, "is offline")  # no agent-facing error shown to the chat


async def test_messages_held_for_a_reconnecting_window_keep_their_order(env: Env) -> None:
    state = _offline_window(env)
    await env.inbound("first")
    await env.inbound("second")
    state["live"] = True
    await _until(lambda: len(env.fake.delivered) == 2)
    assert [d[1] for d in env.fake.delivered] == ["first", "second"]


async def test_window_that_never_comes_back_tells_the_chat_in_plain_words(env: Env) -> None:
    _offline_window(env)
    await env.inbound("hello")
    await _until(lambda: _said(env, "訊息還沒送到 Navide"))
    assert env.fake.delivered == []
    assert not _said(env, "is offline")


async def test_held_messages_count_against_the_senders_rate(env: Env) -> None:
    env.store.set_chat_rate_max(2)
    state = _offline_window(env)
    for text in ("one", "two", "three"):
        await env.inbound(text)
    state["live"] = True
    await _until(lambda: len(env.fake.delivered) == 2)
    assert [d[1] for d in env.fake.delivered] == ["one", "two"]
    assert _said(env, "1 分鐘內傳了超過 2 則")


async def test_a_full_hold_answers_the_next_message_as_not_delivered(env: Env, monkeypatch) -> None:
    monkeypatch.setattr(mgr_mod, "OFFLINE_HOLD_MAX", 1, raising=False)
    _offline_window(env)
    await env.inbound("kept")
    await env.inbound("overflow")
    await _until(lambda: _said(env, "訊息還沒送到 Navide"))
    assert len(env.m._offline_held.get("pane-1", [])) == 1
