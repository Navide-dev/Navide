"""A chat message for a pane whose window just disconnected is held, not lost (12-13)."""

from __future__ import annotations

import asyncio
import dataclasses
from typing import Any

import pytest

from agent_team_backend.channels import manager as mgr_mod

from .test_manager import Env, _said, _until, clocked, env, fast_timers  # noqa: F401 — shared fixtures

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


async def test_two_ten_photo_albums_sent_while_away_all_go_in(env: Env, monkeypatch) -> None:
    # No rate cap set: only a large memory guard limits the hold.
    # Taking in 21 messages can outlast the fixture's 0.5 s hold on a slow runner (Windows
    # sleeps in ~15.6 ms ticks), and the hold would give up on the first ones before the
    # window is back. This test is about the burst, not the hold running out.
    monkeypatch.setattr(mgr_mod, "OFFLINE_HOLD_S", 30.0, raising=False)
    state = _offline_window(env)
    texts = [f"photo {i}" for i in range(21)]
    for text in texts:
        await env.inbound(text)
    state["live"] = True
    await _until(lambda: len(env.fake.delivered) == 21, timeout=10.0)
    assert [d[1] for d in env.fake.delivered] == texts
    assert not _said(env, "訊息還沒送到 Navide")


async def test_held_messages_older_than_the_rate_window_no_longer_count(clocked) -> None:
    env, clock = clocked
    env.store.set_chat_rate_max(2)
    state = _offline_window(env)
    await env.inbound("one")
    await env.inbound("two")
    clock.t += 61
    await env.inbound("three")  # the two held a minute ago are outside the window
    assert not _said(env, "1 分鐘內傳了超過 2 則")
    state["live"] = True
    await _until(lambda: len(env.fake.delivered) == 3)
    assert [d[1] for d in env.fake.delivered] == ["one", "two", "three"]


async def test_a_message_sent_as_the_window_returns_waits_behind_the_held_ones(env: Env, monkeypatch) -> None:
    monkeypatch.setattr(mgr_mod, "OFFLINE_POLL_S", 0.3, raising=False)
    state = _offline_window(env)
    await env.inbound("first")
    state["live"] = True  # back, but the held message has not gone in yet
    await env.inbound("second")
    await _until(lambda: len(env.fake.delivered) == 2)
    assert [d[1] for d in env.fake.delivered] == ["first", "second"]


async def test_a_message_arriving_while_a_held_one_is_going_in_waits_its_turn(env: Env) -> None:
    state = _offline_window(env)
    offline_deliver = env.m._seams.deliver
    gate = asyncio.Event()

    async def slow_first(pane_id: str, text: str, from_display: str, msg_key: str = "") -> dict[str, Any]:
        if state["live"] and text == "first" and not gate.is_set():
            await gate.wait()  # the held message is mid-send
        return await offline_deliver(pane_id, text, from_display, msg_key)

    env.m._seams = dataclasses.replace(env.m._seams, deliver=slow_first)
    await env.inbound("first")
    state["live"] = True
    await asyncio.sleep(0.1)  # the flush has started and is waiting inside the first send
    await env.inbound("second", wait=False)
    await asyncio.sleep(0.05)
    gate.set()
    await _until(lambda: len(env.fake.delivered) == 2)
    assert [d[1] for d in env.fake.delivered] == ["first", "second"]
