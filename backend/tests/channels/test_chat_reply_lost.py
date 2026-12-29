"""A reply that does not reach its chat: sent once more when it is sure that it did not go
out, never when it may have, and the chat is told when it will not come. Driven through the
real log sink, with the pane bound to the chat at "full"."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from agent_team_backend import agent_messaging, hook_drain
from agent_team_backend import app as app_module
from agent_team_backend.channels import manager as mgr_mod
from agent_team_backend.channels import adapter_runtime, feishu, matrix, media, telegram
from agent_team_backend.channels.base import ChannelSendError
from agent_team_backend.log_readers.base import ActivityEvent

from .test_manager import Env, _until, env, fast_timers  # noqa: F401 - shared fixtures
from .test_outbound_retry import GROUP, Wall, wall  # noqa: F401 - shared fixture
from .test_share_notify import LINK_ID, URL

BODY = "a word for the chat"
BLOCK = f"---MSG-START--- to: telegram:alice\n{BODY}\n---MSG-END---"
BOT = ("telegram", "default")

# The environment may be borrowed: be sure that it is this tree's code that is tested.
assert Path(app_module.__file__).resolve().parents[1] == Path(__file__).resolve().parents[2]


class Window:
    """The pane's window: nothing waits to be handed over."""

    async def send_json(self, data: dict[str, Any]) -> None:
        hook_drain.resolve_drain(str(data["payload"]["request_id"]), {"envelope": ""})


async def _log(event_type: str, detail: str, text: str) -> None:
    await app_module._on_log_activity(ActivityEvent(
        vendor="claude", event_type=event_type, cwd="/ws/alpha", session_id="s-1", file_path="/logs/s-1.jsonl",
        dedup_key=event_type, timestamp=datetime.now(UTC).isoformat(), detail=detail, text=text))


@pytest.fixture
def turn(env: Env, monkeypatch) -> Any:  # noqa: F811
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
    agent_messaging.register("pane-1", "worker", "/ws/alpha", agent_key="claude", owner=Window())

    async def run() -> None:
        await _log("agent_active", "user", "say a word to the chat")
        await asyncio.sleep(0.03)
        await _log("turn_complete", "end_turn", BLOCK)
        await asyncio.sleep(0.2)

    yield run
    reset()


class Line:
    """The bot's line: how sending ``BODY`` goes, and every time that it was tried."""

    def __init__(self, env: Env, monkeypatch) -> None:  # noqa: F811
        self.fails: BaseException | None = None
        self.tries = 0
        send = env.tg.send_text

        async def send_text(loc, text, **kwargs):
            if BODY in text:
                self.tries += 1
                if self.fails is not None:
                    raise self.fails
            return await send(loc, text, **kwargs)

        monkeypatch.setattr(env.tg, "send_text", send_text)


@pytest.fixture
def line(env: Env, monkeypatch) -> Line:  # noqa: F811
    return Line(env, monkeypatch)


NOT_SENT = ChannelSendError("connect failed", retryable=True)
REFUSED = ChannelSendError("not like this")
REFUSED.refused = True
MAYBE_SENT = ChannelSendError("timed out")


async def _later(env: Env, wall: Wall, seconds: float = 61.0) -> None:  # noqa: F811
    """The next time what was kept is looked at."""
    wall.t += seconds
    await env.m.outbound.run_due()


def _got(env: Env) -> int:  # noqa: F811
    return sum(BODY in text for text in env.tg.texts())


async def _told(env: Env) -> int:  # noqa: F811
    return env.tg.texts().count(media.text(await env.m._lang(), "reply.lost"))


async def test_a_reply_while_the_bot_was_away_goes_out_once_when_it_is_back(
        env: Env, wall: Wall, turn, line: Line) -> None:  # noqa: F811
    bot = env.m._adapters.pop(BOT)
    await turn()
    for _ in range(12):  # waiting for the bot is not a try, however often
        await _later(env, wall)
    env.m._adapters[BOT] = bot
    env.tg.status.connected = False
    await _later(env, wall)
    assert line.tries == 0
    env.tg.status.connected = True
    for _ in range(3):
        await _later(env, wall)
    assert (_got(env), line.tries, await _told(env)) == (1, 1, 0)


async def test_a_reply_that_did_not_leave_goes_out_once_later(
        env: Env, wall: Wall, turn, line: Line) -> None:  # noqa: F811
    line.fails = NOT_SENT
    await turn()
    line.fails = None
    for _ in range(3):
        await _later(env, wall)
    assert (_got(env), line.tries, await _told(env)) == (1, 2, 0)


@pytest.mark.parametrize("again", [NOT_SENT, MAYBE_SENT], ids=["not-sent", "maybe-sent"])
async def test_it_is_sent_once_more_and_never_again(
        env: Env, wall: Wall, turn, line: Line, again) -> None:  # noqa: F811
    line.fails = NOT_SENT
    await turn()
    line.fails = again
    for _ in range(4):
        await _later(env, wall, 600)
    assert (_got(env), line.tries, await _told(env)) == (0, 2, 1)


async def test_a_reply_that_may_have_gone_is_not_sent_later_and_the_chat_is_told(
        env: Env, wall: Wall, turn, line: Line) -> None:  # noqa: F811
    line.fails = MAYBE_SENT
    await turn()
    assert line.tries == 1  # not at once either, in the words of the whole turn
    line.fails = None
    for _ in range(3):
        await _later(env, wall)
    assert (_got(env), line.tries, await _told(env)) == (0, 1, 1)


def _pieces(env: Env, monkeypatch, start: str, fails: BaseException) -> list[str]:  # noqa: F811
    """The first message that starts with ``start`` ends in ``fails``. Returns the first
    character of every message that was tried from here on."""
    send, tried = env.tg.send_text, []

    async def send_text(loc, text, **kwargs):
        tried.append(text[0])
        if text.startswith(start) and tried.count(start) == 1:
            raise fails
        return await send(loc, text, **kwargs)

    monkeypatch.setattr(env.tg, "send_text", send_text)
    return tried


LONG = "\n".join(c * 3900 for c in "abc")  # three messages


def _to_chat(*bodies: str) -> str:
    return "\n".join(f"---MSG-START--- to: telegram:alice\n{body}\n---MSG-END---" for body in bodies)


async def test_a_long_reply_cut_off_where_it_may_have_gone_is_not_started_over(
        env: Env, wall: Wall, monkeypatch) -> None:  # noqa: F811
    tried = _pieces(env, monkeypatch, "b", MAYBE_SENT)
    await env.m._send_reply(mgr_mod._Pending(loc=GROUP), _to_chat(LONG))
    for _ in range(3):
        await _later(env, wall)
    assert tried[:2] == ["a", "b"] and not set(tried[2:]) & set("abc") and await _told(env) == 1


async def test_the_messages_after_one_that_may_have_gone_still_go(
        env: Env, monkeypatch) -> None:  # noqa: F811
    tried = _pieces(env, monkeypatch, "x", MAYBE_SENT)
    await env.m._send_reply(mgr_mod._Pending(loc=GROUP), _to_chat("x one", "y two", "z three"))
    assert tried[:3] == ["x", "y", "z"] and tried.count("x") == 1 and await _told(env) == 1


async def test_a_long_reply_refused_part_way_goes_on_from_there(
        env: Env, monkeypatch) -> None:  # noqa: F811
    tried = _pieces(env, monkeypatch, "b", REFUSED)
    await env.m._send_reply(mgr_mod._Pending(loc=GROUP), "Intro line\n" + _to_chat(LONG, "z last"))
    assert tried[:4] == ["a", "b", "b", "c"] and tried.count("a") == 1
    assert sum("z last" in text for text in env.tg.texts()) == 1 and await _told(env) == 0


async def test_a_long_reply_that_cannot_be_kept_is_not_started_over(
        env: Env, monkeypatch) -> None:  # noqa: F811
    def full(*_args, **_kwargs) -> None:
        raise OSError("the disk is full")

    tried = _pieces(env, monkeypatch, "b", NOT_SENT)
    monkeypatch.setattr(env.m.store, "add_outbound", full)
    await env.m._send_reply(mgr_mod._Pending(loc=GROUP), _to_chat(LONG))
    assert tried == ["a", "b", "b", "c"]


async def test_a_reply_of_files_only_is_not_said_to_be_lost_for_an_earlier_one(
        env: Env, monkeypatch) -> None:  # noqa: F811
    sent: list[list[str]] = []

    async def send_files(_pending, paths) -> None:
        sent.append(paths)

    monkeypatch.setattr(env.m, "_send_attachments", send_files)
    pending = mgr_mod._Pending(loc=GROUP)
    pending.unsure = True  # how the reply before it ended
    await env.m._send_reply(pending, _to_chat(f"{media.ATTACH_MARKER} /ws/alpha/a.png"))
    assert (sent, await _told(env)) == ([["/ws/alpha/a.png"]], 0)


async def test_a_chat_is_told_once_for_all_that_was_lost(env: Env, wall: Wall) -> None:  # noqa: F811
    bot = env.m._adapters.pop(BOT)
    for n in range(4):
        await env.m._send_reply(mgr_mod._Pending(loc=GROUP), f"{BODY} {n}")
        await _later(env, wall, 7)
    await _later(env, wall, 3601)
    env.m._adapters[BOT] = bot
    for _ in range(5):
        await _later(env, wall, 20)
    assert (_got(env), await _told(env), env.store.outbound_count()) == (0, 1, 0)


@pytest.mark.parametrize(("errors", "retryable"), [
    ([httpx.ReadError("cut")] + [httpx.ConnectError("no net")] * 9, False),
    ([httpx.ConnectError("no net")] * 9, True),
], ids=["cut-then-no-net", "no-net"])
async def test_a_call_that_may_have_gone_once_is_never_surely_not_sent(errors, retryable) -> None:
    left = list(errors)

    class Client:
        async def request(self, *_args, **_kwargs):
            raise left.pop(0)

    async def no_wait(_seconds: float) -> None:
        pass

    with pytest.raises(ChannelSendError, match="connect failed") as failed:
        await adapter_runtime.send_request(Client(), "PUT", "/x", idempotent=True, sleep=no_wait)
    assert failed.value.retryable is retryable


CUT = httpx.ReadError("cut")
NO_NET = [httpx.ConnectError("no net")] * 9
OLD_TOKEN = (200, {"code": 99991663, "msg": "invalid token"})
TOO_MANY = [(200, {"code": 230020, "msg": "too many"})] * 9


def _answers(monkeypatch, bot, *steps) -> None:
    """The platform's answers to ``bot``, in order: an error, or a status and its body."""
    left = list(steps)

    class Client:
        async def request(self, *_args, **_kwargs):
            step = left.pop(0)
            if isinstance(step, Exception):
                raise step
            return httpx.Response(step[0], json=step[1])

    async def no_wait(_seconds: float) -> None:
        pass

    monkeypatch.setitem(adapter_runtime.send_request.__kwdefaults__, "sleep", no_wait)
    monkeypatch.setattr(bot, "_http", Client)


@pytest.mark.parametrize(("steps", "retryable", "refused"), [
    ([CUT, OLD_TOKEN, *NO_NET], False, False),
    ([CUT, *TOO_MANY], False, False),
    ([OLD_TOKEN, *NO_NET], True, False),
    (TOO_MANY, False, True),
], ids=["cut-then-no-net", "cut-then-too-many", "no-net", "too-many"])
async def test_feishu_remembers_that_a_try_may_have_gone(monkeypatch, steps, retryable, refused) -> None:
    bot = feishu.FeishuAdapter("app", "x" * 8, rate_limit_wait_s=0)
    bot._token, bot._token_expires_at = "t" * 8, float("inf")
    _answers(monkeypatch, bot, *steps)
    with pytest.raises(ChannelSendError) as failed:
        await bot._send_one(GROUP, BODY)
    assert (failed.value.retryable, failed.value.refused) == (retryable, refused)


@pytest.mark.parametrize("code", [401, 403])
@pytest.mark.parametrize("cut", [True, False], ids=["cut", "at-once"])
async def test_matrix_remembers_that_a_try_may_have_gone(monkeypatch, cut, code) -> None:
    bot = matrix.MatrixAdapter("http://127.0.0.1:1", "x" * 8)
    _answers(monkeypatch, bot, *([CUT] if cut else []), (code, {"error": "no"}))
    with pytest.raises(ChannelSendError) as failed:
        await bot._send_event("!room:x", {"body": BODY})
    assert (failed.value.retryable, failed.value.refused) == (False, not cut)


@pytest.mark.parametrize(("code", "refused"), [(400, True), (403, True), (408, False), (500, False), (502, False)])
async def test_only_a_plain_no_from_the_platform_counts_as_refused(monkeypatch, code, refused) -> None:
    bot = telegram.TelegramAdapter("1:" + "x" * 8)

    async def answer(*_args, **_kwargs):
        raise telegram.TelegramApiError(code, "an answer")

    monkeypatch.setattr(bot, "_call", answer)
    with pytest.raises(ChannelSendError) as failed:
        await bot._send_call("sendMessage", {})
    assert (failed.value.refused, failed.value.retryable) == (refused, False)


async def test_the_chat_is_told_later_when_it_could_not_be_told_then(
        env: Env, wall: Wall, turn, monkeypatch) -> None:  # noqa: F811
    send = env.tg.send_text

    async def refuse(*_args, **_kwargs):
        raise MAYBE_SENT

    monkeypatch.setattr(env.tg, "send_text", refuse)
    await turn()
    await _later(env, wall)
    monkeypatch.setattr(env.tg, "send_text", send)
    for _ in range(4):
        await _later(env, wall, 600)
    assert (_got(env), await _told(env)) == (0, 1)


async def test_a_reply_too_old_is_not_sent_and_the_chat_is_told(
        env: Env, wall: Wall, turn, line: Line) -> None:  # noqa: F811
    bot = env.m._adapters.pop(BOT)
    await turn()
    await _later(env, wall, 3601)
    env.m._adapters[BOT] = bot
    for _ in range(3):
        await _later(env, wall)
    assert (_got(env), line.tries, await _told(env)) == (0, 0, 1)


async def test_a_reply_stopped_half_way_through_its_second_try_is_not_sent_again(
        env: Env, wall: Wall, turn, line: Line) -> None:  # noqa: F811
    line.fails = NOT_SENT
    await turn()
    line.fails = asyncio.CancelledError()  # the app closes while it is on its way
    with pytest.raises(asyncio.CancelledError):
        await _later(env, wall)
    line.fails = None
    for _ in range(3):
        await _later(env, wall)
    assert (_got(env), line.tries, await _told(env)) == (0, 2, 1)


async def test_only_the_pieces_that_did_not_go_are_sent_later(
        env: Env, wall: Wall, monkeypatch) -> None:  # noqa: F811
    send, failed = env.tg.send_text, []

    async def second_fails(loc, text, **kwargs):
        if text.startswith("b") and not failed:
            failed.append(text)
            raise NOT_SENT
        return await send(loc, text, **kwargs)

    monkeypatch.setattr(env.tg, "send_text", second_fails)
    before = len(env.tg.sent)
    await env.m._send_reply(mgr_mod._Pending(loc=GROUP), "\n".join(c * 3900 for c in "abc"))
    for _ in range(3):
        await _later(env, wall)
    assert failed and [text[0] for text in env.tg.texts()[before:]] == ["a", "b", "c"]


async def test_nothing_is_sent_later_for_a_bot_the_user_turned_off(
        env: Env, wall: Wall, turn, line: Line) -> None:  # noqa: F811
    await env.m.set_enabled("telegram", False)
    await turn()
    assert env.store.outbound_count() == 0


async def test_nothing_is_sent_later_to_a_chat_unbound_since(
        env: Env, wall: Wall, turn, line: Line) -> None:  # noqa: F811
    line.fails = NOT_SENT
    await turn()
    assert env.store.outbound_count() == 1
    line.fails = None
    env.store.unbind("pane-1")
    await _later(env, wall)
    assert (_got(env), await _told(env), env.store.outbound_count()) == (0, 0, 0)


async def test_a_listener_that_fails_does_not_keep_the_reply_from_the_chat(
        env: Env, turn, monkeypatch) -> None:  # noqa: F811
    heard: list[str] = []

    def first(_pane_id, entry) -> None:
        heard.append("first")
        raise RuntimeError("another listener")

    def chat(pane_id, entry) -> None:
        heard.append("chat")
        env.m.on_pane_activity(pane_id, entry)

    monkeypatch.setattr(app_module, "pane_activity_listeners", [first, chat])
    await turn()
    await _until(lambda: _got(env) == 1)
    assert heard[:2] == ["first", "chat"]
    heard.clear()
    app_module.forget_pane_activity("pane-1")  # a pane that closes is told to all of them too
    assert heard == ["first", "chat"]


async def test_a_share_link_in_why_the_second_try_failed_is_not_logged(
        env: Env, wall: Wall, turn, line: Line, caplog) -> None:  # noqa: F811
    line.fails = NOT_SENT
    await turn()
    line.fails = ChannelSendError(f"cannot send {URL}")
    await _later(env, wall)
    assert "failed again" in caplog.text and LINK_ID not in caplog.text
