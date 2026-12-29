"""A closed pane that another pane took over is never reopened by a wake.

2026-12-09 11:08: a rescue closed "漫遊引力/漫遊指揮" (ddccc465) after opening "漫遊指揮-續" onto
a copy of its conversation. Three seconds later the chat's wake button reopened ddccc465's old
session 9732979d as a new pane: it stuck on the account menu, took the chat binding and ten
scheduled jobs, and blocked the successor's rename back. A wake of a taken-over pane goes to
the pane that took it over; a wake of a closed pane nobody took over resumes the pane's latest
conversation, not the one its chat learnt first.
"""

from __future__ import annotations

import dataclasses

import agent_team_backend.channels as channels_pkg
from agent_team_backend.channels import held

from .test_manager import Env, _make_env, env, fast_timers  # noqa: F401 — pytest fixtures
from .test_wake import (  # noqa: F401 — fixtures
    _Entry, _key, _nothing_opened, _pane_default, _pane_on, _press_wake, _Record, _wakeable, seam,
)


def _taken_over(seam, *, successor_live: bool = True) -> None:
    seam.records[0].spawn_status = "removed"
    seam.records[0].succeeded_by = "succ-1"
    seam.records.append(_Record(pane_id="succ-1", agent="claude", session_id="sess-2",
                                spawn_status="spawned", custom_name="api-續", auto_name=""))
    if successor_live:
        seam.registry["succ-1"] = _Entry(pane_id="succ-1", realized=True, name="api-續")


async def test_a_taken_over_pane_is_not_reopened_by_a_wake(seam) -> None:
    _taken_over(seam)
    result = await channels_pkg.wake_pane("old-1", "/ws", "sess-1")
    assert result == {"ok": True, "pane_id": "succ-1", "succeeded": True, "pane_name": "api-續"}
    assert seam.spawns == [] and seam.placeholder_calls == [] and seam.opened_ws == []


async def test_a_message_never_wakes_a_successor_onto_a_paid_key(seam) -> None:
    key = _key()
    _pane_default(key)
    _pane_on(seam, key)
    _taken_over(seam, successor_live=False)
    seam.records[1].profile_id = key
    assert (await channels_pkg.wake_pane("old-1", "/ws", "sess-1", automatic=True))["code"] == "paid-confirm"
    assert _nothing_opened(seam)


async def test_a_successor_not_online_is_woken_on_its_own_conversation(seam) -> None:
    _taken_over(seam, successor_live=False)
    seam.records[1].spawn_status = "removed"  # closed later, with nobody taking it over
    result = await channels_pkg.wake_pane("old-1", "/ws", "sess-1")
    assert result["ok"] and result["succeeded"]
    [(_, kw)] = seam.spawns
    assert kw["session_id"] == "sess-2"  # never the old pane's sess-1


async def test_a_wake_resumes_the_panes_latest_conversation(seam) -> None:
    # The chat learnt sess-0; the pane moved on to sess-1 (a /login) before it was closed.
    seam.records[0].spawn_status = "removed"
    assert (await channels_pkg.wake_pane("old-1", "/ws", "sess-0"))["ok"]
    [(_, kw)] = seam.spawns
    assert kw["session_id"] == "sess-1"


async def test_a_wake_press_after_a_close_goes_to_the_successor_and_spawns_nothing(env: Env, seam) -> None:
    # The required case: the pane was closed and taken over, then the chat's wake button is pressed.
    _wakeable(env)
    env.m._seams = dataclasses.replace(env.m._seams, wake=channels_pkg.wake_pane)
    seam.records[0].pane_id = "pane-1"
    _taken_over(seam)
    await env.inbound("please run the tests")
    await _press_wake(env)
    assert seam.spawns == [] and seam.placeholder_calls == []
    assert [b.pane_id for b in env.store.bindings()] == ["succ-1"]
    assert any(t.startswith("↪️") and "「api-續」" in t for t in env.tg.texts())
    assert env.fake.delivered[-1][:2] == ("succ-1", "please run the tests")


async def test_a_successor_bound_to_another_chat_leaves_this_chat_able_to_unlink(env: Env, seam) -> None:
    # Review of batch 3: the successor already drove chat B, so the hand-over left chat A's
    # binding on the closed pane; a wake from chat A then renamed it onto the successor and hit
    # the binding table's key, on every wake.
    from agent_team_backend.channels.base import Location
    from agent_team_backend.channels.manager import unlink_buttons

    _wakeable(env)
    env.m._seams = dataclasses.replace(env.m._seams, wake=channels_pkg.wake_pane)
    seam.records[0].pane_id = "pane-1"
    _taken_over(seam)
    env.store.bind("succ-1", Location("telegram", "default", "-200", "", "chat B"))
    assert (await env.m.hand_over("pane-1", "succ-1", to_name="api-續"))["moved"] is False
    await env.m.park("pane-1", workspace_path="/ws", session_id="sess-1", agent="claude")
    await env.inbound("please run the tests")
    await _press_wake(env)
    assert seam.spawns == []
    assert sorted(b.pane_id for b in env.store.bindings()) == ["pane-1", "succ-1"]
    notice = next(t for t in env.tg.texts() if t.startswith("⚠️") and "「api-續」" in t)
    assert env.tg.buttons[notice] == unlink_buttons("zh-TW")
    # What was kept for the pane is settled now, not when its half an hour is up.
    not_sent = held.text("zh-TW", "revoked", count=1, items="「please run the tests」")
    assert env.tg.texts().count(not_sent) == 1 and env.tg.texts().index(not_sent) > env.tg.texts().index(notice)
    assert env.m._wake_kept == {} and env.store.inbound("telegram", "default") == [] and env.fake.delivered == []
    # The window's wake says the same instead of failing on the table's key.
    answer = await env.m.wake_from_app("pane-1")
    assert answer["ok"] is False and answer["reason"] == "successor-bound"
