"""A pane bound to a chat at "replies", whose conversation went on in a copy after an account switch.

The real reader of turn ends, the real Stop hook and the real channel manager; every
transcript is made up. Whatever comes first, the log or the hook, the chat hears it once.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from agent_team_backend import agent_messaging, hook_drain, server_link
from agent_team_backend import app as app_module
from agent_team_backend.log_readers.attribution import Attribution

from ..test_copied_session_claim import (  # noqa: F401 - world is a fixture
    NEW, NEWER, OLD, T1, T2, T3, _reopen, _settled, _token_stop, _turn_end, world,
)
from .test_manager import Env, _said, _until, env, fast_timers  # noqa: F401 - shared fixtures

REPLY = ("---MSG-START--- to: telegram:alice\nthe plants are watered\n---MSG-END---\n"
         "---MSG-START--- to: mobile:p1\nfor the phone\n---MSG-END---")
BEFORE = "---MSG-START--- to: telegram:alice\nsaid before the switch\n---MSG-END---"


@pytest.fixture
async def bound(env: Env, world, monkeypatch):  # noqa: F811
    """Pane "pw" on OLD, driven by the chat at "replies", with a phone linked."""
    env.store.bind("pw", next(b for b in env.store.bindings()).location(), verbosity="replies")
    world.phone = []
    monkeypatch.setattr(server_link, "_link", SimpleNamespace(_on_turn_end=lambda p, t: world.phone.append((p, t))))
    monkeypatch.setattr(server_link, "_listener_loop", asyncio.get_running_loop())
    monkeypatch.setattr(app_module, "pane_activity_listeners", [env.m.on_pane_activity, server_link._on_pane_activity])
    world.pane()
    world.old = world.transcript(OLD, said=(T1,))
    return env


def _stop(world, env: Env, monkeypatch, copy, text: str) -> None:  # noqa: F811
    _token_stop(world, monkeypatch, copy, text=text, listeners=(env.m.on_hook_reply,))


def _count(env: Env, needle: str) -> int:
    return sum(needle in t for t in env.tg.texts())


@pytest.mark.parametrize("first", ["the log", "the hook"])
@pytest.mark.parametrize("asked", ["by the chat", "by nobody in the chat"])
async def test_a_reply_written_in_the_copy_reaches_the_chat_once(bound: Env, world, monkeypatch, first, asked) -> None:  # noqa: F811
    if asked == "by the chat":
        await bound.inbound("water them")
        bound.fake.verdicts["k1"] = {"status": "delivered"}
        await _until(lambda: (p := bound.m._pending.get("pw")) is not None and p.armed_at is not None)
    await asyncio.sleep(0.02)  # a Windows clock tick: the turn ends after it was asked for
    now = datetime.now(timezone.utc).isoformat()
    copy = world.transcript(NEW, origin=OLD, said=(T1, now))
    end = replace(_turn_end(world, copy, NEW), text=REPLY, timestamp=now)
    # The copy starts with what the pane's own conversation already told the chat.
    old = replace(end, text=BEFORE, timestamp=T1, dedup_key="before")
    if first == "the log":
        await app_module._on_log_activity(old)
        await app_module._on_log_activity(end)
        assert not _said(bound, "watered")
        await asyncio.to_thread(_stop, world, bound, monkeypatch, copy, REPLY)
    else:
        await asyncio.to_thread(_stop, world, bound, monkeypatch, copy, REPLY)
        await app_module._on_log_activity(old)
        await app_module._on_log_activity(end)
    await _until(lambda: _said(bound, "the plants are watered"))
    await asyncio.sleep(0.1)
    assert _count(bound, "the plants are watered") == 1 and _count(bound, "said before the switch") == 0
    assert world.phone == [("pw", REPLY)]
    status = app_module._pane_activity["pw"]
    assert (status["event_type"], status["text"]) == ("turn_complete", REPLY)
    assert world.record().session_id == NEW


@pytest.mark.parametrize("first", ["the log", "the hook"])
@pytest.mark.parametrize("asked", ["by the chat", "by nobody in the chat"])
async def test_so_does_one_whose_stop_was_handed_another_message(bound: Env, world, monkeypatch, first, asked) -> None:  # noqa: F811
    """The Stop hook both tells whose the copy is and is blocked: the turn is over for
    the chat and the phone, once, and the pane is at work on the next one."""
    class Window:
        async def send_json(self, data: dict) -> None:
            hook_drain.resolve_drain(str(data["payload"]["request_id"]), {"envelope": "[Navide MSG] from: planner\nnext"})

    bound.m._seams = replace(bound.m._seams, hook_stopped_at=hook_drain.stopped_at)
    if asked == "by the chat":
        await bound.inbound("water them")
        bound.fake.verdicts["k1"] = {"status": "delivered"}
        await _until(lambda: (p := bound.m._pending.get("pw")) is not None and p.armed_at is not None)
    await asyncio.sleep(0.02)
    now = datetime.now(timezone.utc).isoformat()
    copy = world.transcript(NEW, origin=OLD, said=(T1, now))
    end = replace(_turn_end(world, copy, NEW), text=REPLY, timestamp=now)
    agent_messaging.register("pw", "worker", str(world.ws), agent_key="claude", owner=Window())
    try:
        if first == "the log":
            await app_module._on_log_activity(end)
        await asyncio.sleep(0.02)
        await asyncio.to_thread(_stop, world, bound, monkeypatch, copy, REPLY)
        if first == "the hook":
            await app_module._on_log_activity(end)
        await _until(lambda: _said(bound, "the plants are watered"))
        await asyncio.sleep(0.1)
    finally:
        agent_messaging._reset_for_test()
        hook_drain._reset_for_test()
    assert _count(bound, "the plants are watered") == 1 and world.phone == [("pw", REPLY)]
    assert app_module._pane_activity["pw"]["event_type"] == "agent_active"
    # The window is given the words for other panes once: by the claim, or by the log.
    given = [e["payload"] for e in world.events if e["type"] == "agent.activity"
             and e["payload"]["pane_id"] == "pw" and REPLY in (e["payload"].get("msg_text"), e["payload"].get("text"))]
    assert len(given) == 1


async def test_a_copy_that_only_holds_what_was_said_before_tells_nobody(bound: Env, world, monkeypatch) -> None:  # noqa: F811
    copy = world.transcript(NEW, origin=OLD, said=(T1,))
    await app_module._on_log_activity(replace(_turn_end(world, copy, NEW), text=BEFORE, timestamp=T1))
    await asyncio.to_thread(_stop, world, bound, monkeypatch, copy, "words for nobody")
    await asyncio.sleep(0.1)
    assert not _said(bound, "said before the switch") and world.phone == []


async def test_a_turn_over_before_the_chat_asked_is_not_its_answer(bound: Env, world, monkeypatch) -> None:  # noqa: F811
    copy = world.transcript(NEW, origin=OLD, said=(T1, T2))
    await app_module._on_log_activity(replace(_turn_end(world, copy, NEW), text="an earlier turn", timestamp=T2))
    await bound.inbound("water them")
    bound.fake.verdicts["k1"] = {"status": "delivered"}
    await _until(lambda: (p := bound.m._pending.get("pw")) is not None and p.armed_at is not None)
    await asyncio.to_thread(_stop, world, bound, monkeypatch, copy, "watered, both of them")
    await _until(lambda: _said(bound, "watered, both of them"))
    assert not _said(bound, "an earlier turn")


async def test_nothing_is_sent_when_the_conversation_left_is_not_found(bound: Env, world, monkeypatch) -> None:  # noqa: F811
    world.old.unlink()
    copy = world.transcript(NEW, origin=OLD, said=(T1,))
    await app_module._on_log_activity(replace(_turn_end(world, copy, NEW), text=BEFORE, timestamp=T1))
    await asyncio.to_thread(_stop, world, bound, monkeypatch, copy, "words for nobody")
    await asyncio.sleep(0.1)
    assert not _said(bound, "said before the switch") and world.phone == []


@pytest.mark.parametrize("copies", [1, 2])
async def test_a_pane_broken_by_the_version_before_is_right_again_once_opened(bound: Env, world, monkeypatch, copies) -> None:  # noqa: F811
    """Copied at an account switch without a mark, then turns nobody recorded; then the
    app is updated and the pane opened again. Made up after a report, not measured there."""
    monkeypatch.setattr(app_module, "_following", asyncio.Lock())
    if copies == 2:
        world.transcript(NEWER, origin=OLD, said=(T1, T2))
    copy = world.transcript(NEW, origin=OLD if copies == 1 else NEWER, said=(T1, T2, T3))
    for at in (T2, T3):
        await app_module._on_log_activity(replace(_turn_end(world, copy, NEW), text=f"missed {at}", timestamp=at, dedup_key=at))
    await asyncio.gather(*app_module._announcing)
    assert "pw" not in app_module._pane_activity and world.record().session_id == OLD

    # The app starts anew: nothing in memory, the pane not running yet.
    fresh = Attribution(list(app_module.attribution._readers.values()), workspaces_path=world.tmp / "associations-2.json")
    monkeypatch.setattr(app_module, "attribution", fresh)
    monkeypatch.setattr(app_module, "_unowned_turn_ends", {})
    answer = await _reopen(world)
    assert (answer["session_id"], answer["newer"], world.record().session_id) == (NEW, False, NEW)
    fresh.register_pane("pw", vendor="claude", cwd=str(world.ws), workspace_path=str(world.ws), explicit_session_id=NEW)

    await bound.inbound("water them")
    bound.fake.verdicts["k1"] = {"status": "delivered"}
    await _until(lambda: (p := bound.m._pending.get("pw")) is not None and p.armed_at is not None)
    await asyncio.sleep(0.02)
    now = datetime.now(timezone.utc).isoformat()
    copy = world.transcript(NEW, origin=OLD if copies == 1 else NEWER, said=(T1, T2, T3, now))
    await app_module._on_log_activity(replace(_turn_end(world, copy, NEW), text="watered, both of them", timestamp=now, dedup_key=now))
    await asyncio.to_thread(_stop, world, bound, monkeypatch, copy, "watered, both of them")
    await _until(lambda: _said(bound, "watered, both of them"))
    await asyncio.sleep(0.1)
    assert _count(bound, "watered, both of them") == 1 and not _said(bound, "missed")
    status = app_module._pane_activity["pw"]
    assert (status["event_type"], status["text"]) == ("turn_complete", "watered, both of them")


# ── the chat's question, when the pane is restarted on another account ──────────

@pytest.mark.parametrize("told", ["by the window", "by its first activity"])
@pytest.mark.parametrize("ended", ["mid turn", "its text still to come"])
async def test_the_chats_question_is_answered_by_the_restarted_pane(env: Env, told, ended) -> None:  # noqa: F811
    env.store.set_verbosity("pane-1", "replies")
    await env.inbound("water them")
    env.fake.verdicts["k1"] = {"status": "delivered"}
    await _until(lambda: (p := env.m._pending.get("pane-1")) is not None and p.armed_at is not None)
    if ended == "its text still to come":
        env.m.on_pane_activity("pane-1", {"event_type": "turn_complete", "text": "", "source": "hook",
                                          "ts_monotonic": env.clock() + 1e-6})
    env.m.on_pane_activity("pane-1", None)
    env.fake.aliases["pane-1"] = "pane-2"
    if told == "by the window":
        assert (await env.m.rebind("pane-1", "pane-2"))["ok"]
    env.turn_complete("pane-2", "watered, both of them")
    await _until(lambda: _said(env, "watered, both of them"))
    # Only that one: what the pane does next was not asked for by the chat.
    env.turn_complete("pane-2", "went on with something else")
    await asyncio.sleep(0.1)
    assert _count(env, "watered, both of them") == 1 and not _said(env, "went on with something else")


@pytest.mark.parametrize("gone", ["unlinked", "a run nobody in the chat started"])
async def test_a_run_that_is_not_the_chats_is_not_carried_over(env: Env, gone) -> None:  # noqa: F811
    if gone == "unlinked":
        await env.inbound("water them")
        env.fake.verdicts["k1"] = {"status": "delivered"}
        await _until(lambda: (p := env.m._pending.get("pane-1")) is not None and p.armed_at is not None)
    env.store.set_verbosity("pane-1", "replies")
    env.m.on_pane_activity("pane-1", None)
    if gone == "unlinked":
        await env.m.unbind("pane-1")
    env.fake.aliases["pane-1"] = "pane-2"
    await env.m.rebind("pane-1", "pane-2")
    env.turn_complete("pane-2", "words for nobody")
    await asyncio.sleep(0.1)
    assert not _said(env, "words for nobody") and env.m._left_runs == {}


async def test_a_run_is_not_carried_over_to_a_chat_that_has_another_pane_by_now(env: Env) -> None:  # noqa: F811
    env.store.set_verbosity("pane-1", "replies")
    await env.inbound("water them")
    env.fake.verdicts["k1"] = {"status": "delivered"}
    await _until(lambda: (p := env.m._pending.get("pane-1")) is not None and p.armed_at is not None)
    env.m.on_pane_activity("pane-1", None)
    env.store.bind("pane-9", env.store.bindings()[0].location(), verbosity="replies")
    env.turn_complete("pane-1", "words for nobody")
    await asyncio.sleep(0.1)
    assert not _said(env, "words for nobody")


async def test_a_block_written_to_the_chat_is_sent_whoever_asked_and_after_a_restart_too(env: Env) -> None:  # noqa: F811
    env.store.set_verbosity("pane-1", "replies")
    # Nobody in the chat asked: another pane's message started this turn.
    env.turn_complete("pane-1", "---MSG-START--- to: telegram:alice\nfirst\n---MSG-END---\nand words for the other pane")
    await _until(lambda: _said(env, "first"))
    env.m.on_pane_activity("pane-1", None)
    env.fake.aliases["pane-1"] = "pane-2"
    env.turn_complete("pane-2", "---MSG-START--- to: telegram:alice\nsecond\n---MSG-END---")
    await _until(lambda: _said(env, "second"))
    assert _count(env, "first") == _count(env, "second") == 1 and not _said(env, "words for the other pane")


LOST = "這則回覆沒能送出"


@pytest.fixture
def late_off(bound, monkeypatch):  # noqa: F811
    monkeypatch.setattr(app_module, "_SEND_LATE_REPLIES", False)
    monkeypatch.setattr(app_module, "_HOOK_NEAR_S", 0.3, raising=False)
    held: list[tuple] = []
    server_link._link._on_held_back = lambda *a: held.append(a)
    return held


async def _marked(world) -> str:  # noqa: F811
    """The pane's conversation is noted as copied; when its copy says something after that."""
    world.mark(now=True)
    await asyncio.sleep(0.02)
    return datetime.now(timezone.utc).isoformat()


async def _known_by_the_window(world, copy, text: str, **more) -> None:  # noqa: F811
    """A turn of the copy ends while it is not known whose it is; then the window asks."""
    other = world.transcript(NEWER, origin=OLD)
    await app_module._on_log_activity(replace(_turn_end(world, copy, NEW), text=text, **more))
    other.unlink()
    assert (await _reopen(world))["session_id"] == NEW


async def test_with_late_replies_off_the_chat_and_the_phone_are_told_once_that_one_was_not_sent(bound: Env, late_off, world) -> None:  # noqa: F811
    now = await _marked(world)
    copy = world.transcript(NEW, origin=OLD, said=(now,))
    await _known_by_the_window(world, copy, REPLY, timestamp=now)
    await app_module._on_log_activity(replace(_turn_end(world, copy, NEW), text=REPLY, timestamp=now, dedup_key="again"))
    await _until(lambda: _said(bound, LOST))
    await asyncio.sleep(0.1)
    assert _count(bound, LOST) == 1 and _count(bound, "the plants are watered") == 0
    assert world.phone == [] and set((p, s, *to) for p, s, to in late_off) == {("pw", NEW, "mobile:p1")}


async def test_with_late_replies_off_a_chat_waiting_for_its_answer_is_told(bound: Env, late_off, world) -> None:  # noqa: F811
    await bound.inbound("water them")
    bound.fake.verdicts["k1"] = {"status": "delivered"}
    await _until(lambda: (p := bound.m._pending.get("pw")) is not None and p.armed_at is not None)
    await asyncio.sleep(0.02)
    now = await _marked(world)
    await _known_by_the_window(world, world.transcript(NEW, origin=OLD, said=(now,)), "watered, both of them", timestamp=now)
    await _until(lambda: _said(bound, LOST))
    await asyncio.sleep(0.1)
    assert _count(bound, LOST) == 1 and _count(bound, "watered, both of them") == 0
    assert "pw" not in bound.m._pending and late_off == []


async def test_with_late_replies_off_a_turn_for_nobody_in_the_chat_says_nothing(bound: Env, late_off, world) -> None:  # noqa: F811
    now = await _marked(world)
    await _known_by_the_window(world, world.transcript(NEW, origin=OLD, said=(now,)), "watered, both of them", timestamp=now)
    await _settled()
    await asyncio.sleep(0.1)
    assert not _said(bound, LOST) and not _said(bound, "watered") and late_off == []


@pytest.mark.parametrize("first", ["the log", "the hook"])
async def test_with_late_replies_off_what_a_hook_says_just_now_still_goes_out(bound: Env, late_off, world, monkeypatch, first) -> None:  # noqa: F811
    monkeypatch.setattr(app_module, "_HOOK_NEAR_S", 10.0, raising=False)
    await bound.inbound("water them")
    bound.fake.verdicts["k1"] = {"status": "delivered"}
    await _until(lambda: (p := bound.m._pending.get("pw")) is not None and p.armed_at is not None)
    await asyncio.sleep(0.02)
    now = datetime.now(timezone.utc).isoformat()
    copy = world.transcript(NEW, origin=OLD, said=(T1, now))
    end = replace(_turn_end(world, copy, NEW), text=REPLY, timestamp=now)
    if first == "the log":
        await app_module._on_log_activity(end)
    await asyncio.to_thread(_stop, world, bound, monkeypatch, copy, REPLY)
    if first == "the hook":
        await app_module._on_log_activity(end)
    await _until(lambda: _said(bound, "the plants are watered"))
    await asyncio.sleep(0.1)
    assert _count(bound, "the plants are watered") == 1 and not _said(bound, LOST)
    assert world.phone == [("pw", REPLY)] and late_off == []


@pytest.mark.parametrize("asked", ["since that turn", "before it ended"])
async def test_words_held_back_are_not_the_answer_to_a_question_asked_since(env: Env, asked) -> None:  # noqa: F811
    env.store.set_verbosity("pane-1", "replies")
    await env.inbound("water them")
    env.fake.verdicts["k1"] = {"status": "delivered"}
    await _until(lambda: (p := env.m._pending.get("pane-1")) is not None and p.armed_at is not None)
    armed = env.m._pending["pane-1"].armed_at
    # Its hook told the turn is over, not what it said.
    env.m.on_pane_activity("pane-1", {"event_type": "turn_complete", "text": "", "source": "hook", "ts_monotonic": env.clock() + 1e-6})
    env.m.on_pane_activity("pane-1", {"event_type": "turn_complete", "text": "", "source": "log", "held_back": {"session": NEW, "to": []},
                                      "ts_monotonic": armed - 5 if asked.startswith("since") else env.clock() + 1e-6})
    env.m.on_pane_activity("pane-1", {"event_type": "turn_complete", "text": "watered, both of them", "source": "log",
                                      "ts_monotonic": env.clock() + 1e-6})
    if asked.startswith("since"):
        await _until(lambda: _said(env, "watered, both of them"))
        await asyncio.sleep(0.1)
        assert not _said(env, LOST)
    else:
        await _until(lambda: _said(env, LOST))


async def test_a_phone_is_told_once_for_each_conversation() -> None:
    told: list[tuple] = []
    link = SimpleNamespace(_held_told=set(), _spawn=lambda _c: None, _tell_reply_lost=lambda *a: told.append(a))
    for session in (NEW, NEW, NEWER):
        server_link.ServerLink._on_held_back(link, "pw", session, ["mobile:p1"])
    assert told == [("pw", NEW, "mobile:p1"), ("pw", NEWER, "mobile:p1")]


@pytest.mark.parametrize("went", [True, False])
async def test_a_phone_that_could_not_be_told_is_told_at_the_next_one(went) -> None:
    async def language(_seams) -> str:
        return "zh-TW"

    async def publish(*_a) -> dict:
        return {"ok": went}

    link = SimpleNamespace(_held_told={(NEW, "mobile:p1")}, _seams=lambda: None,
                           _mobile_prompt_language=language, publish_mobile_reply=publish)
    await server_link.ServerLink._tell_reply_lost(link, "pw", NEW, "mobile:p1")
    assert ((NEW, "mobile:p1") in link._held_told) is went


async def test_a_chat_that_could_not_be_told_is_told_at_the_next_one(bound: Env, late_off, monkeypatch) -> None:
    went = iter([False, True])
    asked: list = []

    async def tell(loc) -> bool:
        asked.append(loc)
        return next(went)

    monkeypatch.setattr(bound.m, "_tell_reply_lost", tell)
    for _ in range(3):
        bound.m._tell_held_back("pw", {"held_back": {"session": NEW, "to": ["telegram:alice"]}}, None)
        await asyncio.sleep(0.05)
    assert len(asked) == 2


@pytest.mark.parametrize("reader", ["the chat", "the phone", "the other panes"])
async def test_with_late_replies_off_a_short_first_turn_read_before_its_hook_still_goes_out(bound: Env, late_off, world, monkeypatch, reader) -> None:  # noqa: F811
    monkeypatch.setattr(app_module, "_HOOK_NEAR_S", 10.0, raising=False)
    if reader == "the chat":
        await bound.inbound("water them")
        bound.fake.verdicts["k1"] = {"status": "delivered"}
        await _until(lambda: (p := bound.m._pending.get("pw")) is not None and p.armed_at is not None)
        await asyncio.sleep(0.02)
    now = await _marked(world)
    copy = world.transcript(NEW, origin=OLD, said=(now,))
    end = replace(_turn_end(world, copy, NEW), text=REPLY, timestamp=now)
    # Read in one go: the prompt tells whose the copy is, and the end is right behind it.
    await app_module._on_log_activity(replace(end, event_type="agent_active", detail="user", text="water them", dedup_key="0"))
    assert world.record().session_id == NEW
    await app_module._on_log_activity(end)
    await asyncio.sleep(0.05)
    await asyncio.to_thread(_stop, world, bound, monkeypatch, copy, REPLY)
    await _settled()
    await asyncio.sleep(0.1)
    if reader == "the chat":
        assert _count(bound, "the plants are watered") == 1 and not _said(bound, LOST)
    elif reader == "the phone":
        assert world.phone == [("pw", REPLY)] and late_off == []
    else:
        told = [e["payload"] for e in world.events if e["type"] == "agent.activity" and e["payload"].get("timestamp") == now]
        assert [e["text"] for e in told if e["event_type"] == "turn_complete"] == [REPLY]
        assert not any("held_back_text" in e for e in told)


MID = "---MSG-START--- to: telegram:alice\nthe cans are full\n---MSG-END---\n---MSG-START--- to: mobile:p1\nstill at it\n---MSG-END---"


async def _two_halves(world, now: str, *, between=(), second: bool = True, rode: str = MID):  # noqa: F811
    """A turn end written in two lines, both before the pane was known: the thinking, then the words."""
    copy = world.transcript(NEW, origin=OLD, said=(now,))
    end = replace(_turn_end(world, copy, NEW), text=REPLY, timestamp=now, turn_msgs=rode, dedup_key="2")
    active = replace(end, event_type="agent_active", detail="user", text="water them", turn_msgs="", dedup_key="0")
    await app_module._on_log_activity(active)
    assert world.record().session_id == NEW
    await app_module._on_log_activity(replace(end, text="", turn_msgs=MID, dedup_key="1"))
    for detail in between:
        await app_module._on_log_activity(replace(active, detail=detail, text="", dedup_key=detail))
    if second:
        await app_module._on_log_activity(end)
    return copy


# "" : a stop_hook_summary written between the halves makes the reader drop what the first had.
@pytest.mark.parametrize("rode", [MID, ""])
async def test_with_late_replies_off_a_turn_end_in_two_lines_goes_out_once_by_its_words(bound: Env, late_off, world, monkeypatch, rode) -> None:  # noqa: F811
    monkeypatch.setattr(app_module, "_HOOK_NEAR_S", 10.0)
    now, began = await _marked(world), time.monotonic()
    copy = await _two_halves(world, now, between=("assistant",), rode=rode)
    await asyncio.to_thread(_stop, world, bound, monkeypatch, copy, REPLY)
    await _settled()
    await _until(lambda: _said(bound, "the plants are watered"))
    await asyncio.sleep(0.1)
    assert time.monotonic() - began < 5
    assert _count(bound, "the plants are watered") == 1 and not _said(bound, LOST)
    assert world.phone == [("pw", f"{MID}\n\n{REPLY}")] and late_off == []
    told = [e["payload"] for e in world.events if e["type"] == "agent.activity" and e["payload"].get("timestamp") == now]
    assert [e["text"] for e in told if e["event_type"] == "turn_complete"] == [REPLY]
    assert not any("held_back_text" in e for e in told)


@pytest.mark.parametrize("next_turn", [True, False])
async def test_with_late_replies_off_a_turn_that_never_got_words_is_told_of_by_its_messages(bound: Env, late_off, world, monkeypatch, next_turn) -> None:  # noqa: F811
    monkeypatch.setattr(app_module, "_HOOK_NEAR_S", 10.0 if next_turn else 0.3)
    # The log went on with the next turn: its words are no second half of this one's.
    await _two_halves(world, await _marked(world), between=("user",) if next_turn else (), second=False)
    if not next_turn:
        assert not _said(bound, LOST) and late_off == []
    began = time.monotonic()
    await _settled()
    assert time.monotonic() - began < 5
    await _until(lambda: _said(bound, LOST))
    await asyncio.sleep(0.1)
    assert _count(bound, LOST) == 1 and late_off == [("pw", NEW, ["mobile:p1"])]
    assert _count(bound, "the cans are full") == 0 and world.phone == []


async def test_with_late_replies_off_a_first_half_read_before_the_pane_is_reopened_waits_for_the_second(bound: Env, late_off, world, monkeypatch) -> None:  # noqa: F811
    monkeypatch.setattr(app_module, "_HOOK_NEAR_S", 10.0)
    now = await _marked(world)
    copy = world.transcript(NEW, origin=OLD, said=(now,))
    await _known_by_the_window(world, copy, "", timestamp=now, turn_msgs=MID)
    await asyncio.sleep(0.2)
    assert not _said(bound, LOST) and late_off == []
    await app_module._on_log_activity(replace(_turn_end(world, copy, NEW), text=REPLY, timestamp=now, turn_msgs=MID, dedup_key="2"))
    await asyncio.to_thread(_stop, world, bound, monkeypatch, copy, REPLY)
    await _settled()
    await _until(lambda: _said(bound, "the plants are watered"))
    await asyncio.sleep(0.1)
    assert _count(bound, "the plants are watered") == 1 and not _said(bound, LOST) and late_off == []


# A "user" record between them: the next turn, whose words do not take the messages of this one along.
@pytest.mark.parametrize("between, told", [("assistant", True), ("user", False)])
async def test_with_late_replies_off_both_halves_read_before_the_pane_is_known_count_as_one(bound: Env, late_off, world, between, told) -> None:  # noqa: F811
    now = await _marked(world)
    copy = world.transcript(NEW, origin=OLD, said=(now,))
    end = replace(_turn_end(world, copy, NEW), timestamp=now)
    other = world.transcript(NEWER, origin=OLD)
    await app_module._on_log_activity(replace(end, text="", turn_msgs=MID, dedup_key="1"))
    await app_module._on_log_activity(replace(end, event_type="agent_active", detail=between, text="", dedup_key="0"))
    await app_module._on_log_activity(replace(end, text="---MSG-START--- to: boss\nall done\n---MSG-END---", dedup_key="2"))
    other.unlink()
    assert (await _reopen(world))["session_id"] == NEW
    await _settled()
    await asyncio.sleep(0.1)
    assert late_off == ([("pw", NEW, ["mobile:p1"])] if told else []) and world.phone == []


async def test_with_late_replies_off_what_is_read_again_after_a_restart_is_not_told_to_be_lost(bound: Env, late_off, world, monkeypatch) -> None:  # noqa: F811
    started = time.time() - 60
    monkeypatch.setattr(app_module, "PROCESS_START_S", started)
    at = datetime.fromtimestamp(started - 30, timezone.utc).isoformat()
    world.attribution.register_pane("pw", vendor="claude", cwd=str(world.ws), workspace_path=str(world.ws), explicit_session_id=NEW)
    path = world.transcript(NEW, origin=OLD, said=(at,))
    items = [{"text": MID, "timestamp": at}]
    await app_module._on_log_activity(replace(_turn_end(world, path, NEW), text=REPLY, turn_msgs=MID, turn_msg_items=items, timestamp=at))
    await _settled()
    await asyncio.sleep(0.1)
    # The window alone is told, of all of it: it says that this may have been sent.
    told = [e["payload"] for e in world.events if e["type"] == "agent.activity"][-1]
    assert (told.get("held_back_text"), told.get("held_back_items"), told.get("held_back_untold")) == (REPLY, items, True)
    assert not _said(bound, LOST) and not _said(bound, "watered") and world.phone == [] and late_off == []


async def test_with_late_replies_off_what_a_hook_said_long_before_the_pane_was_known_is_not_sent(bound: Env, late_off, world, monkeypatch) -> None:  # noqa: F811
    now = await _marked(world)
    copy = world.transcript(NEW, origin=OLD, said=(now,))
    other = world.transcript(NEWER, origin=OLD)
    await app_module._on_log_activity(replace(_turn_end(world, copy, NEW), text=REPLY, timestamp=now))
    await asyncio.to_thread(_token_stop, world, monkeypatch, copy, token="nobody", text=REPLY)
    monkeypatch.setattr(app_module, "_PTY_OWNERS", {})
    await asyncio.sleep(0.5)
    other.unlink()
    assert (await _reopen(world))["session_id"] == NEW
    await _until(lambda: _said(bound, LOST))
    await asyncio.sleep(0.1)
    assert _count(bound, "the plants are watered") == 0 and world.phone == []
    assert late_off == [("pw", NEW, ["mobile:p1"])]
