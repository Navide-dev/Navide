"""Inbound chat messages are kept in channel_inbound until settled (a restart replays them),
held while the pane's CLI reports an expired login, and missed platform updates are told."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import pytest

from agent_team_backend.channels import inbound
from agent_team_backend.channels import manager as mgr_mod
from agent_team_backend.channels.base import InboundMessage, Location

from .test_manager import (  # noqa: F401 — fixtures and helpers shared with the manager suite
    Env, _said, _until, clocked, env, fast_timers,
)


@pytest.fixture(autouse=True)
def fast_probe(monkeypatch):
    monkeypatch.setattr(inbound, "CLI_PROBE_EVERY_S", 0.02)


def _rows(e: Env) -> list[tuple[int, float, dict[str, Any]]]:
    return e.store.inbound("telegram", "default")


def _health(e: Env, state: dict[str, Any]) -> None:
    async def cli_health(_pane_id: str) -> dict[str, Any]:
        return dict(state)

    e.m._seams.cli_health = cli_health


async def _restarted(tmp_path, old: Env) -> Env:
    await old.m.stop()
    old.db.close()
    e = Env(tmp_path)
    await e.m.start()
    assert (await e.m.configure("telegram", {}, {"token": "tok-A"}))["ok"]
    return e


async def test_a_delivered_message_leaves_no_row(env: Env) -> None:
    await env.inbound("hello")
    assert [d[1] for d in env.fake.delivered] == ["hello"]
    assert len(_rows(env)) == 1  # handed over, still waiting its turn in the pane
    env.fake.verdicts["k1"] = {"status": "delivered"}
    await _until(lambda: _rows(env) == [])


async def test_queued_messages_survive_a_restart_and_go_in_in_order(tmp_path) -> None:
    first = Env(tmp_path)
    await first.m.start()
    assert (await first.m.configure("telegram", {}, {"token": "tok-A"}))["ok"]
    first.store.add_allow("telegram", "7", "alice", 1)
    first.store.bind("pane-1", Location("telegram", "default", "-100", "50", "api"))
    texts = [f"queued {n}" for n in range(25)]
    for text in texts:
        await first.inbound(text)
    first.fake.verdicts["k1"] = {"status": "delivered"}  # only the first reached the CLI
    await _until(lambda: len(_rows(first)) == len(texts) - 1)
    e = await _restarted(tmp_path, first)
    try:
        # The replay is queued by the time the bot is up: wait for the jobs to run, not for a
        # deadline a slow host (Windows CI's disk) can overshoot handing 24 messages over.
        await e.m.wait_idle()
        assert [d[1] for d in e.fake.delivered] == texts[1:]
        assert len(_rows(e)) == len(texts) - 1  # each row stays until its pane has it
    finally:
        await e.m.stop()
        e.db.close()


async def test_a_message_not_yet_delivered_survives_a_restart(tmp_path, monkeypatch) -> None:
    first = Env(tmp_path)
    await first.m.start()
    assert (await first.m.configure("telegram", {}, {"token": "tok-A"}))["ok"]
    first.store.add_allow("telegram", "7", "alice", 1)
    first.store.bind("pane-1", Location("telegram", "default", "-100", "50", "api"))
    monkeypatch.setattr(mgr_mod, "DEBOUNCE_S", 30.0)  # still waiting to be joined when Navide stops
    await first.inbound("before the crash", wait=False)
    assert len(_rows(first)) == 1 and first.fake.delivered == []
    monkeypatch.setattr(mgr_mod, "DEBOUNCE_S", 0.0)
    e = await _restarted(tmp_path, first)
    try:
        await _until(lambda: e.fake.delivered)
        assert [d[1] for d in e.fake.delivered] == ["before the crash"]
        e.fake.verdicts["k1"] = {"status": "delivered"}  # its row stays until the pane has it
        await _until(lambda: _rows(e) == [])
    finally:
        await e.m.stop()
        e.db.close()


async def _backend_restarted(tmp_path, old: Env, window_keys: set[str], handed: dict[str, str]) -> Env:
    """Only the backend restarts: the window, and what it holds, outlive it."""
    await old.m.stop()
    old.db.close()
    e = Env(tmp_path)
    e.fake.window_keys = window_keys
    e.fake.handed = handed
    await e.m.start()
    assert (await e.m.configure("telegram", {}, {"token": "tok-A"}))["ok"]
    return e


async def test_a_backend_restart_alone_sends_nothing_twice(tmp_path) -> None:
    first = Env(tmp_path)
    await first.m.start()
    assert (await first.m.configure("telegram", {}, {"token": "tok-A"}))["ok"]
    first.store.add_allow("telegram", "7", "alice", 1)
    first.store.bind("pane-1", Location("telegram", "default", "-100", "50", "api"))
    for text in ("one", "two", "three"):
        await first.inbound(text)
    assert [d[1] for d in first.fake.delivered] == ["one", "two", "three"]
    # The window delivered "one" (its log says so, the backend stopped before hearing it);
    # "two" and "three" still wait in its queue.
    e = await _backend_restarted(tmp_path, first, window_keys={"k1", "k2", "k3"},
                                 handed={"k1": "delivered", "k2": "queued", "k3": "queued"})
    try:
        await _until(lambda: sorted(k for k in e.fake.reused if k) == ["k2", "k3"])
        assert e.fake.delivered == []  # nothing typed into the pane a second time
        await _until(lambda: len(_rows(e)) == 2)  # "one" settled from the log
        e.fake.verdicts.update({"k2": {"status": "delivered"}, "k3": {"status": "delivered"}})
        await _until(lambda: _rows(e) == [])
        assert e.fake.delivered == []
    finally:
        await e.m.stop()
        e.db.close()


async def test_a_full_restart_sends_the_queued_ones_again_in_order(tmp_path) -> None:
    first = Env(tmp_path)
    await first.m.start()
    assert (await first.m.configure("telegram", {}, {"token": "tok-A"}))["ok"]
    first.store.add_allow("telegram", "7", "alice", 1)
    first.store.bind("pane-1", Location("telegram", "default", "-100", "50", "api"))
    for text in ("one", "two"):
        await first.inbound(text)
    # The window restarted too: it never saw these keys, and its log still says queued.
    e = await _backend_restarted(tmp_path, first, window_keys=set(),
                                 handed={"k1": "queued", "k2": "queued"})
    try:
        await _until(lambda: len(e.fake.delivered) == 2)
        assert [d[1] for d in e.fake.delivered] == ["one", "two"]
        assert e.fake.reused == ["k1", "k2"]
    finally:
        await e.m.stop()
        e.db.close()


async def test_an_unsettled_message_over_a_day_old_is_reported_not_sent(tmp_path) -> None:
    first = Env(tmp_path)
    await first.m.start()
    assert (await first.m.configure("telegram", {}, {"token": "tok-A"}))["ok"]
    first.store.add_allow("telegram", "7", "alice", 1)
    first.store.bind("pane-1", Location("telegram", "default", "-100", "50", "api"))
    row = first.store.add_inbound("telegram", "default", {
        "platform": "telegram", "account": "default", "chat_id": "-100", "thread_id": "50",
        "sender_id": "7", "sender_name": "alice", "text": "stale", "message_id": "old-1",
        "is_direct": False, "ts": time.time() - 2 * 86400})
    with first.db.transaction() as cur:
        cur.execute("UPDATE channel_inbound SET created_at = ? WHERE id = ?", (time.time() - 2 * 86400, row))
    e = await _restarted(tmp_path, first)
    try:
        await _until(lambda: _said(e, "Navide 重啟了"))
        await e.m.wait_idle()
        assert e.fake.delivered == [] and _rows(e) == []
    finally:
        await e.m.stop()
        e.db.close()


async def test_an_expired_login_queues_the_message_tells_the_chat_and_sends_it_after(env: Env) -> None:
    state = {"login_expired": True}
    _health(env, state)
    await env.inbound("check kling usage")
    assert env.fake.delivered == []
    assert _said(env, "目前回報登入過期，訊息已排隊")
    assert len(_rows(env)) == 1  # parked: a restart now would still send it
    await env.inbound("and a report")
    assert env.fake.delivered == [] and _said(env, "（第 2 則）")
    state["login_expired"] = False
    await _until(lambda: len(env.fake.delivered) == 2)
    assert [d[1] for d in env.fake.delivered] == ["check kling usage", "and a report"]
    await _until(lambda: _said(env, "登入已恢復，已補送"))
    env.fake.verdicts.update({"k1": {"status": "delivered"}, "k2": {"status": "delivered"}})
    await _until(lambda: _rows(env) == [])


async def test_a_login_wait_ending_behind_a_prompts_is_said_to_be_sent_once_it_is(
    env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mgr_mod, "AWAITING_PROBE_EVERY_S", 5.0)  # only the login's end lets it in
    state = {"login_expired": True}
    _health(env, state)
    await env.inbound("for the login")
    env.fake.kind = "permission"
    env.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "awaiting"}
    await env.inbound("for the prompt")
    env.fake.states["pane-1"] = {"exists": True, "busy": False, "display_status": "idle"}
    state["login_expired"] = False
    await _until(lambda: len(env.fake.delivered) == 2)
    assert [d[1] for d in env.fake.delivered] == ["for the prompt", "for the login"]
    await env.m.wait_idle()
    assert sum("登入已恢復，已補送" in t and "for the login" in t for t in env.tg.texts()) == 1


async def test_a_message_held_for_an_expired_login_survives_a_restart(tmp_path) -> None:
    first = Env(tmp_path)
    await first.m.start()
    assert (await first.m.configure("telegram", {}, {"token": "tok-A"}))["ok"]
    first.store.add_allow("telegram", "7", "alice", 1)
    first.store.bind("pane-1", Location("telegram", "default", "-100", "50", "api"))
    _health(first, {"login_expired": True})
    await first.inbound("held across a restart")
    assert first.fake.delivered == [] and len(_rows(first)) == 1
    e = await _restarted(tmp_path, first)
    try:
        await _until(lambda: e.fake.delivered)
        assert [d[1] for d in e.fake.delivered] == ["held across a restart"]
        e.fake.verdicts["k1"] = {"status": "delivered"}
        await _until(lambda: _rows(e) == [])
    finally:
        await e.m.stop()
        e.db.close()


async def test_a_window_that_does_not_answer_never_holds_a_message(env: Env, monkeypatch) -> None:
    monkeypatch.setattr(inbound, "CLI_PROBE_TIMEOUT_S", 0.05)

    async def stuck(_pane_id: str) -> dict[str, Any]:
        await asyncio.sleep(5)
        return {"login_expired": True}

    env.m._seams.cli_health = stuck
    await env.inbound("goes straight in")
    assert [d[1] for d in env.fake.delivered] == ["goes straight in"]


async def test_missed_updates_are_told_to_the_bots_bound_chats(env: Env) -> None:
    env.m._on_missed_updates(("telegram", "default"), 3)
    await env.m.wait_idle()
    assert _said(env, "有 3 則訊息沒有經過 Navide 就被取走了")



async def test_a_message_queued_over_ten_minutes_for_a_login_goes_in_anyway(clocked) -> None:
    e, clock = clocked
    _health(e, {"login_expired": True})  # a flag that never clears
    await e.inbound("stuck behind a login")
    assert e.fake.delivered == []
    clock.t += inbound.CLI_HELD_MAX_WAIT_S + 1
    await _until(lambda: e.fake.delivered)
    assert [d[1] for d in e.fake.delivered] == ["stuck behind a login"]
    await _until(lambda: _said(e, "已直接送出，CLI 可能需要重新登入"))
    e.fake.verdicts["k1"] = {"status": "delivered"}
    await _until(lambda: _rows(e) == [])


async def test_a_message_never_goes_into_a_sign_in_screen_however_long_it_is_up(clocked) -> None:
    e, clock = clocked
    state = {"login_expired": True, "login_step": True}
    _health(e, state)
    await e.inbound("not the code")
    assert _said(e, "訊息已排隊")
    clock.t += inbound.CLI_HELD_MAX_WAIT_S + 1
    await asyncio.sleep(0.1)
    assert e.fake.delivered == [] and len(_rows(e)) == 1
    state.update(login_expired=False, login_step=False)
    await _until(lambda: e.fake.delivered)
    assert [d[1] for d in e.fake.delivered] == ["not the code"]


async def test_a_message_waits_for_a_sign_in_screen_for_a_day_at_most(clocked) -> None:
    e, clock = clocked
    state = {"login_expired": True, "login_step": True}
    _health(e, state)
    await e.inbound("two days ago")
    clock.t += inbound.REPLAY_MAX_AGE_S + 1
    await _until(lambda: _said(e, "暫存超過 1 天已失效"))
    state.update(login_expired=False, login_step=False)
    await asyncio.sleep(0.1)
    assert e.fake.delivered == [] and _rows(e) == []


async def test_a_message_waiting_for_a_login_outlives_a_restart_by_more_than_half_an_hour(tmp_path) -> None:
    first = Env(tmp_path)
    await first.m.start()
    assert (await first.m.configure("telegram", {}, {"token": "tok-A"}))["ok"]
    first.store.add_allow("telegram", "7", "alice", 1)
    first.store.bind("pane-1", Location("telegram", "default", "-100", "50", "api"))
    _health(first, {"login_expired": True})
    await first.inbound("told it waits for the login")
    [(row, _created, payload)] = _rows(first)
    sent = time.time() - 2 * 3600
    with first.db.transaction() as cur:
        cur.execute("UPDATE channel_inbound SET created_at = ?, payload = ? WHERE id = ?",
                    (sent, json.dumps({**payload, "ts": sent, "received_at": sent}), row))
    e = await _restarted(tmp_path, first)
    try:
        await _until(lambda: e.fake.delivered)
        assert [d[1] for d in e.fake.delivered] == ["told it waits for the login"]
    finally:
        await e.m.stop()
        e.db.close()


async def test_what_waited_for_a_login_that_came_back_while_its_bot_was_off_is_told_later(env: Env) -> None:
    _health(env, state := {"login_expired": True})
    await env.inbound("hello")
    bot = env.m._adapters.pop(("telegram", "default"))
    state["login_expired"] = False
    await _until(lambda: _rows(env) == [])
    env.m._adapters[("telegram", "default")] = bot
    await env.m.outbound.run_due(everything=True)
    said = inbound.text("zh-TW", "revoked", count=1, items="「hello」")
    assert env.tg.texts().count(said) == 1 and env.fake.delivered == []


async def test_what_was_not_sent_in_for_a_login_is_told_later_when_it_cannot_be_now(env: Env) -> None:
    _health(env, {"login_expired": True})
    await env.inbound("hello")
    env.tg.fail_sends_after = len(env.tg.sent)
    env.fake.gone.add("pane-1")
    await _until(lambda: _rows(env) == [])
    said = inbound.text("zh-TW", "gone", count=1, items="「hello」")
    assert said not in env.tg.texts()
    await env.m.outbound.run_due(everything=True)
    assert env.tg.texts().count(said) == 1


async def test_a_sign_in_screen_holds_a_message_with_no_expired_login_reported(env: Env) -> None:
    state = {"login_expired": False, "login_step": True}  # /login clears the expired flag
    _health(env, state)
    await env.inbound("hello")
    assert env.fake.delivered == [] and _said(env, "訊息已排隊")
    state["login_step"] = False
    await _until(lambda: bool(env.fake.delivered))


async def test_an_unsupported_kind_is_told_to_the_chat_and_never_reaches_the_pane(env: Env, caplog) -> None:
    caplog.set_level("INFO", logger="agent_team_backend.channels.manager")
    await env.m.handle_inbound(InboundMessage(
        platform="telegram", account="default", chat_id="-100", thread_id="50", sender_id="7",
        sender_name="alice", text="", message_id="m-poll", is_direct=False, ts=time.time(),
        unsupported_kind="poll"))
    await env.m.wait_idle()
    assert env.fake.delivered == []
    assert _said(env, inbound.text("zh-TW", "unsupported", kind="poll"))
    assert _rows(env) == []
    assert "message m-poll: not sent to a pane: unsupported content (poll)" in caplog.text


async def test_a_message_that_ends_before_a_pane_is_logged(env: Env, caplog) -> None:
    caplog.set_level("INFO", logger="agent_team_backend.channels.manager")
    await env.inbound("/pending", mid="m-pending")
    assert "message m-pending: not sent to a pane: /pending" in caplog.text
