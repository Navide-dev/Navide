"""A pane still parked on a prompt whose chat card ran out (or was never sent) gets a new
card as soon as the user does something in its chat: a message, a press on the old card,
/pending. The old card and anything written before the new one never answer it, nothing is
pressed for the user, and only a CLI with no keys to press is said to need the computer."""

from __future__ import annotations

import asyncio
import dataclasses
import json
import re
import time
from types import SimpleNamespace

import httpx
import pytest

from agent_team_backend.channels import adapter_runtime, held, inbound, notices, relay
from agent_team_backend.channels import manager as mgr_mod
from agent_team_backend.channels.base import AdapterStatus, InboundAttachment, InboundMessage, Location
from agent_team_backend.channels.dingtalk import DingTalkAdapter
from agent_team_backend.channels.discord import DiscordAdapter
from agent_team_backend.channels.feishu import FeishuAdapter
from agent_team_backend.channels.imessage import IMessageAdapter
from agent_team_backend.channels.matrix import MatrixAdapter
from agent_team_backend.channels.mattermost import MattermostAdapter
from agent_team_backend.channels.plugin_bridge import PluginChannelAdapter
from agent_team_backend.channels.slack import SlackAdapter
from agent_team_backend.channels.telegram import TelegramAdapter
from agent_team_backend.db import Database
from agent_team_backend.guard import runtime
from agent_team_backend.guard.store import GuardStore

from .fake_platform import FakeHttp, Resp
from .test_manager import Env, _until, clocked, env, fast_timers  # noqa: F401
from .test_relay_guard import HIGH

ASK = "are you stuck?"
LOC = Location("telegram", "default", "-100", "50")
DM = Location("telegram", "default", "7", "")
MENU = ["Resume from summary", "Resume in full", "Do not ask again"]
OTHER_MENU = ["Keep", "Discard"]
LOCAL_ONLY = notices.text("zh-TW", "awaiting_local")
EXPIRED = notices.text("zh-TW", "relay_expired")
CHANGED = notices.text("zh-TW", "relay_prompt_changed")
AWAITING = {"exists": True, "busy": True, "display_status": "awaiting"}
IDLE = {"exists": True, "busy": False, "display_status": "idle"}


def _cards(env: Env) -> list[relay.RelayRequest]:
    """Every card made since _spy, in order."""
    return env.cards  # type: ignore[attr-defined]


def _spy(env: Env) -> None:
    """Also has the fake chat say, as Telegram does, which of two messages came first: by ``ts``."""
    env.cards = []  # type: ignore[attr-defined]
    create = env.m.relay.create

    def spied(*args, **kw):
        request = create(*args, **kw)
        env.cards.append(request)  # type: ignore[attr-defined]
        return request

    env.m.relay.create = spied

    def written_after(message_id: str, msg: InboundMessage) -> bool | None:
        card = next((c for c in _cards(env) if c.message_id == message_id), None)
        return msg.ts > card.sent_at if card is not None else None

    env.tg.written_after = written_after


def _park(env: Env, options: list[str] = MENU, prompt: str = "How should this resume?", agent: str = "claude") -> None:
    env.fake.states["pane-1"] = dict(AWAITING)
    env.fake.kind, env.fake.prompt, env.fake.options, env.fake.agent = "permission", prompt, list(options), agent
    env.fake.awaiting_extra = {"command": "\n".join([prompt, *options])}  # the whole box


async def _expired_card(env: Env, clock, loc: Location = LOC, **menu) -> relay.RelayRequest:
    """A card was sent and ran out; the pane never left its menu."""
    _spy(env)
    _park(env, **menu)
    await env.m.relay_pane_menu("pane-1", loc)
    clock.t += relay.REQUEST_TTL_S + 1
    [old] = _cards(env)
    assert old.message_id
    return old


def _into_pane(env: Env) -> list[str]:
    return [text for _pane, text, _who in env.fake.delivered]


def _buttons_since(env: Env, start: int) -> list[str]:
    return [cb for t in env.tg.texts()[start:] for _label, cb in env.tg.buttons.get(t, [])]


def _msg(text: str, *, ts: float | None = None, sender: str = "7", chat: str = "-100", thread: str = "50",
         mid: str = "x1", platform: str = "telegram") -> InboundMessage:
    return InboundMessage(platform=platform, account="default", chat_id=chat, thread_id=thread, sender_id=sender,
                          sender_name="alice", text=text, message_id=mid, is_direct=chat == "7",
                          ts=time.time() if ts is None else ts)


# --- a message after the card ran out -------------------------------------------------


async def test_a_message_gets_a_new_card_and_goes_in_once_it_is_answered(clocked) -> None:
    env, clock = clocked
    old = await _expired_card(env, clock)
    start = len(env.tg.sent)
    await env.inbound(ASK)
    [_, new] = _cards(env)
    said = env.tg.texts()[start:]
    assert new.id in said[0] and "Resume in full" in said[0]  # the card first
    assert said[1].startswith("📥") and len(said) == 2
    assert not any(LOCAL_ONLY in t for t in said)
    pressed = _buttons_since(env, start)
    assert f"nv1:{new.id}:2" in pressed and not any(old.id in cb for cb in pressed)
    assert env.fake.answers == []  # nothing is pressed for the user
    await env.inbound("", callback=f"nv1:{new.id}:2")
    assert env.fake.answers == [("pane-1", {"kind": "question", "option": 2})]
    env.fake.states["pane-1"] = dict(IDLE)
    await _until(lambda: ASK in _into_pane(env))
    await env.m.wait_idle()
    assert _into_pane(env).count(ASK) == 1


async def test_a_message_kept_earlier_gets_a_new_card_too(clocked) -> None:
    # Sent in by itself (after a wake, a login), it does not pass what an inbound message
    # passes first, where a card past its time is dropped as well.
    env, clock = clocked
    old = await _expired_card(env, clock)
    start = len(env.tg.sent)
    msg = _msg(ASK, mid="kept")
    await env.m._deliver(msg, env.m._binding_for(msg), "pane-1", fresh=False)
    pressed = _buttons_since(env, start)
    assert not any(old.id in cb for cb in pressed)
    assert len(_cards(env)) == 2 and f"nv1:{_cards(env)[-1].id}:2" in pressed
    assert _into_pane(env) == []


async def test_several_messages_share_one_new_card_and_go_in_in_order(clocked) -> None:
    env, clock = clocked
    await _expired_card(env, clock)
    for text in ("one", "two", "three"):
        await env.inbound(text)
    [_, new] = _cards(env)
    assert env.m.relay.get(new.id) is new  # still good
    env.fake.states["pane-1"] = dict(IDLE)
    await _until(lambda: "three" in _into_pane(env))
    assert _into_pane(env) == ["one", "two", "three"]


async def test_two_paths_at_once_send_one_card(clocked) -> None:
    env, clock = clocked
    await _expired_card(env, clock)
    read = env.m._seams.awaiting_info

    async def slow(pane_id):
        await asyncio.sleep(0.1)
        return await read(pane_id)

    env.m._seams.awaiting_info = slow
    got = await asyncio.gather(env.m._ask_again(_msg("a", mid="a"), "pane-1"),
                               env.m._ask_again(_msg("b", mid="b"), "pane-1"))
    assert len(_cards(env)) == 2 and got[0] is got[1] is _cards(env)[-1]


@pytest.mark.parametrize("menu", [
    {"options": MENU, "agent": "claude"},
    {"options": ["[ ] Lint", "[ ] Test"], "agent": "claude"},  # several boxes
    {"options": ["Yes", "No"], "agent": "codex"},
    {"options": [], "agent": "aider", "prompt": "Run npm test? (Y)es/(N)o"},
    {"options": [], "agent": ""},
])
async def test_every_answerable_prompt_is_asked_again(clocked, menu) -> None:
    env, clock = clocked
    await _expired_card(env, clock, **menu)
    await env.inbound(ASK)
    assert len(_cards(env)) == 2
    assert not any(LOCAL_ONLY in t for t in env.tg.texts())


@pytest.mark.parametrize("platform", ["discord", "slack"])
async def test_other_platforms_too(clocked, platform) -> None:
    env, clock = clocked
    assert (await env.m.configure(platform, {}, {"token": "tok-B"}))["ok"]
    env.store.add_allow(platform, "7", "alice", 1)
    env.store.unbind("pane-1")
    env.store.bind("pane-1", Location(platform, "default", "-100", "50", "api"), verbosity="full")
    _spy(env)
    _park(env)
    await env.m.relay_pane_menu("pane-1", Location(platform, "default", "-100", "50"))
    clock.t += relay.REQUEST_TTL_S + 1
    await env.inbound(ASK, platform=platform)
    [_, new] = _cards(env)
    assert any(new.id in t for t in env.adapters[platform].texts())


async def test_a_pane_that_never_sent_a_card_sends_one(env: Env) -> None:
    _spy(env)
    _park(env)
    await env.inbound(ASK)
    assert len(_cards(env)) == 1
    assert not any(LOCAL_ONLY in t for t in env.tg.texts())


@pytest.mark.parametrize("text", [ASK, "1"])
async def test_only_a_cli_with_no_keys_to_press_needs_the_computer(env: Env, text) -> None:
    _spy(env)
    _park(env)
    env.fake.awaiting_extra = {"answerable": False}
    await env.inbound(text)
    assert _cards(env) == [] and LOCAL_ONLY in env.tg.texts()[-1]


async def test_a_card_that_cannot_be_sent_keeps_the_message_and_is_tried_again(clocked) -> None:
    env, clock = clocked
    await _expired_card(env, clock)
    send = env.m.mirror.send

    async def fails(*_a, owner="", **_kw):
        if owner:
            raise RuntimeError("send failed")
        return await send(*_a, **_kw)

    env.m.mirror.send = fails
    await env.inbound(ASK)
    assert env.tg.texts()[-1].startswith("📥") and LOCAL_ONLY not in env.tg.texts()[-1]
    assert env.m.relay._by_id == {}  # nothing that never arrived can be answered
    env.m.mirror.send = send
    await env.inbound("again")
    assert env.m.relay.get(_cards(env)[-1].id) is not None
    env.fake.states["pane-1"] = dict(IDLE)
    await _until(lambda: _into_pane(env) == [ASK, "again"])


async def test_a_prompt_cleared_meanwhile_sends_no_card_and_the_message_goes_in(clocked) -> None:
    env, clock = clocked
    await _expired_card(env, clock)
    read, calls = env.m._seams.awaiting_info, []

    async def clears(pane_id):
        calls.append(pane_id)
        info = await read(pane_id)
        if len(calls) == 2:  # the read the card would be made from
            env.fake.states["pane-1"] = dict(IDLE)
        return info

    env.m._seams.awaiting_info = clears
    await env.inbound(ASK)
    assert len(_cards(env)) == 1
    assert _into_pane(env) == [ASK]
    assert not any(t.startswith("📥") for t in env.tg.texts())


# --- what may answer the new card -------------------------------------------------------


@pytest.mark.parametrize("bare", ["1", "yes"])
async def test_a_bare_answer_counts_only_when_written_after_the_new_card(clocked, bare) -> None:
    env, clock = clocked
    menu = {} if bare == "1" else {"options": [], "agent": ""}
    await _expired_card(env, clock, **menu)
    before = time.time() - 5
    await env.m.handle_inbound(_msg(bare, ts=before, mid="b1"))  # brings the new card
    await env.m.handle_inbound(_msg(bare, ts=before + 1, mid="b2"))  # written before it, handled after
    await env.m.wait_idle()
    [_, new] = _cards(env)
    assert env.fake.answers == []
    assert new.id in env.tg.texts()[-1]  # told how to answer instead
    assert bare not in _into_pane(env) and not env.m._prompt_held.get("pane-1")
    new.sent_at -= 1  # it has been in the chat for a second
    await env.inbound(bare)
    assert len(env.fake.answers) == 1


async def test_an_early_bare_answer_is_not_typed_into_a_pane_that_moved_on(clocked) -> None:
    env, clock = clocked
    await _expired_card(env, clock)
    await env.inbound("/pending")
    [_, new] = _cards(env)
    env.fake.states["pane-1"] = dict(IDLE)  # answered at the computer; the card is still up
    await env.m.handle_inbound(_msg("1", ts=time.time() - 5))
    await env.m.wait_idle()
    assert env.m.relay.get(new.id) is new
    assert env.fake.answers == [] and _into_pane(env) == []


class _Platform:
    """A platform with a clock of its own (``skew`` s off this machine's), behind its real adapter:
    each message, the bot's or the user's, takes the next id and time as it is written."""

    def __init__(self, name: str, http: FakeHttp, skew: float) -> None:
        self.name, self.n, self.at = name, 100, float(int(time.time() + skew))
        self.sent_without_time = False
        self.adapter = {
            "telegram": lambda: TelegramAdapter("1:tg-bot-token", base_url=http.base_url),
            "discord": lambda: DiscordAdapter("discord-bot-token", base_url=http.base_url),
            "slack": lambda: SlackAdapter("xapp-1-app", "xoxb-bot", base_url=http.base_url),
            "mattermost": lambda: MattermostAdapter(http.base_url, "mm-bot-token"),
            "feishu": lambda: FeishuAdapter("cli_app", "app-secret", base_url=http.base_url),
        }[name]()
        if name == "discord":
            self.adapter._parents = {"50": "-100"}
        if name in ("slack", "feishu"):
            self.adapter._names = {"7": "alice"}
        http.route("POST", "/bot[^/]+/sendMessage", lambda _r: {"ok": True, "result": self._telegram()})
        http.route("POST", "/channels/50/messages", lambda _r: {"id": self._snowflake()})
        http.route("POST", "/chat.postMessage", lambda _r: {"ok": True, "ts": self._slack_ts()})
        http.route("POST", "/api/v4/posts", lambda _r: Resp(201, self._sent(self._post())))
        http.route("POST", "/open-apis/auth/v3/tenant_access_token/internal",
                   lambda _r: {"code": 0, "tenant_access_token": "t-1", "expire": 7200})
        http.route("POST", "/open-apis/im/v1/messages/50/reply", lambda _r: {"code": 0, "data": self._sent(self._feishu())})

    def _next(self) -> int:
        """Four messages to a second: Telegram's whole seconds cannot tell them apart."""
        self.n += 1
        self.at += 0.25
        return int(self.at * 1000)

    def _telegram(self) -> dict:
        at = self._next()
        return {"message_id": self.n, "date": at // 1000}

    def _snowflake(self) -> str:
        return str((self._next() - 1420070400000 << 22) + self.n)

    def _slack_ts(self) -> str:
        return f"{self._next() / 1000:.6f}"

    def _sent(self, answer: dict) -> dict:
        return {k: v for k, v in answer.items() if k != "create_at" and k != "create_time"} \
            if self.sent_without_time else answer

    def _post(self) -> dict:
        at = self._next()
        return {"id": f"post{self.n}", "create_at": at}

    def _feishu(self) -> dict:
        at = self._next()
        return {"message_id": f"om_{self.n}", "create_time": str(at)}

    def write(self, text: str):
        """The user writes ``text`` now; calling the result delivers it."""
        a = self.adapter
        if self.name == "telegram":
            message = {**self._telegram(), "text": text, "chat": {"id": -100, "type": "supergroup"},
                       "message_thread_id": 50, "is_topic_message": True, "from": {"id": 7, "first_name": "alice"}}
            return lambda: a._handle_update({"update_id": 1, "message": message})
        if self.name == "discord":
            message = {"id": self._snowflake(), "channel_id": "50", "guild_id": "g1", "content": text, "type": 0,
                       "author": {"id": "7", "username": "alice"}}
            return lambda: a._on_message(message)
        if self.name == "slack":
            message = {"type": "message", "channel": "-100", "channel_type": "channel", "user": "7", "text": text,
                       "thread_ts": "50", "ts": self._slack_ts()}
            return lambda: a._on_event(message)
        if self.name == "mattermost":
            message = {**self._post(), "channel_id": "-100", "root_id": "50", "user_id": "7", "message": text}
            return lambda: a._on_posted({"channel_type": "O", "sender_name": "@alice", "post": json.dumps(message)})
        message = {**self._feishu(), "chat_id": "-100", "chat_type": "group", "message_type": "text",
                   "root_id": "50", "thread_id": "omt_1", "content": json.dumps({"text": text})}
        return lambda: a._on_event({"header": {"event_type": "im.message.receive_v1"}, "event": {
            "sender": {"sender_id": {"open_id": "7"}, "sender_type": "user"}, "message": message}})


async def _bind_to(env: Env, platform: str) -> Location:
    if platform != "telegram":
        assert (await env.m.configure(platform, {}, {"token": "tok-B"}))["ok"]
        env.store.add_allow(platform, "7", "alice", 1)
        env.store.unbind("pane-1")
        env.store.bind("pane-1", Location(platform, "default", "-100", "50", "api"), verbosity="full")
    return Location(platform, "default", "-100", "50")


@pytest.mark.parametrize("skew", [-300, 0, 300])
@pytest.mark.parametrize("platform", ["telegram", "discord", "slack", "mattermost", "feishu"])
async def test_the_platforms_own_order_decides_whatever_this_clock_says(clocked, platform, skew) -> None:
    env, clock = clocked
    loc = await _bind_to(env, platform)
    with FakeHttp() as http:
        chat = _Platform(platform, http, skew)
        chat.adapter._emit = env.m.handle_inbound
        env.adapters[platform].send_text = chat.adapter.send_text
        await _expired_card(env, clock, loc)
        env.adapters[platform].written_after = chat.adapter.written_after
        early = chat.write("1")
        await env.inbound(ASK, platform=platform)
        [_, new] = _cards(env)
        assert new.message_id
        said = len(http.calls)
        await early()  # written before the card, delivered after it
        await env.m.wait_idle()
        assert env.fake.answers == [] and env.m.relay.get(new.id) is new
        assert len(http.calls) > said  # told at once, with the card's choices
        await chat.write("1")()
        await env.m.wait_idle()
        assert env.fake.answers == [("pane-1", {"kind": "question", "option": 1})]
        await chat.adapter.stop()


@pytest.mark.parametrize("skew", [-300, 300])
@pytest.mark.parametrize("platform", ["mattermost", "feishu"])
async def test_a_card_whose_send_told_no_time_goes_by_the_order_of_arrival(clocked, platform, skew) -> None:
    env, clock = clocked
    loc = await _bind_to(env, platform)
    with FakeHttp() as http:
        chat = _Platform(platform, http, skew)
        chat.sent_without_time = True
        chat.adapter._emit = env.m.handle_inbound
        env.adapters[platform].send_text = chat.adapter.send_text
        env.adapters[platform].written_after = chat.adapter.written_after
        await _expired_card(env, clock, loc)
        await env.inbound(ASK, platform=platform)
        [_, new] = _cards(env)
        assert new.message_id
        waited = _msg("1", platform=platform, mid="waited")
        assert chat.adapter.written_after(new.message_id, waited) is None
        waited.received_at = new.sent_at - 0.001
        await env.m._process_inbound(waited)
        assert env.fake.answers == [] and env.m.relay.get(new.id) is new
        await chat.write("1")()
        await env.m.wait_idle()
        assert env.fake.answers == [("pane-1", {"kind": "question", "option": 1})]
        await chat.adapter.stop()


ARRIVAL_ONLY = {"matrix": MatrixAdapter, "dingtalk": DingTalkAdapter, "imessage": IMessageAdapter}


@pytest.mark.parametrize("ts", [0.0, 1.0, 1e11])  # what the platform says of the time is not used
@pytest.mark.parametrize("platform", list(ARRIVAL_ONLY))
async def test_where_the_card_has_no_platform_time_the_order_of_arrival_decides(clocked, platform, ts) -> None:
    assert not hasattr(ARRIVAL_ONLY[platform], "written_after") and not hasattr(PluginChannelAdapter, "written_after")
    env, clock = clocked
    await _expired_card(env, clock, await _bind_to(env, platform))
    await env.inbound(ASK, platform=platform)
    [_, new] = _cards(env)
    waited = _msg("1", ts=ts, platform=platform, mid="waited")
    waited.received_at = new.sent_at - 0.001  # got here before the card had gone out
    await env.m._process_inbound(waited)
    assert env.fake.answers == []
    await env.m.handle_inbound(_msg("1", ts=ts, platform=platform, mid="next"))
    await env.m.wait_idle()
    assert env.fake.answers == [("pane-1", {"kind": "question", "option": 1})]


@pytest.mark.parametrize("reconnected", ["after the card", "just before the card"])
@pytest.mark.parametrize("platform", list(ARRIVAL_ONLY))
async def test_what_waited_through_a_reconnect_never_answers_a_new_card(clocked, platform, reconnected) -> None:
    env, clock = clocked
    await _expired_card(env, clock, await _bind_to(env, platform))
    await env.inbound(ASK, platform=platform)
    [_, new] = _cards(env)
    chat = env.adapters[platform]
    new.sent_at = time.time() - 10
    chat.status.last_connected_at = new.sent_at + (5 if reconnected == "after the card" else -5)
    start = len(chat.sent)
    await env.inbound("1", platform=platform)
    assert env.fake.answers == [] and any(new.id in t for t in chat.texts()[start:])
    await env.inbound(f"1 {new.id}", platform=platform)  # with the card's code it is never in doubt
    assert env.fake.answers == [("pane-1", {"kind": "question", "option": 1})]


async def test_a_while_after_a_reconnect_a_bare_answer_counts_again(clocked) -> None:
    env, clock = clocked
    await _expired_card(env, clock, await _bind_to(env, "matrix"))
    await env.inbound(ASK, platform="matrix")
    [_, new] = _cards(env)
    new.sent_at = time.time() - 100
    env.adapters["matrix"].status.last_connected_at = time.time() - mgr_mod.RECONNECT_BACKLOG_S - 5
    await env.inbound("1", platform="matrix")
    assert env.fake.answers == [("pane-1", {"kind": "question", "option": 1})]


async def test_a_plugin_that_keeps_saying_it_is_connected_did_not_reconnect(clocked) -> None:
    env, clock = clocked
    await _expired_card(env, clock, await _bind_to(env, "matrix"))
    plugin = SimpleNamespace(status=AdapterStatus())
    env.adapters["matrix"].status = plugin.status  # a chat with no order of its own, connected by the plugin
    PluginChannelAdapter.on_status(plugin, {"connected": True})
    assert plugin.status.last_connected_at
    plugin.status.last_connected_at = long_ago = time.time() - mgr_mod.RECONNECT_BACKLOG_S - 5
    await env.inbound(ASK, platform="matrix")
    PluginChannelAdapter.on_status(plugin, {"connected": True})
    assert plugin.status.last_connected_at == long_ago
    PluginChannelAdapter.on_status(plugin, {"connected": False})
    PluginChannelAdapter.on_status(plugin, {"connected": True})
    await env.inbound("1", platform="matrix")
    assert env.fake.answers == []  # it did reconnect just now
    plugin.status.last_connected_at = long_ago
    PluginChannelAdapter.on_status(plugin, {"connected": True})
    await env.inbound("1", platform="matrix")
    assert env.fake.answers == [("pane-1", {"kind": "question", "option": 1})]


async def test_a_matrix_poll_that_had_to_be_retried_is_a_reconnect() -> None:
    # Retried inside one request: the receive loop itself sees no drop.
    tries: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        tries.append(request.url.path)
        if len(tries) == 1:
            raise httpx.ConnectError("down")
        return httpx.Response(200, json={"next_batch": "s1"})

    adapter = MatrixAdapter("http://matrix.invalid", "syt_token")
    adapter._client = httpx.AsyncClient(base_url="http://matrix.invalid", transport=httpx.MockTransport(answer))
    started = time.time()
    await adapter._get("/sync")
    assert len(tries) == 2 and (adapter.status.last_connected_at or 0) > started
    adapter.status.last_connected_at = None
    await adapter._get("/sync")
    assert adapter.status.last_connected_at is None
    await adapter._client.aclose()


async def test_a_bare_answer_while_the_card_is_on_its_way_is_told_at_once(clocked) -> None:
    env, clock = clocked
    await _expired_card(env, clock)
    send, go = env.m.mirror.send, asyncio.Event()

    async def slow(*a, owner="", **kw):
        if owner:
            await go.wait()
        return await send(*a, owner=owner, **kw)

    env.m.mirror.send = slow
    card = asyncio.ensure_future(env.m._post_awaiting("pane-1", LOC, only_if_changed=True))  # a run's probe
    await _until(lambda: len(_cards(env)) == 2)
    new = _cards(env)[-1]
    await env.inbound("1")
    assert env.fake.answers == [] and new.id in env.tg.texts()[-1]
    go.set()
    await card
    assert new.message_id and env.m.relay.get(new.id) is new


async def test_a_card_in_several_messages_is_compared_by_its_last(clocked) -> None:
    env, clock = clocked
    await _expired_card(env, clock)
    send = env.tg.send_text

    async def two(*a, **kw):
        await send(*a, **kw)
        return ["5", "9"]

    env.tg.send_text = two
    compared: list[str] = []

    def written_after(message_id: str, _msg: InboundMessage) -> bool:
        compared.append(message_id)
        return True

    env.tg.written_after = written_after
    await env.inbound(ASK)
    await env.inbound("1")
    assert compared and set(compared) == {"9"} and len(env.fake.answers) == 1


def test_the_clock_of_arrival_never_stands_still_or_goes_back(env: Env, monkeypatch) -> None:
    now = [100.0]
    monkeypatch.setattr(mgr_mod.time, "time", lambda: now[0])
    env.m._last_tick = 0.0
    ticks = [env.m._tick(), env.m._tick()]
    now[0] = 50.0  # set back
    ticks.append(env.m._tick())
    now[0] = 200.0
    ticks.append(env.m._tick())
    assert ticks == sorted(set(ticks)) and ticks[-1] == 200.0


@pytest.mark.parametrize("card,other,after", [("5", "6", True), ("5", "5", False), ("5", "4", False), ("", "6", None), ("5", "x", None)])
def test_an_id_that_is_no_number_says_nothing(card, other, after) -> None:
    assert adapter_runtime.number_after(card, other) is after


@pytest.mark.parametrize("value,per_second,seconds", [
    (1700000000500, 1000, 1700000000.5), ("1700000000500", 1000, 1700000000.5),
    (None, 1, 0.0), ("", 1, 0.0), ("x", 1, 0.0), (0, 1, 0.0), (-5, 1, 0.0), ("nan", 1, 0.0), ("inf", 1, 0.0),
])
def test_a_platform_time_that_cannot_be_read_is_unknown(value, per_second, seconds) -> None:
    assert adapter_runtime.epoch(value, per_second) == seconds
    times = adapter_runtime.SentTimes()
    times.remember("card", 5.0)
    assert times.after("card", adapter_runtime.epoch(value, per_second)) is (True if seconds else None)
    assert times.after("another", 6.0) is None


async def test_a_message_kept_by_an_older_version_never_answers_a_new_card(clocked) -> None:
    env, clock = clocked
    await _expired_card(env, clock)
    await env.inbound(ASK)
    [_, new] = _cards(env)
    new.sent_at = time.time() - 10
    del env.tg.written_after  # a platform that does not say which came first
    row = inbound.to_payload(_msg("1", mid="old-row"))
    del row["received_at"]  # not written before 0.2.60
    await env.m._process_inbound(inbound.from_payload(row, 1))
    assert env.fake.answers == []


@pytest.mark.parametrize("bare", ["1", "yes"])
async def test_a_quick_double_send_is_still_a_bare_answer(clocked, monkeypatch, bare) -> None:
    env, clock = clocked
    await _expired_card(env, clock, **({} if bare == "1" else {"options": [], "agent": ""}))
    monkeypatch.setattr(mgr_mod, "DEBOUNCE_S", 0.2)  # as in use: the two are joined into one message
    await env.inbound(bare, wait=False)
    await env.inbound(bare)
    assert len(_cards(env)) == 2 and env.fake.answers == []
    assert not env.m._prompt_held.get("pane-1")
    assert not any(t.startswith("📥") for t in env.tg.texts())
    assert "沒有送出" in env.tg.texts()[-1]  # never dropped in silence
    env.fake.states["pane-1"] = dict(IDLE)
    await asyncio.sleep(0.2)
    await env.m.wait_idle()
    assert _into_pane(env) == []


@pytest.mark.parametrize("texts", [
    ["1\nand run the tests"], ["1", "and run the tests"], ["and run the tests", "1"], ["1", "1", "2 more things", "yes"],
    ["1\n\n  indented\n2"],
])
async def test_a_bare_answer_among_other_text_loses_nothing(clocked, monkeypatch, texts) -> None:
    env, clock = clocked
    await _expired_card(env, clock)
    monkeypatch.setattr(mgr_mod, "DEBOUNCE_S", 0.2)
    for text in texts:
        await env.inbound(text, wait=text is texts[-1])
    assert env.fake.answers == [] and len(env.m._prompt_held["pane-1"]) == 1
    env.fake.states["pane-1"] = dict(IDLE)
    await _until(lambda: _into_pane(env))
    await env.m.wait_idle()
    assert _into_pane(env) == ["\n".join(texts)]


async def test_bare_answers_on_several_lines_with_a_file_are_kept_with_it(clocked) -> None:
    env, clock = clocked
    await _expired_card(env, clock)
    file = InboundAttachment("document", "a.txt", 3, "text/plain", "ref-1")
    await env.m.handle_inbound(dataclasses.replace(_msg("1\n2"), attachments=[file]))
    await env.m.wait_idle()
    [(_since, kept, _binding)] = env.m._prompt_held["pane-1"]
    assert kept.text == "1\n2" and kept.attachments == [file]


@pytest.mark.parametrize("text,only", [
    ("1", True), ("1\n1", True), ("yes\n\nyes\n", True), ("1\nand run the tests", False), ("run the tests", False),
    ("", False), ("\n", False),
])
def test_only_bare_answers(text, only) -> None:
    assert relay.only_bare_answers(text) is only


async def test_the_card_a_run_sends_again_ignores_an_earlier_bare_answer(clocked) -> None:
    env, clock = clocked
    await _expired_card(env, clock)
    await env.m._post_awaiting("pane-1", LOC, only_if_changed=True)  # a run's probe
    [_, new] = _cards(env)
    assert new.reissued
    await env.m.handle_inbound(_msg("1", ts=time.time() - 5))
    await env.m.wait_idle()
    assert env.fake.answers == []


@pytest.mark.parametrize("options,prompt", [(OTHER_MENU, "Discard the draft?"), (MENU, "How should this resume?")])
async def test_the_old_card_never_answers_what_is_on_screen_now(clocked, options, prompt) -> None:
    # Another menu, or the same words asked a second time.
    env, clock = clocked
    old = await _expired_card(env, clock)
    env.fake.options, env.fake.prompt = list(options), prompt
    await env.inbound("", callback=f"nv1:{old.id}:1")
    [_, new] = _cards(env)
    assert new.options == options and new.id != old.id
    await env.inbound("", callback=f"nv1:{old.id}:1")
    await env.inbound(f"1 {old.id}")
    assert env.fake.answers == [] and len(_cards(env)) == 2


@pytest.mark.parametrize("how", ["button", "bare"])
async def test_a_changed_prompt_gets_its_one_new_card_at_once(env: Env, monkeypatch, how) -> None:
    # The card is still good, the pane asks something else by now.
    monkeypatch.setattr(mgr_mod, "AWAITING_PROBE_EVERY_S", 60.0)  # nothing but the answer itself sends it
    _spy(env)
    _park(env)
    await env.m.relay_pane_menu("pane-1", LOC)
    [old] = _cards(env)
    env.fake.options, env.fake.prompt = list(OTHER_MENU), "Discard the draft?"
    before = time.time() - 5
    await env.inbound(*([""] if how == "button" else ["1"]), callback=f"nv1:{old.id}:1" if how == "button" else "")
    [_, new] = _cards(env)
    assert new.options == OTHER_MENU and CHANGED in env.tg.texts()
    assert sum(new.id in t for t in env.tg.texts()) == 1
    await env.m.handle_inbound(_msg("1", ts=before, mid="late"))  # meant for the first question
    await env.inbound("", callback=f"nv1:{old.id}:1")
    assert env.fake.answers == [] and len(_cards(env)) == 2
    new.sent_at -= 1
    await env.inbound(f"1 {new.id}")
    assert env.fake.answers == [("pane-1", {"kind": "question", "option": 1})]


async def _changed_card(env: Env, loc: Location, menu: tuple) -> relay.RelayRequest:
    """The card sent at once because an answer found another question on the screen."""
    _spy(env)
    _park(env)
    await env.m.relay_pane_menu("pane-1", loc)
    _park(env, *menu)
    await env.inbound(f"1 {_cards(env)[0].id}", platform=loc.platform)
    [_, new] = _cards(env)
    assert new.message_id and new.prompt == menu[1]
    return new


@pytest.mark.parametrize("menu,bare,answer", [
    ((OTHER_MENU, "Discard the draft?"), "1", {"kind": "question", "option": 1}),
    (([], "Run the made-up step two?", ""), "yes", {"kind": "permission", "choice": "allow"}),
])
@pytest.mark.parametrize("platform,buttons", [("telegram", True), ("mattermost", False)])
async def test_a_card_sent_for_a_changed_question_takes_a_button_or_its_code_only(
        env: Env, monkeypatch, platform, buttons, menu, bare, answer) -> None:
    monkeypatch.setattr(mgr_mod, "AWAITING_PROBE_EVERY_S", 60.0)
    loc = await _bind_to(env, platform)
    chat = env.adapters[platform]
    chat.capabilities = dataclasses.replace(chat.capabilities, buttons=buttons)
    new = await _changed_card(env, loc, menu)
    [card] = [t for t in chat.texts() if menu[1] in t]
    assert f"{bare} {new.id}" in card  # what to type is on the card itself
    said = len(chat.sent)
    await env.inbound(bare, platform=platform)  # written well after the card, and still not for sure for it
    assert env.fake.answers == [] and env.m.relay.get(new.id) is new and _into_pane(env) == []
    [told] = chat.texts()[said:]
    first, how = told.split("\n")
    assert first == ("⚠️ 題目已經換了，請按上面的按鈕，或回覆代碼。" if buttons else "⚠️ 題目已經換了，請回覆代碼。")
    assert f"{bare} {new.id}" in how
    if buttons:
        await env.inbound("", callback=f"nv1:{new.id}:{'y' if bare == 'yes' else bare}", platform=platform)
    else:
        await env.inbound(f"{bare} {new.id}", platform=platform)
    assert env.fake.answers == [("pane-1", answer)]


async def test_an_ordinary_card_still_takes_a_bare_yes(env: Env) -> None:
    _spy(env)
    _park(env, [], "Run the made-up step one?", "")
    await env.m.relay_pane_menu("pane-1", LOC)
    await env.inbound("yes")
    assert env.fake.answers == [("pane-1", {"kind": "permission", "choice": "allow"})]


async def test_the_private_card_of_a_changed_question_needs_its_code_too(env: Env, guard_store: GuardStore) -> None:
    env.store.remember_chat("telegram", mgr_mod._bot_key(env.tg), "7", "alice", "direct", False, int(time.time()),
                            sender_id="7")
    group = await _changed_card(env, LOC, ([], HIGH, ""))
    await env.inbound("", callback=f"nv1:{group.id}:y")
    private = _cards(env)[-1]
    assert private.loc.chat_id == "7" and private.message_id
    await env.inbound("yes", chat="7", thread="", direct=True)
    assert env.fake.answers == [] and env.tg.texts()[-1].startswith("⚠️ 題目已經換了，請按上面的按鈕，或回覆代碼。")
    await env.inbound(f"yes {private.id}", chat="7", thread="", direct=True)
    assert env.fake.answers == [("pane-1", {"kind": "permission", "choice": "allow"})]


async def test_the_card_a_run_sends_for_a_changed_prompt_ignores_an_earlier_bare_answer(env: Env) -> None:
    _spy(env)
    _park(env)
    await env.m.relay_pane_menu("pane-1", LOC)
    env.fake.options, env.fake.prompt = list(OTHER_MENU), "Discard the draft?"
    await env.m._post_awaiting("pane-1", LOC, only_if_changed=True)  # a run's probe
    [_, new] = _cards(env)
    await env.m.handle_inbound(_msg("1", ts=time.time() - 5))
    await env.m.wait_idle()
    assert env.fake.answers == [] and env.m.relay.get(new.id) is new


@pytest.mark.parametrize("ran_out", [True, False])
async def test_the_next_prompt_after_an_unanswered_card_ignores_an_earlier_bare_answer(clocked, ran_out) -> None:
    # The first prompt was answered at the computer, the pane left it and stops at another one.
    env, clock = clocked
    if ran_out:
        await _expired_card(env, clock)
        env.m.relay.prune()
    else:
        _spy(env)
        _park(env)
        await env.m.relay_pane_menu("pane-1", LOC)
    env.m._retire_relay("pane-1", "relay_done_locally")
    _park(env, OTHER_MENU, "Discard the draft?")
    await env.m.relay_pane_menu("pane-1", LOC)
    await env.m.handle_inbound(_msg("1", ts=time.time() - 5))
    await env.m.wait_idle()
    assert env.fake.answers == [] and len(_cards(env)) == 2


async def test_the_next_prompt_after_an_answered_card_takes_a_bare_answer_as_before(env: Env) -> None:
    _spy(env)
    _park(env)
    await env.m.relay_pane_menu("pane-1", LOC)
    await env.inbound("", callback=f"nv1:{_cards(env)[0].id}:1")
    env.fake.answers.clear()
    _park(env, OTHER_MENU, "Discard the draft?")
    await env.m.relay_pane_menu("pane-1", LOC)
    await env.m.handle_inbound(_msg("1", ts=time.time() - 5))
    await env.m.wait_idle()
    assert env.fake.answers == [("pane-1", {"kind": "question", "option": 1})]


async def test_an_answer_counts_for_the_next_card_only(env: Env) -> None:
    _spy(env)
    _park(env)
    await env.m.relay_pane_menu("pane-1", LOC)
    await env.inbound("", callback=f"nv1:{_cards(env)[0].id}:1")
    env.fake.answers.clear()
    for prompt in ("Discard the draft?", "Discard the other draft?"):  # the first of them is left unanswered
        _park(env, OTHER_MENU, prompt)
        await env.m.relay_pane_menu("pane-1", LOC)
    await env.m.handle_inbound(_msg("1", ts=time.time() - 5))
    await env.m.wait_idle()
    assert env.fake.answers == [] and len(_cards(env)) == 3


async def test_the_first_card_since_a_start_ignores_an_earlier_bare_answer(env: Env) -> None:
    # What the chat was shown before a restart is not known any more.
    _spy(env)
    _park(env)
    await env.m.relay_pane_menu("pane-1", LOC)
    await env.m.handle_inbound(_msg("1", ts=time.time() - 5))
    await env.m.wait_idle()
    assert env.fake.answers == []


# --- a new card that asks something else ---

TRIGGERS = ["message", "bare", "button", "code", "pending", "timer"]


async def _asked_again(env: Env, clock, trigger: str, platform: str = "telegram") -> relay.RelayRequest:
    """The card that ran out is followed by a new one, by each way that sends one."""
    count, old = len(_cards(env)), _cards(env)[-1]
    if trigger == "timer":
        msg = _msg(ASK, mid="kept", platform=platform)
        await env.m._offer_prompt("pane-1", [(0.0, msg, env.m._binding_for(msg))])
    elif trigger == "button":
        await env.inbound("", callback=f"nv1:{old.id}:1", platform=platform)
    else:
        text = {"message": ASK, "bare": "1", "code": f"1 {old.id}", "pending": "/pending"}[trigger]
        await env.inbound(text, platform=platform)
    await env.m.wait_idle()
    assert len(_cards(env)) == count + 1
    return _cards(env)[-1]


EVERY = ["telegram", "discord", "slack", "mattermost", "feishu", "matrix", "dingtalk", "imessage"]


@pytest.mark.parametrize("trigger,platform", [(t, "telegram") for t in TRIGGERS] + [("message", p) for p in EVERY[1:]])
async def test_a_late_answer_never_goes_to_another_question(clocked, trigger, platform) -> None:
    # A's card ran out, A was answered at the computer, the pane stops at B, B's card goes out,
    # and a "1" typed for A only now reaches the chat.
    env, clock = clocked
    await _expired_card(env, clock, await _bind_to(env, platform))
    _park(env, OTHER_MENU, "Discard the draft?")
    new = await _asked_again(env, clock, trigger, platform)
    assert new.options == OTHER_MENU
    chat = env.adapters[platform]
    said = len(chat.sent)
    await env.inbound("1", platform=platform)
    assert env.fake.answers == [] and env.m.relay.get(new.id) is new and "1" not in _into_pane(env)
    [told] = chat.texts()[said:]  # at once, with what to type written out
    assert "沒有送出" in told and f"1 {new.id}" in told and "Discard" in told
    await env.inbound(f"1 {new.id}", platform=platform)
    assert env.fake.answers == [("pane-1", {"kind": "question", "option": 1})]


async def test_a_bare_answer_to_another_question_is_not_typed_into_a_pane_that_moved_on(clocked) -> None:
    env, clock = clocked
    await _expired_card(env, clock)
    _park(env, OTHER_MENU, "Discard the draft?")
    new = await _asked_again(env, clock, "pending")
    env.fake.states["pane-1"] = dict(IDLE)  # answered at the computer; the card is still up
    await env.inbound("1")
    assert _into_pane(env) == [] and env.fake.answers == []
    assert env.m.relay.get(new.id) is new and f"1 {new.id}" in env.tg.texts()[-1]


@pytest.mark.parametrize("trigger", TRIGGERS)
@pytest.mark.parametrize("times", [1, 2])
async def test_another_question_sent_once_more_still_needs_its_id(clocked, trigger, times) -> None:
    # A, then B, then B again: the late "1" for A must not reach B's later cards either.
    env, clock = clocked
    await _expired_card(env, clock)
    _park(env, OTHER_MENU, "Discard the draft?")
    new = await _asked_again(env, clock, "message")
    for _ in range(times):
        clock.t += relay.REQUEST_TTL_S + 1
        env.m._prompt_held.clear()  # only this trigger sends the next one
        new = await _asked_again(env, clock, trigger)
        await env.inbound("1")
        assert env.fake.answers == [] and env.m.relay.get(new.id) is new
    await env.inbound(f"1 {new.id}")
    assert env.fake.answers == [("pane-1", {"kind": "question", "option": 1})]


async def test_another_question_is_answered_by_its_button(clocked) -> None:
    env, clock = clocked
    await _expired_card(env, clock)
    _park(env, OTHER_MENU, "Discard the draft?")
    new = await _asked_again(env, clock, "message")
    await env.inbound("", callback=f"nv1:{new.id}:2")
    assert env.fake.answers == [("pane-1", {"kind": "question", "option": 2})]


@pytest.mark.parametrize("trigger", TRIGGERS)
async def test_the_same_question_still_takes_a_bare_answer(clocked, trigger) -> None:
    env, clock = clocked
    await _expired_card(env, clock)
    await _asked_again(env, clock, trigger)
    await env.inbound("1")
    assert env.fake.answers == [("pane-1", {"kind": "question", "option": 1})]


async def test_yes_to_another_permission_is_told_what_to_type(clocked) -> None:
    env, clock = clocked
    await _expired_card(env, clock, options=[], agent="", prompt="Run the made-up step one?")
    _park(env, [], "Run the made-up step two?", "")
    new = await _asked_again(env, clock, "message")
    await env.inbound("yes")
    assert env.fake.answers == [] and f"yes {new.id}" in env.tg.texts()[-1]
    await env.inbound(f"yes {new.id}")
    assert env.fake.answers == [("pane-1", {"kind": "permission", "choice": "allow"})]


@pytest.mark.parametrize("menu", [{}, {"options": [], "agent": ""}])
@pytest.mark.parametrize("change,same", [
    ({}, True),
    ({"command": "made-up-tool  --list\nthe same last lines"}, True),  # wrapped another way
    ({"command": "made-up-tool --remove\nthe same last lines"}, False),
    ({"command": ""}, False),
    ({"prompt": ""}, False),
    ({"prompt": "Another one?"}, False),
    ({"options": ["Resume from summary", "Resume in full", "Do ask again"]}, False),
])
async def test_the_same_question_is_the_same_prompt_command_and_menu(clocked, menu, change, same) -> None:
    env, clock = clocked
    _spy(env)
    _park(env, **menu)
    env.fake.awaiting_extra = {"command": "made-up-tool --list\nthe same last lines"}
    await env.m.relay_pane_menu("pane-1", LOC)
    clock.t += relay.REQUEST_TTL_S + 1
    env.fake.awaiting_extra = {**env.fake.awaiting_extra, **change}
    new = await _asked_again(env, clock, "message")
    assert new.needs_id is not same


@pytest.mark.parametrize("menu,same", [({}, True), ({"options": [], "agent": ""}, False)])
@pytest.mark.parametrize("which", ["old", "new"])
async def test_a_permission_whose_command_is_out_of_sight_is_not_known_to_be_the_same(clocked, menu, same, which) -> None:
    env, clock = clocked
    _spy(env)
    _park(env, **menu)
    whole = dict(env.fake.awaiting_extra)
    env.fake.awaiting_extra = {**whole, "command_cut": which == "old"}
    await env.m.relay_pane_menu("pane-1", LOC)
    clock.t += relay.REQUEST_TTL_S + 1
    env.fake.awaiting_extra = {**whole, "command_cut": which == "new"}
    assert (await _asked_again(env, clock, "message")).needs_id is not same


@pytest.mark.parametrize("how", ["left the prompt", "never had a card", "answered in the chat"])
async def test_the_same_words_are_another_question_when_no_card_of_it_ran_out(clocked, how) -> None:
    env, clock = clocked
    if how == "left the prompt":
        await _expired_card(env, clock)
        env.fake.states["pane-1"] = dict(IDLE)
        env.m.mirror.on_status("pane-1")
    else:
        _spy(env)
    _park(env)
    if how == "answered in the chat":
        await env.m.relay_pane_menu("pane-1", LOC)
        await env.inbound("", callback=f"nv1:{_cards(env)[0].id}:1")
        env.fake.answers.clear()
        clock.t += mgr_mod.ANSWER_SETTLE_S + 1
    await env.inbound(ASK)
    new = _cards(env)[-1]
    assert new.needs_id
    await env.inbound("1")
    assert env.fake.answers == [] and env.m.relay.get(new.id) is new


async def test_a_menu_out_of_sight_for_a_moment_is_still_the_same_question(clocked) -> None:
    env, clock = clocked
    await _expired_card(env, clock)
    env.fake.options = []
    await env.m._post_awaiting("pane-1", LOC, only_if_changed=True)  # a run's probe, mid-redraw
    env.fake.options = list(MENU)
    assert len(_cards(env)) == 1
    assert not (await _asked_again(env, clock, "message")).needs_id


async def test_the_private_card_of_another_question_needs_its_id_too(clocked, guard_store: GuardStore) -> None:
    env, clock = clocked
    env.store.remember_chat("telegram", mgr_mod._bot_key(env.tg), "7", "alice", "direct", False, int(time.time()),
                            sender_id="7")
    await _expired_card(env, clock)
    _park(env, [], HIGH, "")
    group = await _asked_again(env, clock, "message")
    await env.inbound("", callback=f"nv1:{group.id}:y")
    private = _cards(env)[-1]
    assert private.loc.chat_id == "7" and private.message_id
    await env.inbound("yes", chat="7", thread="", direct=True)
    assert env.fake.answers == [] and env.m.relay.get(private.id) is private
    await env.inbound(f"yes {private.id}", chat="7", thread="", direct=True)
    assert env.fake.answers == [("pane-1", {"kind": "permission", "choice": "allow"})]


async def test_a_card_of_another_question_moved_by_pending_still_needs_its_id(clocked) -> None:
    env, clock = clocked
    await _expired_card(env, clock)
    _park(env, OTHER_MENU, "Discard the draft?")
    card = await _asked_again(env, clock, "message")
    await env.inbound("/pending", chat="7", thread="", direct=True)
    assert card.loc.chat_id == "7" and env.m.relay.get(card.id) is card
    await env.inbound("1", chat="7", thread="", direct=True)
    assert env.fake.answers == []


@pytest.mark.parametrize("sender", ["follow up", "message"])
@pytest.mark.parametrize("unread", ["mid-redraw", "read failed"])
async def test_a_changed_card_that_could_not_be_sent_at_once_still_needs_its_id(
        clocked, monkeypatch, unread, sender) -> None:
    env, clock = clocked
    monkeypatch.setattr(mgr_mod, "AWAITING_PROBE_EVERY_S", 60.0)
    _quiet(env)
    await _expired_card(env, clock)
    card = await _asked_again(env, clock, "message")
    _park(env, ["Left", "Right"], "Which way?")
    read = env.m._seams.awaiting_info

    async def not_yet(pane_id: str) -> dict:
        if unread == "read failed":
            raise RuntimeError("no answer from the window")
        return {**await read(pane_id), "options": []}

    env.m._seams.awaiting_info = not_yet
    await env.inbound("", callback=f"nv1:{card.id}:1")
    assert CHANGED in env.tg.texts() and len(_cards(env)) == 2  # nothing to send yet
    env.m._seams.awaiting_info = read
    if sender == "follow up":
        monkeypatch.setattr(mgr_mod, "AWAITING_PROBE_EVERY_S", 0.0)
        await env.m._follow_up("pane-1", LOC, "")
    else:
        await env.inbound(ASK)
    [_, _, third] = _cards(env)
    assert third.options == ["Left", "Right"] and third.message_id
    await env.inbound("1")
    assert env.fake.answers == [] and env.m.relay.get(third.id) is third


# --- the cards that come after one sent again ---

THIRD = (["Left", "Right"], "Which way?")
RUNNING = {"exists": True, "busy": True, "display_status": "running"}


def _quiet(env: Env, verbosity: str = "replies") -> None:
    """The chat as most are: a prompt reaches it only from a run it started."""
    env.store.unbind("pane-1")
    env.store.bind("pane-1", LOC, verbosity=verbosity)


async def _next_card(env: Env, how: str, menu: tuple = THIRD) -> relay.RelayRequest:
    """The pane's next prompt reaches the chat without the user asking for it."""
    count = len(_cards(env))
    _park(env, *menu)
    if how == "status":
        env.m.mirror.on_status("pane-1")
    else:
        await env.m._follow_up("pane-1", LOC, "")
    await _until(lambda: len(_cards(env)) > count and _cards(env)[-1].message_id)
    await env.m.wait_idle()
    assert len(_cards(env)) == count + 1
    return _cards(env)[-1]


async def _takes_a_bare_answer(env: Env, card: relay.RelayRequest) -> bool:
    env.fake.answers.clear()
    await env.inbound("1")
    if env.fake.answers:
        return True
    assert env.m.relay.get(card.id) is card and f"1 {card.id}" in env.tg.texts()[-1]
    return False


async def _answered_again(env: Env, clock) -> None:
    """A's card ran out, was sent again, and the chat answered that one."""
    await _expired_card(env, clock)
    card = await _asked_again(env, clock, "message")
    env.m._prompt_held.clear()
    await env.inbound("", callback=f"nv1:{card.id}:1")
    assert env.fake.answers


@pytest.mark.parametrize("over", ["ended", "stopped"])
async def test_every_card_that_comes_of_one_sent_again_needs_its_id_until_the_turn_ends(clocked, over) -> None:
    env, clock = clocked
    _quiet(env)
    await _answered_again(env, clock)
    second = await _next_card(env, "follow up", (OTHER_MENU, "Discard the draft?"))
    assert not await _takes_a_bare_answer(env, second)
    await env.inbound(f"1 {second.id}")
    assert env.fake.answers
    third = await _next_card(env, "follow up")  # and the one after it
    assert not await _takes_a_bare_answer(env, third)
    await env.inbound(f"1 {third.id}")
    env.fake.states["pane-1"] = dict(IDLE)
    if over == "ended":
        env.turn_complete("pane-1", "done")
    else:  # interrupted: nothing says it ended, but the next prompt does
        env.m.on_pane_activity("pane-1", {"event_type": "agent_active", "turn_start": True, "source": "log"})
    await env.m.wait_idle()
    assert await _takes_a_bare_answer(env, await _next_card(env, "follow up", (["Up", "Down"], "And now?")))


@pytest.mark.parametrize("agent", ["mcode", "devin"])
async def test_a_cli_that_never_says_its_turn_ended_is_still_answered_by_button_and_by_id(clocked, agent) -> None:
    # Neither has a conversation reader or a stop hook, so the limit stays: only the bare form is refused.
    env, clock = clocked
    _quiet(env)
    await _answered_again(env, clock)
    for n in range(2):
        env.fake.states["pane-1"] = dict(IDLE)  # done with that turn, and nothing said so
        card = await _next_card(env, "follow up", (["Up", "Down"], f"Made-up question {n}?", agent))
        assert not await _takes_a_bare_answer(env, card)
        if n:
            await env.inbound(f"2 {card.id}")
        else:
            await env.inbound("", callback=f"nv1:{card.id}:2")
        assert env.fake.answers == [("pane-1", {"kind": "question", "option": 2})]


async def test_a_prompt_that_changes_under_a_card_sent_again_needs_its_id(clocked) -> None:
    env, clock = clocked
    _quiet(env)
    await _expired_card(env, clock)
    await _asked_again(env, clock, "message")
    assert not await _takes_a_bare_answer(env, await _next_card(env, "status"))


@pytest.mark.parametrize("state", [RUNNING, AWAITING])
async def test_running_again_or_an_older_turns_end_does_not_lift_the_limit(clocked, state) -> None:
    env, clock = clocked
    _quiet(env)
    await _answered_again(env, clock)
    env.fake.states["pane-1"] = dict(state)
    if state is AWAITING:
        env.turn_complete("pane-1", "an older turn's end, read late")
        await env.m.wait_idle()
        assert not await _takes_a_bare_answer(env, await _next_card(env, "follow up"))
        return
    env.m.mirror.on_status("pane-1")  # working on the answer: the turn goes on
    _park(env, *THIRD)
    third = await _asked_again(env, clock, "pending")
    await env.inbound(f"1 {third.id}")
    assert not await _takes_a_bare_answer(env, await _next_card(env, "follow up", (["Up", "Down"], "And now?")))


async def test_a_menu_sent_and_answered_later_in_the_turn_does_not_lift_the_limit(clocked) -> None:
    # The menu of Bring back, a reclaim or a reconnect: its card is not one sent again.
    env, clock = clocked
    _quiet(env)
    await _answered_again(env, clock)
    env.fake.states["pane-1"] = dict(RUNNING)
    env.m.mirror.on_status("pane-1")  # working on the answer: the turn goes on
    _park(env, OTHER_MENU, "Discard the draft?")
    await env.m.relay_pane_menu("pane-1", LOC)
    menu = _cards(env)[-1]
    assert menu.options == OTHER_MENU
    env.fake.answers.clear()
    await env.inbound("", callback=f"nv1:{menu.id}:1")
    assert env.fake.answers
    assert not await _takes_a_bare_answer(env, await _next_card(env, "follow up"))


async def test_the_same_question_found_changed_when_answered_brings_a_card_that_needs_its_id(clocked) -> None:
    env, clock = clocked
    _quiet(env)
    await _expired_card(env, clock)
    card = await _asked_again(env, clock, "message")
    assert not card.needs_id
    _park(env, *THIRD)
    await env.inbound("", callback=f"nv1:{card.id}:1")
    new = _cards(env)[-1]
    assert new.options == THIRD[0] and not await _takes_a_bare_answer(env, new)


@pytest.mark.parametrize("anyway", ["minimal", "full", "run"])
@pytest.mark.parametrize("how", ["follow up", "status", "changed"])
async def test_a_chat_that_gets_every_card_anyway_answers_them_as_before(clocked, anyway, how) -> None:
    # Whichever path sends it: what counts is that the chat would have had this card before too.
    env, clock = clocked
    _quiet(env, "replies" if anyway == "run" else anyway)
    if how == "follow up":
        await _answered_again(env, clock)
    else:
        await _expired_card(env, clock)
        card = await _asked_again(env, clock, "message")
        env.m._prompt_held.clear()
    if anyway == "run":
        env.m._pending["pane-1"] = mgr_mod._Pending(LOC, armed_at=clock(), started=clock())
    if how == "changed":
        _park(env, *THIRD)
        await env.inbound("", callback=f"nv1:{card.id}:1")
        new = _cards(env)[-1]
        assert new.options == THIRD[0]
    else:
        new = await _next_card(env, how)
    # The one sent at once for a changed question is the exception: that chat had none so soon before.
    assert await _takes_a_bare_answer(env, new) is (how != "changed")


async def test_a_message_still_queued_is_no_run_that_watches_the_pane(clocked) -> None:
    env, clock = clocked
    _quiet(env)
    await _answered_again(env, clock)
    env.m._pending["pane-1"] = mgr_mod._Pending(LOC, started=clock())
    assert not await _takes_a_bare_answer(env, await _next_card(env, "follow up"))


@pytest.mark.parametrize("how", ["run", "rescue"])
async def test_what_sends_cards_on_its_own_is_not_limited_after_one_sent_again(clocked, how) -> None:
    env, clock = clocked
    _quiet(env)
    await _answered_again(env, clock)
    _park(env, *THIRD)
    if how == "run":
        pending = mgr_mod._Pending(LOC, armed_at=clock(), started=clock(), awaiting_posted=True)
        await env.m._check_awaiting(env.tg, "pane-1", pending)
    else:
        await env.m.relay_pane_menu("pane-1", LOC)
    assert await _takes_a_bare_answer(env, _cards(env)[-1])


async def test_without_a_card_sent_again_nothing_is_limited(clocked) -> None:
    env, clock = clocked
    _quiet(env)
    _spy(env)
    _park(env)
    await env.m.relay_pane_menu("pane-1", LOC)
    await env.inbound("", callback=f"nv1:{_cards(env)[0].id}:1")
    new = await _next_card(env, "follow up")
    assert new.options == THIRD[0] and await _takes_a_bare_answer(env, new)


async def test_after_a_restart_the_card_sent_again_needs_its_id(clocked) -> None:
    env, clock = clocked
    await _expired_card(env, clock)
    env.m._awaiting_shown.clear()  # memory only
    assert not await _takes_a_bare_answer(env, await _asked_again(env, clock, "message"))


@pytest.mark.parametrize("lang", sorted(relay.STRINGS))
def test_the_example_can_be_typed_as_it_stands(lang) -> None:
    card = relay.RelayRequest("ab12", "pane-1", "question", list(MENU), LOC, 0.0, prompt="Which?")
    said = relay.held_text(card, lang, example=True)
    assert "1 ab12" in said and said.startswith(relay.held_text(card, lang))


@pytest.mark.parametrize("options,row", [
    (MENU, 1), (OTHER_MENU, 1), (["Type something.", "Keep", "Discard"], 2), (["Type something."], 0),
])
async def test_the_example_is_a_real_answer_to_that_very_card(clocked, options, row) -> None:
    env, clock = clocked
    await _expired_card(env, clock)
    _park(env, options, "Which of these made-up ones?")
    new = await _asked_again(env, clock, "message")
    await env.inbound("1")
    typed = re.findall(r"（例如 (.+?)）", env.tg.texts()[-1])
    assert typed == ([f"{row} {new.id}"] if row else [])
    if row:
        await env.inbound(typed[0])  # copied out of the reply as it stands
        assert env.fake.answers == [("pane-1", {"kind": "question", "option": row})]


async def test_each_drop_of_kept_messages_brings_at_most_one_card(clocked) -> None:
    env, clock = clocked
    await _expired_card(env, clock)
    await env.inbound("one")
    clock.t += held.HELD_TTL_S / 3
    await env.inbound("two")
    await env.inbound("three")
    start = len(env.tg.sent)

    def offered() -> int:
        """How many messages since then have buttons that answer the prompt."""
        return sum(any(cb.startswith("nv1:") for _label, cb in env.tg.buttons.get(t, []))
                   for t in env.tg.texts()[start:])

    def dropped() -> int:
        return sum(t.startswith("⌛") for t in env.tg.texts()[start:])

    clock.t += held.HELD_TTL_S * 2 / 3 + 1  # "one" is out, the others are not
    await _until(lambda: dropped() == 1 and offered() == 1)
    await env.m.wait_idle()
    clock.t += held.HELD_TTL_S / 3  # "two" and "three" are
    await _until(lambda: dropped() == 2)
    await env.m.wait_idle()
    await asyncio.sleep(0.1)
    assert dropped() == 2 and offered() <= 2


# --- the old card's buttons and /pending ----------------------------------------------------


async def test_pressing_the_old_card_again_points_at_the_one_new_card(clocked) -> None:
    env, clock = clocked
    old = await _expired_card(env, clock)
    env.tg.capabilities = dataclasses.replace(env.tg.capabilities, reply_to=True)
    quoted: list[tuple[str, str]] = []
    send = env.tg.send_text

    async def send_text(loc, text, *, buttons=None, reply_to="", **kw):
        quoted.append((text, reply_to))
        return await send(loc, text, buttons=buttons, **kw)

    env.tg.send_text = send_text
    for _ in range(3):
        await env.inbound("", callback=f"nv1:{old.id}:1")
    [_, new] = _cards(env)
    assert [q for q in quoted if q[0] == EXPIRED] == [(EXPIRED, ""), (EXPIRED, new.message_id), (EXPIRED, new.message_id)]


async def test_a_press_by_someone_not_allowed_sends_nothing(clocked) -> None:
    env, clock = clocked
    old = await _expired_card(env, clock)
    start = len(env.tg.sent)
    await env.inbound("", callback=f"nv1:{old.id}:1", sender="99")
    await env.inbound(ASK, sender="99")
    assert len(_cards(env)) == 1 and len(env.tg.sent) == start


async def test_a_press_from_a_chat_that_drives_no_pane_sends_no_card(clocked) -> None:
    env, clock = clocked
    old = await _expired_card(env, clock)
    await env.inbound("", callback=f"nv1:{old.id}:1", chat="-200", thread="")
    assert len(_cards(env)) == 1


async def test_a_second_tap_on_an_answered_card_does_not_ask_again(env: Env) -> None:
    _spy(env)
    _park(env)
    await env.m.relay_pane_menu("pane-1", LOC)
    [card] = _cards(env)
    await env.inbound("", callback=f"nv1:{card.id}:1")
    await env.inbound("", callback=f"nv1:{card.id}:1")  # the screen has not moved on yet
    assert len(_cards(env)) == 1 and len(env.fake.answers) == 1


@pytest.mark.parametrize("sent_before", [True, False])
async def test_pending_shows_a_pane_that_waits_without_a_live_card(clocked, sent_before) -> None:
    env, clock = clocked
    if sent_before:
        await _expired_card(env, clock)
    else:
        _spy(env)
        _park(env)
    count = len(_cards(env))
    await env.inbound("/pending")
    assert len(_cards(env)) == count + 1
    assert notices.text("zh-TW", "pending_none") not in env.tg.texts()


async def test_pending_does_not_say_none_when_the_card_could_not_be_sent(clocked) -> None:
    env, clock = clocked
    await _expired_card(env, clock)
    send = env.m.mirror.send

    async def fails(*_a, owner="", **_kw):
        if owner:
            raise RuntimeError("send failed")
        return await send(*_a, **_kw)

    env.m.mirror.send = fails
    await env.inbound("/pending")
    assert notices.text("zh-TW", "pending_none") not in env.tg.texts()


async def test_pending_says_none_right_after_an_answer(env: Env) -> None:
    _spy(env)
    _park(env)
    await env.m.relay_pane_menu("pane-1", LOC)
    await env.inbound("", callback=f"nv1:{_cards(env)[0].id}:1")
    await env.inbound("/pending")  # the screen has not moved on yet
    assert len(_cards(env)) == 1 and notices.text("zh-TW", "pending_none") in env.tg.texts()


async def test_pending_says_none_when_nothing_waits(env: Env) -> None:
    _spy(env)
    await env.inbound("/pending")
    assert _cards(env) == [] and notices.text("zh-TW", "pending_none") in env.tg.texts()


async def test_nothing_is_sent_until_the_user_does_something(clocked) -> None:
    env, clock = clocked
    await _expired_card(env, clock)
    start = len(env.tg.sent)
    env.m.relay.prune()
    await asyncio.sleep(0.2)
    await env.m.wait_idle()
    assert len(_cards(env)) == 1 and len(env.tg.sent) == start


# --- kept messages that run out ------------------------------------------------------------


async def test_dropped_messages_are_followed_by_one_card_that_works(clocked) -> None:
    env, clock = clocked
    await _expired_card(env, clock)
    await env.inbound("one")
    await env.inbound("two")
    clock.t += held.HELD_TTL_S + 1
    await _until(lambda: any(t.startswith("⌛") for t in env.tg.texts()) and len(_cards(env)) == 3
                 and _cards(env)[-1].message_id)
    new = _cards(env)[-1]
    texts = env.tg.texts()
    dropped = next(i for i, t in enumerate(texts) if t.startswith("⌛"))
    assert "one" in texts[dropped] and "two" in texts[dropped]
    assert next(i for i, t in enumerate(texts) if new.id in t) > dropped
    await env.inbound("", callback=f"nv1:{new.id}:1")
    assert env.fake.answers == [("pane-1", {"kind": "question", "option": 1})]
    env.fake.states["pane-1"] = dict(IDLE)
    await env.m.wait_idle()
    assert "one" not in _into_pane(env) and "two" not in _into_pane(env)


async def test_dropped_for_a_sender_no_longer_allowed_sends_no_card(clocked) -> None:
    env, clock = clocked
    await _expired_card(env, clock)
    await env.inbound(ASK)
    env.store.remove_allow("telegram", "7")
    clock.t += held.HELD_TTL_S + 1
    await _until(lambda: any(t.startswith("⌛") for t in env.tg.texts()))
    await env.m.wait_idle()
    await asyncio.sleep(0.1)
    assert len(_cards(env)) == 2


async def _dropped(env: Env) -> None:
    """A kept message of the chat ran out, the pane still on its prompt."""
    msg = _msg(ASK, mid="kept")
    binding = env.m._binding_for(msg)
    assert binding is not None
    await env.m._offer_prompt("pane-1", [(0.0, msg, binding)])


async def test_a_card_with_half_its_time_left_is_quoted_once(clocked) -> None:
    env, clock = clocked
    await _expired_card(env, clock)
    await env.inbound(ASK)
    card = _cards(env)[-1]
    clock.t += relay.REQUEST_TTL_S / 2 - 1
    start = len(env.tg.sent)
    await _dropped(env)
    assert env.m.relay.get(card.id) is card and len(_cards(env)) == 2
    assert f"nv1:{card.id}:1" in _buttons_since(env, start)
    said = len(env.tg.sent)
    await _dropped(env)  # the next kept message, a little later
    assert len(env.tg.sent) == said


async def test_a_card_with_little_time_left_is_replaced(clocked) -> None:
    env, clock = clocked
    await _expired_card(env, clock)
    await env.inbound(ASK)
    card = _cards(env)[-1]
    clock.t += relay.REQUEST_TTL_S / 2 + 1
    await _dropped(env)
    assert len(_cards(env)) == 3 and env.m.relay.get(card.id) is None
    said = len(env.tg.sent)
    await _dropped(env)
    assert len(_cards(env)) == 3 and len(env.tg.sent) == said
    await env.inbound("", callback=f"nv1:{card.id}:1")
    assert env.fake.answers == []


async def test_nothing_is_offered_while_a_card_is_live_in_another_chat(clocked) -> None:
    env, clock = clocked
    await _expired_card(env, clock)
    dm = env.m.relay.create("pane-1", "question", MENU, DM, prompt=env.fake.prompt, agent_key="claude")
    start = len(env.tg.sent)
    await _dropped(env)
    assert env.m.relay.get(dm.id) is dm and len(env.tg.sent) == start


async def test_what_is_still_kept_goes_in_although_asking_again_failed(clocked) -> None:
    env, clock = clocked
    await _expired_card(env, clock)

    async def broken(*_a) -> None:
        raise RuntimeError("no")

    env.m._offer_prompt = broken
    await env.inbound("one")
    clock.t += 60
    await env.inbound("two")
    clock.t += held.HELD_TTL_S - 30
    await _until(lambda: any(t.startswith("⌛") for t in env.tg.texts()))
    env.fake.states["pane-1"] = dict(IDLE)
    await _until(lambda: _into_pane(env) == ["two"])


# --- two chats on one pane, and what a group may allow ---------------------------------------


async def test_a_card_live_in_another_chat_is_left_alone(clocked) -> None:
    env, clock = clocked
    await _expired_card(env, clock)
    dm = env.m.relay.create("pane-1", "question", MENU, Location("telegram", "default", "7"),
                            prompt=env.fake.prompt, agent_key="claude")
    await env.inbound(ASK)
    assert env.m.relay.get(dm.id) is dm and len(_cards(env)) == 2
    assert all(loc.chat_id == "-100" for loc, _t in env.tg.sent)
    clock.t += relay.REQUEST_TTL_S - 1  # the kept message's time is not up; the card's nearly is
    assert env.m.relay.get(dm.id) is dm


async def test_an_old_button_leaves_a_card_live_in_another_chat_alone(clocked) -> None:
    # Pressed in the group, where the card ran out; the private chat's still works.
    env, clock = clocked
    old = await _expired_card(env, clock)
    dm = env.m.relay.create("pane-1", "question", MENU, DM, prompt=env.fake.prompt, agent_key="claude")
    start = len(env.tg.sent)
    await env.inbound("", callback=f"nv1:{old.id}:1")
    assert env.tg.texts()[start:] == [EXPIRED]
    assert env.m.relay.get(dm.id) is dm and len(_cards(env)) == 2  # the first and the private one


@pytest.fixture
def guard_store(tmp_path):
    store = GuardStore(Database(tmp_path / "guard.db"))
    runtime.set_store_for_test(store)
    yield store
    runtime.set_store_for_test(None)


@pytest.mark.parametrize("direct", [True, False])
@pytest.mark.parametrize("on", [True, False])
async def test_the_new_card_offers_what_the_first_one_did(clocked, guard_store: GuardStore, on, direct) -> None:
    env, clock = clocked
    guard_store.set_enabled(on)
    loc = DM if direct else LOC
    if direct:
        env.store.unbind("pane-1")
        env.store.bind("pane-1", DM, verbosity="full")
        env.store.remember_chat("telegram", mgr_mod._bot_key(env.tg), "7", "alice", "direct", False, int(time.time()))
    old = await _expired_card(env, clock, loc, options=[], prompt=HIGH, agent="")
    await env.inbound(ASK, chat=loc.chat_id, thread=loc.thread_id, direct=direct)
    [_, new] = _cards(env)

    def offered(request: relay.RelayRequest) -> list[tuple[str, str]]:
        text = next(t for t in env.tg.texts() if request.id in t)
        return [(label, cb.rsplit(":", 1)[1]) for label, cb in env.tg.buttons[text]]

    assert offered(new) == offered(old)
    assert (new.local_only, new.confirm_in_dm, new.direct) == (old.local_only, old.confirm_in_dm, old.direct)
    assert new.direct is direct


async def _confirmed_in_dm(env: Env) -> tuple[relay.RelayRequest, relay.RelayRequest]:
    """A prompt the group may not allow, sent on to alice's private chat: (group card, private card)."""
    env.store.remember_chat("telegram", mgr_mod._bot_key(env.tg), "7", "alice", "direct", False, int(time.time()),
                            sender_id="7")
    _spy(env)
    _park(env, [], HIGH, "")
    await env.m.relay_pane_menu("pane-1", LOC)
    await env.inbound("", callback=f"nv1:{_cards(env)[0].id}:y")
    [group, private] = _cards(env)
    assert private.loc.chat_id == "7" and private.message_id
    return group, private


async def test_a_card_sent_on_to_the_private_chat_ignores_an_earlier_yes(env: Env, guard_store: GuardStore) -> None:
    # The private chat can allow what the group cannot: a "yes" to an older card must not.
    _group, private = await _confirmed_in_dm(env)
    await env.m.handle_inbound(_msg("yes", ts=time.time() - 5, chat="7", thread="", mid="old-yes"))
    await env.m.wait_idle()
    assert env.fake.answers == [] and env.m.relay.get(private.id) is private
    private.sent_at -= 1
    await env.inbound("yes", chat="7", thread="", direct=True)
    assert env.fake.answers == [("pane-1", {"kind": "permission", "choice": "allow"})]


async def test_a_prompt_changed_with_a_card_in_both_chats_gets_its_new_card_at_once(
        env: Env, guard_store: GuardStore, monkeypatch) -> None:
    monkeypatch.setattr(mgr_mod, "AWAITING_PROBE_EVERY_S", 60.0)
    group, private = await _confirmed_in_dm(env)
    env.fake.options, env.fake.prompt, env.fake.agent = list(OTHER_MENU), "Discard the draft?", "claude"
    await env.inbound("", callback=f"nv1:{private.id}:y", chat="7", thread="", direct=True)
    assert env.fake.answers == [] and len(_cards(env)) == 3
    new = _cards(env)[-1]
    assert new.options == OTHER_MENU and new.loc.chat_id == "7"
    assert env.m.relay.for_pane("pane-1") == [new]


async def test_a_card_pending_moves_here_ignores_what_was_written_before(env: Env) -> None:
    _spy(env)
    _park(env)
    await env.m.relay_pane_menu("pane-1", LOC)
    [card] = _cards(env)
    card.reissued, card.sent_at = False, time.time() - 100
    await env.inbound("/pending", chat="7", thread="", direct=True)
    assert card.loc.chat_id == "7"
    await env.m.handle_inbound(_msg("1", ts=time.time() - 5, chat="7", thread="", mid="old-1"))
    await env.m.wait_idle()
    assert env.fake.answers == []
    card.sent_at -= 1
    await env.inbound("1", chat="7", thread="", direct=True)
    assert env.fake.answers == [("pane-1", {"kind": "question", "option": 1})]


async def test_a_do_not_ask_again_row_is_as_limited_as_before(clocked, guard_store: GuardStore) -> None:
    env, clock = clocked
    options = ["Yes", "Yes, and don't ask again", "No"]
    old = await _expired_card(env, clock, options=options, prompt="Allow Bash(ls)?")
    await env.inbound(ASK)
    [_, new] = _cards(env)
    assert relay.buttons_for(dataclasses.replace(new, id=old.id)) == relay.buttons_for(old)
    await env.inbound(f"2 {new.id}")
    assert env.fake.answers == []  # a group chat may not allow it for good
