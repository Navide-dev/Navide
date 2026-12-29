"""A turn a Stop hook started ends like a typed one: the pane reads as finished,
with its words, and an MSG block it wrote for a chat reaches that chat once.

A blocked Stop's own turn end is written to the conversation log too, and read
later. Told apart by age alone, the end of the turn that Stop started was taken
for it whenever it was read before the next Stop went through: the pane stayed
"working" and the words were dropped. Driven through the real Stop endpoint and
log sink, with a chat bound to the pane.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from agent_team_backend import agent_messaging, hook_auth, hook_drain, push_delivery, server_link, ws_handlers
from agent_team_backend import app as app_module
from agent_team_backend.log_readers.base import ActivityEvent

from .test_manager import Env, _delivered, _said, _until, env, fast_timers  # noqa: F401 — shared fixtures


def _block(body: str) -> str:
    return f"---MSG-START--- to: telegram:alice\n{body}\n---MSG-END---"


def _now() -> str:
    return datetime.now(UTC).isoformat()


class Pane:
    """A Claude pane bound to the chat: its Stop hook, its log, its window's queue."""

    def __init__(self, env: Env, http: httpx.AsyncClient) -> None:  # noqa: F811
        self.env, self.http = env, http
        self.queued: list[str] = []
        self.on_ask: Any = None  # what happens while the Stop hook waits for the window

    async def send_json(self, data: dict[str, Any]) -> None:
        if self.on_ask is not None:
            ask, self.on_ask = self.on_ask, None
            await ask()
        envelope = self.queued.pop(0) if self.queued else ""
        hook_drain.resolve_drain(str(data["payload"]["request_id"]), {"envelope": envelope})

    async def log_end(self, text: str, written: str = "", turn_msgs: str = "") -> None:
        await app_module._on_log_activity(ActivityEvent(
            vendor="claude", event_type="turn_complete", cwd="/ws/alpha", session_id="s-1",
            file_path="/logs/s-1.jsonl", dedup_key=text, timestamp=written or _now(),
            detail="end_turn", text=text, turn_msgs=turn_msgs,
        ))

    async def stop(self, text: str) -> bool:
        """The Stop hook fires; True when it was handed a message to go on with."""
        resp = await self.http.post("/hooks/claude", headers={"X-Agent-Team-Event": "stop"}, json={
            "session_id": "s-1", "cwd": "/ws/alpha", "last_assistant_message": text})
        assert resp.status_code == 200
        await asyncio.sleep(0.03)  # the next turn is written later, on Windows' 15.6 ms clock too
        return bool(resp.content)

    def state(self) -> tuple[str, str]:
        entry = app_module.pane_activity("pane-1")
        assert entry is not None
        return entry["event_type"], entry["text"]

    async def posted_once(self, *bodies: str) -> None:
        def count(body: str) -> int:
            return sum(body in text for text in self.env.tg.texts())

        await _until(lambda: all(count(body) for body in bodies))
        await asyncio.sleep(0.1)  # a second copy would be on its way
        assert [count(body) for body in bodies] == [1] * len(bodies)


@pytest.fixture
async def pane(env: Env, monkeypatch) -> Any:  # noqa: F811
    async def broadcast(_event, **_kwargs) -> None:
        pass

    def reset() -> None:
        agent_messaging._reset_for_test()
        hook_drain._reset_for_test()
        app_module.forget_pane_activity("pane-1")

    reset()
    monkeypatch.setattr(app_module, "broadcast", broadcast)
    monkeypatch.setattr(app_module.attribution, "pane_for_session", lambda _sid: ("pane-1", "/ws/alpha", ""))
    monkeypatch.setattr(app_module.attribution, "attribute", lambda _usage: SimpleNamespace(
        pane_id="pane-1", workspace_path="/ws/alpha", stage_id=None))
    monkeypatch.setattr(app_module, "pane_activity_listeners", [env.m.on_pane_activity])
    monkeypatch.setattr(app_module, "hook_reply_listeners", [env.m.on_hook_reply])
    env.m._seams = replace(env.m._seams, hook_stopped_at=hook_drain.stopped_at)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app_module.app),
                                 base_url="http://127.0.0.1",
                                 headers={hook_auth.HEADER: hook_auth.token()}) as http:
        owner = Pane(env, http)
        agent_messaging.register("pane-1", "worker", "/ws/alpha", agent_key="claude", owner=owner)
        yield owner
    reset()


def _level(env: Env, level: str) -> None:  # noqa: F811
    env.store.set_verbosity("pane-1", level)


def _delegated(env: Env, level: str) -> None:  # noqa: F811
    """Another pane's message goes in: from "minimal" up the chat watches that turn."""
    if level != "replies":
        env.m._begin_run("pane-1", env.m.mirror.route("pane-1"))


async def _started_by_a_stop_hook(pane: Pane, level: str) -> None:
    _level(pane.env, level)
    pane.queued = ["[Navide MSG] from: planner\ntell the chat"]
    await pane.log_end("first answer")
    assert await pane.stop("first answer")
    _delegated(pane.env, level)
    await asyncio.sleep(0.03)


LEVELS = pytest.mark.parametrize("level", ["replies", "full"])


@LEVELS
async def test_a_typed_turn(pane: Pane, level: str) -> None:
    _level(pane.env, level)
    await pane.log_end(_block("ONE"))
    assert not await pane.stop(_block("ONE"))
    assert pane.state() == ("turn_complete", _block("ONE"))
    await pane.posted_once("ONE")


@LEVELS
async def test_a_turn_that_woke_an_idle_pane(pane: Pane, level: str) -> None:
    """The background hook wakes an idle pane: the Stop before it was not blocked."""
    _level(pane.env, level)
    await pane.log_end("first answer")
    assert not await pane.stop("first answer")
    _delegated(pane.env, level)
    await pane.log_end(_block("TWO"))
    assert not await pane.stop(_block("TWO"))
    assert pane.state() == ("turn_complete", _block("TWO"))
    await pane.posted_once("TWO")


@LEVELS
async def test_a_turn_that_woke_a_pane_just_moved_to_another_chat(pane: Pane, level: str, monkeypatch) -> None:
    """The pane was bound to another chat, then a message woke it."""
    monkeypatch.setattr(app_module, "get_terminals", lambda: SimpleNamespace(live_session_ids_for_pane=lambda _p: []))

    async def taken(_pane_id: str, _text: str) -> tuple[bool, str]:
        return True, ""

    monkeypatch.setattr(push_delivery, "deliver", taken)
    await pane.log_end("first answer")
    assert not await pane.stop("first answer")
    await pane.env.m.unbind("pane-1")
    bound = await pane.env.m.bind("pane-1", "api", "telegram", "existing", "-100", "60", verbosity=level)
    assert bound["ok"]
    assert (await ws_handlers._push_and_announce("pane-1", "tell the chat"))[1]
    assert pane.state()[0] == "agent_active"
    _delegated(pane.env, level)
    await asyncio.sleep(0.03)
    await pane.log_end(_block("TWO"))
    assert not await pane.stop(_block("TWO"))
    assert pane.state() == ("turn_complete", _block("TWO"))
    await pane.posted_once("TWO")
    assert [loc.thread_id for loc, text in pane.env.tg.sent if "TWO" in text] == ["60"]


@LEVELS
async def test_a_stop_hook_turn_whose_log_end_is_read_after_its_stop(pane: Pane, level: str) -> None:
    await _started_by_a_stop_hook(pane, level)
    written = _now()
    assert not await pane.stop(_block("TWO"))
    await pane.log_end(_block("TWO"), written)
    assert pane.state() == ("turn_complete", _block("TWO"))
    await pane.posted_once("TWO")


@LEVELS
async def test_a_stop_hook_turn_whose_log_end_is_read_before_its_stop(pane: Pane, level: str) -> None:
    await _started_by_a_stop_hook(pane, level)
    await pane.log_end(_block("TWO"))
    assert not await pane.stop(_block("TWO"))
    assert pane.state() == ("turn_complete", _block("TWO"))
    await pane.posted_once("TWO")


@LEVELS
async def test_a_stop_hook_turn_whose_own_stop_never_arrives(pane: Pane, level: str) -> None:
    await _started_by_a_stop_hook(pane, level)
    await pane.log_end(_block("TWO"))
    assert pane.state() == ("turn_complete", _block("TWO"))
    await pane.posted_once("TWO")


@LEVELS
async def test_a_log_end_read_while_its_stop_asks_the_window(pane: Pane, level: str) -> None:
    await _started_by_a_stop_hook(pane, level)
    written = _now()
    pane.on_ask = lambda: pane.log_end(_block("TWO"), written)
    assert not await pane.stop(_block("TWO"))
    assert pane.state()[0] == "turn_complete"
    await pane.posted_once("TWO")


@LEVELS
async def test_a_turn_read_while_its_stop_asks_the_window_keeps_its_words(pane: Pane, level: str) -> None:
    """Nothing was waiting, so the pane stopped: who asks for its state gets the words."""
    _level(pane.env, level)
    text, written = _block("WORDS"), _now()
    pane.on_ask = lambda: pane.log_end(text, written)
    assert not await pane.stop(text)
    assert pane.state() == ("turn_complete", text)
    await pane.posted_once("WORDS")


async def test_such_a_turn_the_chat_asked_for_is_answered_once(pane: Pane) -> None:
    await pane.env.inbound("go")
    await _delivered(pane.env)
    await asyncio.sleep(0.03)
    text, written = _block("ASKED"), _now()
    pane.on_ask = lambda: pane.log_end(text, written)
    assert not await pane.stop(text)
    assert pane.state() == ("turn_complete", text)
    await pane.posted_once("ASKED")
    assert "pane-1" not in pane.env.m._pending


async def test_such_a_turn_that_was_handed_a_message_is_still_working(pane: Pane) -> None:
    pane.queued = ["another pane's message"]
    written = _now()
    pane.on_ask = lambda: pane.log_end("some words", written)
    assert await pane.stop("some words")
    assert pane.state() == ("agent_active", "")


@pytest.mark.parametrize("said", ["other words", "", None])
async def test_words_that_are_not_the_ones_the_stop_hook_carries_are_not_taken(pane: Pane, said: Any) -> None:
    written = _now()
    pane.on_ask = lambda: pane.log_end("an earlier turn's words", written)
    assert not await pane.stop(said)
    assert pane.state() == ("turn_complete", "")


@pytest.mark.parametrize("read", ["before", "during", "after"])
async def test_three_short_turns_in_a_row_each_reach_the_chat_once(pane: Pane, read: str) -> None:
    """``read``: when each turn's log end is read, next to that turn's own Stop."""
    _level(pane.env, "replies")
    pane.queued = ["second", "third", "fourth"]
    await pane.log_end("first answer")
    assert await pane.stop("first answer")
    for body, goes_on in (("TWO", True), ("THREE", True), ("FOUR", False)):
        text, written = _block(body), _now()
        if read == "before":
            await pane.log_end(text, written)
        elif read == "during":
            pane.on_ask = lambda text=text, written=written: pane.log_end(text, written)
        assert await pane.stop(text) is goes_on
        assert pane.state()[0] == ("agent_active" if goes_on else "turn_complete")
        if read == "after":
            await pane.log_end(text, written)
            assert pane.state()[0] == ("agent_active" if goes_on else "turn_complete")
    await pane.posted_once("TWO", "THREE", "FOUR")


@pytest.mark.parametrize("read", ["during", "after"])
async def test_a_blocked_turn_the_chat_asked_for_is_answered_once(pane: Pane, read: str) -> None:
    await pane.env.inbound("go")
    await _delivered(pane.env)
    await asyncio.sleep(0.03)
    pane.queued = ["another pane's message"]
    text, written = _block("ASKED"), _now()
    if read == "during":
        pane.on_ask = lambda: pane.log_end(text, written)
    assert await pane.stop(text)
    if read == "after":
        await pane.log_end(text, written)
    assert pane.state()[0] == "agent_active"
    await pane.posted_once("ASKED")


async def test_plain_words_of_a_blocked_turn_reach_a_chat_that_follows_everything(pane: Pane) -> None:
    _level(pane.env, "full")
    pane.queued = ["another pane's message"]
    written = _now()
    assert await pane.stop("just some words")
    await pane.log_end("just some words", written)
    assert pane.state()[0] == "agent_active"
    await pane.posted_once("just some words")


@pytest.mark.parametrize("read", ["during", "after"])
async def test_a_message_that_went_in_as_the_turn_stopped_keeps_its_own_answer(pane: Pane, read: str) -> None:
    """The next message's run is armed before the blocked turn's words are dealt with:
    they are posted once, and do not answer it."""
    env, written = pane.env, _now()
    _level(env, "full")
    pane.queued = ["the next message"]

    async def ask() -> None:
        if read == "during":
            await pane.log_end("the turn before", written)
        await asyncio.sleep(0.03)
        _delegated(env, "full")

    pane.on_ask = ask
    assert await pane.stop("the turn before")
    run = env.m._pending["pane-1"]
    if read == "after":
        await pane.log_end("the turn before", written)
    await pane.posted_once("the turn before")
    assert env.m._pending.get("pane-1") is run
    assert not await pane.stop("its own answer")
    await pane.posted_once("the turn before", "its own answer")
    assert "pane-1" not in env.m._pending


@pytest.mark.parametrize("asked", [False, True])
@pytest.mark.parametrize("first_half", ["before", "after"])
async def test_the_words_of_a_blocked_turn_stamped_after_its_stop(pane: Pane, first_half: str, asked: bool) -> None:
    """A turn end written in two lines, the words last: still the blocked turn's end."""
    if asked:
        await pane.env.inbound("go")
        await _delivered(pane.env)
        await asyncio.sleep(0.03)
    pane.queued = ["another pane's message"]
    written = _now()
    if first_half == "before":
        await pane.log_end("", written)
    assert await pane.stop(_block("WORDS"))
    if first_half == "after":
        await pane.log_end("", written)
    await pane.log_end(_block("WORDS"))
    assert pane.state()[0] == "agent_active"
    await pane.posted_once("WORDS")


@pytest.mark.parametrize("read", ["during", "after"])
async def test_a_blocked_turn_s_block_for_a_phone_reaches_it_once(pane: Pane, monkeypatch, read: str) -> None:
    told: list[tuple[str, str]] = []
    monkeypatch.setattr(server_link, "_link", SimpleNamespace(_on_turn_end=lambda p, t: told.append((p, t))))
    monkeypatch.setattr(server_link, "_listener_loop", asyncio.get_running_loop())
    monkeypatch.setattr(app_module, "pane_activity_listeners", [server_link._on_pane_activity])
    pane.queued = ["another pane's message"]
    text, written = "---MSG-START--- to: mobile:Pixel\nhello\n---MSG-END---", _now()
    if read == "during":
        pane.on_ask = lambda: pane.log_end(text, written)
    assert await pane.stop(text)
    if read == "after":
        await pane.log_end(text, written)
    await asyncio.sleep(0.03)
    assert told == [("pane-1", text)]


async def test_a_blocked_turn_s_end_read_long_after_its_stop(pane: Pane, monkeypatch) -> None:
    """A lagging reader brings it once the mark's age limit is past: still that turn's
    end, so the pane is not called idle and the next message keeps its own answer."""
    monkeypatch.setattr(hook_drain, "SUPERSEDED_TURN_END_S", 0.0)
    _level(pane.env, "full")
    pane.queued = ["the next message"]
    written = _now()
    assert await pane.stop("the turn before")
    _delegated(pane.env, "full")
    run = pane.env.m._pending["pane-1"]
    await pane.log_end("the turn before", written)
    assert pane.state()[0] == "agent_active"
    await pane.posted_once("the turn before")
    assert pane.env.m._pending.get("pane-1") is run


async def test_words_stamped_after_the_next_message_went_in_are_still_the_turn_before_s(pane: Pane) -> None:
    """The next message is in before the blocked turn's words are stamped: neither the
    hook nor the log may leave them to the other."""
    _level(pane.env, "full")
    pane.queued = ["the next message"]

    async def ask() -> None:
        await asyncio.sleep(0.03)
        _delegated(pane.env, "full")

    pane.on_ask = ask
    assert await pane.stop("the turn before")
    run = pane.env.m._pending["pane-1"]
    await pane.log_end("the turn before")
    assert pane.state()[0] == "agent_active"
    await pane.posted_once("the turn before")
    assert pane.env.m._pending.get("pane-1") is run


async def test_a_chat_s_question_confirmed_as_the_turn_stops_is_answered(pane: Pane) -> None:
    """Nothing was handed over, so the run armed meanwhile is this turn's own: a chat
    that only gets replies would not hear plain words from the log."""
    _level(pane.env, "replies")
    await pane.env.inbound("go")
    written = _now()

    async def ask() -> None:
        await pane.log_end("the answer", written)
        await asyncio.sleep(0.03)
        await _delivered(pane.env)

    pane.on_ask = ask
    assert not await pane.stop("the answer")
    await pane.posted_once("the answer")


@pytest.mark.parametrize("level,text", [("full", "the answer"), ("replies", _block("the answer"))])
async def test_such_an_answer_the_log_already_posted_is_not_posted_again(pane: Pane, level: str, text: str) -> None:
    _level(pane.env, level)
    await pane.env.inbound("go")
    written = _now()

    async def ask() -> None:
        await pane.log_end(text, written)
        await asyncio.sleep(0.03)
        await _delivered(pane.env)

    pane.on_ask = ask
    assert not await pane.stop(text)
    await pane.posted_once("the answer")
    assert "pane-1" not in pane.env.m._pending
    # Its status message is not left at "working".
    await _until(lambda: any(said.startswith("✅") for _, said in pane.env.tg.edits))


@pytest.mark.parametrize("read", ["during", "after"])
async def test_the_answer_to_a_question_handed_over_then_is_posted_in_the_same_last_words(pane: Pane, read: str) -> None:
    """The turn before told the chat something and closed with the words the answer
    closes with too: what was posted of it says nothing about the answer."""
    env, written = pane.env, _now()
    _level(env, "replies")
    await env.inbound("go")
    pane.queued = ["go"]

    async def ask() -> None:
        await pane.log_end("all done", written, _block("a note"))
        await asyncio.sleep(0.03)
        await _delivered(env)

    if read == "during":
        pane.on_ask = ask
    assert await pane.stop("all done")
    if read == "after":
        await ask()
    await pane.posted_once("a note")
    assert not _said(env, "all done")
    await asyncio.sleep(0.03)
    written = _now()
    assert not await pane.stop("all done")
    await pane.log_end("all done", written)
    await pane.posted_once("a note", "all done")


async def test_a_later_turn_with_the_same_words_ends_once_the_mark_is_old(pane: Pane, monkeypatch) -> None:
    """Its own Stop never arrives: the same words hold the pane only so long."""
    pane.queued = ["another pane's message"]
    assert await pane.stop("got it")
    await pane.log_end("got it")
    assert pane.state()[0] == "agent_active"
    monkeypatch.setattr(hook_drain, "SUPERSEDED_TURN_END_S", 0.0)
    await pane.log_end("got it")
    assert pane.state() == ("turn_complete", "got it")
