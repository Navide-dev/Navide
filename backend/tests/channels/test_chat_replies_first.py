"""What answers the chat goes before the pane's activity waiting for it, and the status
message never holds up a reply while the platform limits the bot."""

from __future__ import annotations

import asyncio
import logging
import re
import time

import pytest

from agent_team_backend.channels import manager as mgr_mod
from agent_team_backend.channels import notices
from agent_team_backend.channels.base import ChannelSendError, Location
from agent_team_backend.channels.manager import MSG_INTERRUPTED, MSG_WORKING
from agent_team_backend.channels.mirror import Outbox

from .fake_telegram import FakeBotApi
from .test_manager import (  # noqa: F401 — fixtures and helpers shared with the manager suite
    Env, _armed, _awaiting, _is_prompt, _relay_id, _relay_posted, _said, _until, env, fast_timers,
)
from .test_mirror import _set_verbosity
from .test_telegram_adapter import _adapter, api  # noqa: F401 — fixture

LOC = Location("telegram", "default", "-100", "50")


class Wire:
    """An outbox at Telegram's 20 a minute, on a clock that only its own waits move."""

    def __init__(self, *, burst: int = 1, fail: str = "") -> None:
        self.now, self.sent, self.fail = 0.0, [], fail
        self.box = Outbox(self._send, per_min=20, burst=burst, clock=lambda: self.now, sleep=self._sleep)

    async def _send(self, text: str, buttons=None) -> list[str]:
        await asyncio.sleep(0)
        if text == self.fail:
            raise RuntimeError("platform said no")
        self.sent.append((self.now, text))
        return [f"id-{text}"]

    async def _sleep(self, seconds: float) -> None:
        self.now += seconds
        for _ in range(5):  # let whoever waits put something in the queue
            await asyncio.sleep(0)

    def flood(self, n: int) -> None:
        for i in range(n):  # an owner each, so none is merged into the one before
            self.box.post(f"activity {i}", f"pane-{i}", level="full")

    async def until_sent(self, n: int) -> None:
        while len(self.sent) < n:
            await asyncio.sleep(0)

    @property
    def texts(self) -> list[str]:
        return [text for _, text in self.sent]


# --- the queue -----------------------------------------------------------------------


async def test_a_reply_behind_200_activity_messages_takes_the_next_turn() -> None:
    wire = Wire()
    wire.flood(200)
    await wire.until_sent(3)
    reply = asyncio.ensure_future(wire.box.submit("reply", first=True))
    assert await reply == ["id-reply"]
    assert wire.texts.index("reply") <= 4  # one may have been on the wire already
    await wire.box._task
    # Nothing was lost, and the activity kept its order.
    assert [t for t in wire.texts if t != "reply"] == [f"activity {i}" for i in range(200)]


async def test_replies_keep_their_order() -> None:
    wire = Wire()
    wire.flood(5)
    replies = [asyncio.ensure_future(wire.box.submit(f"r{i}", first=True)) for i in range(4)]
    await asyncio.gather(*replies)
    assert [t for t in wire.texts if t.startswith("r")] == ["r0", "r1", "r2", "r3"]


async def test_nothing_goes_between_the_parts_of_a_long_reply() -> None:
    wire = Wire()
    wire.flood(20)
    long = asyncio.ensure_future(wire.box.submit_parts(["p1", "p2", "p3"], first=True))
    await wire.until_sent(2)
    other = asyncio.ensure_future(wire.box.submit("another reply", first=True))
    assert await long == ([["id-p1"], ["id-p2"], ["id-p3"]], None)
    await other
    at = wire.texts.index("p1")
    assert wire.texts[at:at + 4] == ["p1", "p2", "p3", "another reply"]


async def test_a_reply_waits_out_a_long_result_that_has_started() -> None:
    wire = Wire()
    long = asyncio.ensure_future(wire.box.submit_parts(["p1", "p2", "p3"]))
    await wire.until_sent(1)
    reply = asyncio.ensure_future(wire.box.submit("reply", first=True))
    await asyncio.gather(long, reply)
    assert wire.texts == ["p1", "p2", "p3", "reply"]


async def test_a_part_that_fails_stops_the_rest_of_its_message_only() -> None:
    wire = Wire(fail="p2")
    long = asyncio.ensure_future(wire.box.submit_parts(["p1", "p2", "p3"], first=True))
    after = asyncio.ensure_future(wire.box.submit("after", first=True))
    sent, exc = await long
    assert sent == [["id-p1"]] and "platform said no" in str(exc)
    await after
    assert wire.texts == ["p1", "after"]


async def test_the_limit_of_20_a_minute_holds_with_replies_going_first() -> None:
    wire = Wire(burst=5)
    wire.flood(60)
    replies = [asyncio.ensure_future(wire.box.submit(f"r{i}", first=True)) for i in range(20)]
    await asyncio.gather(*replies)
    await wire.box._task
    times = [at for at, _ in wire.sent]
    assert len(times) == 80
    for start in times:  # the burst, then one every 3 s: as before
        assert sum(1 for at in times if start <= at < start + 60) <= 25
    assert times[-1] >= (80 - 5) * 3 - 1e-6


async def test_lowering_the_level_takes_out_what_it_hides_and_keeps_the_rest() -> None:
    wire = Wire()
    wire.box.post("sent", "a", level="full")
    await wire.until_sent(1)
    wire.box.post("delegation", "b", level="full")
    working = asyncio.ensure_future(wire.box.submit("working", "c", level="standard"))
    result = asyncio.ensure_future(wire.box.submit("result", "d", level="minimal"))
    reply = asyncio.ensure_future(wire.box.submit("reply", first=True))
    wire.box.post("topic opened", "e")
    await asyncio.sleep(0)
    wire.box.drop_hidden("minimal")
    assert await working == []  # whoever waits for it is not left waiting
    await asyncio.gather(result, reply)
    await wire.box._task
    assert "delegation" not in wire.texts and "working" not in wire.texts
    assert {"reply", "result", "topic opened"} <= set(wire.texts)


# --- through the manager ----------------------------------------------------------------


def _flood(env: Env, n: int = 200) -> None:
    env.tg.rate_per_min = 600  # type: ignore[attr-defined] — 10 a second: 200 take 20 s
    for i in range(n):
        env.m.mirror.post(LOC, f"activity {i}", f"pane-x{i}", level="full")


async def test_a_command_and_the_message_after_it_are_answered_during_a_flood(env: Env) -> None:
    _flood(env)
    await env.inbound("/verbosity", wait=False)
    await env.inbound("stop", wait=False)
    await _until(lambda: _said(env, MSG_INTERRUPTED))  # the first command did not hold up the second
    level = notices.text("zh-TW", "verbosity_now", level="完整")
    assert _said(env, level)
    assert sum(t.count("activity ") for t in env.tg.texts()) < 50


async def test_the_reply_to_the_chat_passes_the_results_nobody_there_asked_for(env: Env) -> None:
    await _armed(env)
    _flood(env)
    env.turn_complete("pane-1", "the answer")
    await _until(lambda: _said(env, "the answer"))
    env.turn_complete("pane-1", "typed at the computer")  # no message of the chat's: waits its turn
    await asyncio.sleep(0.5)
    assert not _said(env, "typed at the computer")
    # An MSG block is written to the chat, whoever started the turn.
    env.turn_complete("pane-1", "---MSG-START--- to: telegram:alice re: k1\nfor the chat\n---MSG-END---")
    await _until(lambda: _said(env, "for the chat"))
    assert not _said(env, "typed at the computer")


async def test_verbosity_in_the_chat_clears_the_waiting_activity(env: Env) -> None:
    _set_verbosity(env, "full")
    _flood(env)
    await env.inbound("/verbosity replies")
    seen = sum(t.count("activity ") for t in env.tg.texts())
    await asyncio.sleep(0.5)
    assert sum(t.count("activity ") for t in env.tg.texts()) <= seen + 1
    assert not env.m.mirror._outboxes[LOC.key()]._activity


# --- under a rate limit ---------------------------------------------------------------------


def _limited_edits(env: Env, retry_after: float, times: int = 10_000) -> list[bool]:
    """Status edits meet a rate limit the first ``times`` times; the ``wait`` each was asked with."""
    asked: list[bool] = []
    real = env.tg.edit_text

    async def edit(loc, message_id, text, *, wait=True):  # noqa: ANN001
        asked.append(wait)
        if len(asked) <= times:
            if wait:
                await asyncio.sleep(retry_after)  # what the adapter does when it may wait
            raise ChannelSendError("rate limited", retryable=True, retry_after=retry_after)
        await real(loc, message_id, text)

    env.tg.edit_text = edit  # type: ignore[method-assign]
    return asked


async def test_a_limited_status_edit_does_not_hold_up_the_reply(env: Env) -> None:
    await _armed(env)
    asked = _limited_edits(env, 60)
    began = time.monotonic()
    env.turn_complete("pane-1", "the answer")
    await _until(lambda: _said(env, "the answer"))
    assert time.monotonic() - began < 3
    assert asked and not any(asked)


async def test_the_status_message_still_ends_as_done_after_the_limit(env: Env, monkeypatch) -> None:
    monkeypatch.setattr(mgr_mod, "STATUS_YIELD_S", 0.05)
    monkeypatch.setattr(mgr_mod, "STATUS_EDIT_EVERY_S", 60.0)
    await _armed(env)
    status_id = str(env.tg.texts().index(MSG_WORKING) + 1)
    _limited_edits(env, 0.05, times=2)
    env.turn_complete("pane-1", "the answer")
    await _until(lambda: any(mid == status_id and t.startswith("✅ 完成（") for mid, t in env.tg.edits))
    assert _said(env, "the answer")


async def test_stop_and_a_cards_answer_are_not_held_up_by_the_limit(env: Env) -> None:
    asked = _limited_edits(env, 60)
    await _awaiting(env)
    await _until(lambda: any(_is_prompt(t) for t in env.tg.texts()) and _relay_posted(env))
    began = time.monotonic()
    await env.inbound(f"yes {_relay_id(env)}")
    assert _said(env, "✅ 已送出：允許")
    await env.inbound("stop")
    assert _said(env, MSG_INTERRUPTED)
    assert time.monotonic() - began < 3
    assert asked


async def test_telegram_status_calls_yield_and_the_wait_is_logged_once(api: FakeBotApi, caplog) -> None:  # noqa: F811
    api.fail("editMessageText", 429, "Too Many Requests: retry after 1", retry_after=1)
    ad = _adapter(api)
    loc = Location("telegram", "default", "424242")
    with caplog.at_level(logging.INFO, logger="agent_team_backend.channels.telegram"):
        with pytest.raises(ChannelSendError) as limited:
            await ad.edit_text(loc, "9", "words of the pane", wait=False)
        assert 0 < (limited.value.retry_after or 0) <= 1
        with pytest.raises(ChannelSendError):
            await ad.send_typing(loc)
        assert api.calls_of("sendChatAction") == []  # not even asked while the limit lasts
        api.fail("sendMessage", 429, "Too Many Requests: retry after 1", retry_after=1)
        assert await ad.send_text(loc, "the reply")  # waits it out, as before
    await asyncio.sleep(0.1)
    await ad.edit_text(loc, "9", "later", wait=False)
    said = [r.getMessage() for r in caplog.records if "rate limited" in r.getMessage()]
    assert said == ["telegram: rate limited: editMessageText, waiting 1s"]
    assert not re.search(r"424242|words of the pane|the reply|http|bot", "\n".join(said))
