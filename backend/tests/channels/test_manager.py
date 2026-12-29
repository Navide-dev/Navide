from __future__ import annotations

import asyncio
import logging
import hashlib
import itertools
import sqlite3
import time
from typing import Any

import pytest

from agent_team_backend import prompt_skills
from agent_team_backend.channels import manager as mgr_mod
from agent_team_backend.channels import media, notices
from agent_team_backend.channels import relay as relay_mod
from agent_team_backend.channels.base import AdapterStatus, Capabilities, ChannelSendError, InboundMessage, Location
from agent_team_backend.channels.manager import (
    BUSY_BUTTONS,
    CANCEL_CALLBACK,
    MSG_INTERRUPTED,
    MSG_NOT_STOPPED,
    MSG_RESUMED,
    RESUME_BUTTONS,
    RESUME_CALLBACK,
    MSG_NOT_BOUND,
    MSG_RECEIVED_BUSY,
    MSG_WORKING,
    ChannelManager,
    Seams,
)
from agent_team_backend.channels.store import ChannelStore, PairingRequest
from agent_team_backend.db import Database

# Unique per call: time.monotonic_ns() repeats within a ~15.6 ms tick on Windows.
_MIDS = itertools.count()


class FakeAdapter:
    capabilities = Capabilities(threads=True, create_location=True, edit=True, typing=True,
                                buttons=True, text_limit=4000)

    def __init__(self, platform: str, token: str) -> None:
        self.platform = platform
        self.account = "default"
        self.token = token
        self.status = AdapterStatus()
        self.sent: list[tuple[Location, str]] = []
        self.buttons: dict[str, list] = {}  # text -> the buttons it was sent with
        self.edits: list[tuple[str, str]] = []
        self.typing = 0
        self.fail_edits = False
        self.emit = None
        self.menus: list[tuple[Location, str, list]] = []
        self.menu_edits: list[tuple[str, str, list]] = []
        self.button_edits: list[tuple[str, list]] = []
        self.plain: set[str] = set()  # texts sent without markup
        self.fail_sends_after: int | None = None  # fail the send after this many were sent
        self.fail_times = 1  # ... this many tries in a row

    async def start(self, emit) -> None:
        self.emit = emit
        self.status.lifecycle = "ready"
        self.status.connected = True

    async def stop(self) -> None:
        self.status.lifecycle = "stopped"
        self.status.connected = False

    async def send_text(self, loc: Location, text: str, *, buttons=None, plain=False) -> list[str]:
        if self.fail_sends_after is not None and len(self.sent) >= self.fail_sends_after:
            self.fail_times -= 1
            if self.fail_times <= 0:
                self.fail_sends_after, self.fail_times = None, 1
            raise RuntimeError("send failed")
        self.sent.append((loc, text))
        if plain:
            self.plain.add(text)
        if buttons:
            self.buttons[text] = buttons
        return [str(len(self.sent))]

    async def edit_text(self, loc: Location, message_id: str, text: str) -> None:
        if self.fail_edits:
            self.edits.append((message_id, "FAILED"))
            raise RuntimeError("edit failed")
        self.edits.append((message_id, text))

    async def send_menu(self, loc: Location, text: str, rows: list) -> str:
        if getattr(self, "fail_menus", False):
            raise RuntimeError("Bad Request: BUTTON_DATA_INVALID")
        self.menus.append((loc, text, rows))
        return f"menu{len(self.menus)}"

    async def edit_menu(self, loc: Location, message_id: str, text: str, rows: list) -> None:
        if self.fail_edits:
            raise RuntimeError("edit failed")
        self.menu_edits.append((message_id, text, rows))

    async def edit_buttons(self, loc: Location, message_id: str, buttons: list) -> None:
        self.button_edits.append((message_id, buttons))

    async def send_typing(self, loc: Location) -> None:
        self.typing += 1

    async def create_location(self, chat_id: str, title: str) -> Location:
        return Location(self.platform, self.account, chat_id, "77", title)

    def token_fingerprint(self) -> str:
        return hashlib.sha256(self.token.encode()).hexdigest()

    def texts(self) -> list[str]:
        return [t for _, t in self.sent]


class FakeSeams:
    def __init__(self) -> None:
        self.delivered: list[tuple[str, str, str]] = []
        self.verdicts: dict[str, dict[str, Any]] = {}
        self.interrupts: list[str] = []
        self.cancels: list[str] = []
        self.resumes: list[str] = []
        self.cancel_results: dict[str, str] = {}
        self.states: dict[str, dict[str, Any]] = {}
        self.aliases: dict[str, str] = {}
        self.events: list[tuple[str, dict[str, Any]]] = []
        self.secrets: dict[str, str | None] = {}
        self.kind = "permission"
        self.prompt = "Allow Bash(npm run build)?"
        self.awaiting_extra: dict[str, Any] = {}  # more getStatus fields (command, command_cut)
        self.options: list[str] = []
        self.hook_msgs: dict[str, str] = {}
        self.agent = ""  # "" keeps the window-reports-no-vendor behaviour
        self.gone: set[str] = set()
        self.turn_texts: list[str] = []  # what the log gives on a direct read, in turn
        self.turn_text_calls: list[tuple[str, float]] = []
        self.answers: list[tuple[str, dict[str, Any]]] = []
        self.answer_result: dict[str, Any] = {"ok": True}
        self.expected: list[dict[str, Any] | None] = []
        self.settings: dict[str, Any] = {}
        self.agents: dict[str, str] = {}
        self.skills: dict[str, list[str]] = {}
        self.mcp_native: dict[str, list[dict[str, Any]]] = {}
        self.mcp_navide: list[dict[str, Any]] = []
        self.mcp_tools: dict[str, list[str] | None] = {}
        self.mcp_tool_calls: list[str] = []
        self.limit: dict[str, Any] = {}
        self.limit_probes = 0
        self.window_keys: set[str] = set()  # msg_keys the window already took
        self.handed: dict[str, str] = {}  # msg_key -> status in the persisted message log
        self.reused: list[str] = []  # the msg_key each deliver was asked to reuse ("" none)
        self.user_chats: list[dict[str, Any] | None] = []  # user_chat each deliver got
        self._n = 0

    async def deliver(self, pane_id: str, text: str, from_display: str, msg_key: str = "",
                      user_chat: dict[str, Any] | None = None) -> dict[str, Any]:
        self.reused.append(msg_key)
        self.user_chats.append(user_chat)
        if msg_key and msg_key in self.window_keys:
            # A window that outlived the backend already holds this key: it does not take it twice.
            return {"ok": True, "msg_key": msg_key, "pane_id": pane_id}
        self._n += 1
        self.delivered.append((pane_id, text, from_display))
        return {"ok": True, "msg_key": msg_key or f"k{self._n}", "pane_id": pane_id}

    async def await_verdict(self, msg_key: str, timeout: float) -> dict[str, Any]:
        await asyncio.sleep(0.01)
        return self.verdicts.get(msg_key, {"status": "queued"})

    async def interrupt(self, pane_id: str) -> dict[str, Any]:
        self.interrupts.append(pane_id)
        return {"ok": True, "sent": True}

    async def cancel(self, msg_key: str) -> str:
        self.cancels.append(msg_key)
        status = self.cancel_results.get(msg_key, "cancelled")
        self.verdicts[msg_key] = {"status": status}
        return status

    async def resume(self, pane_id: str) -> dict[str, Any]:
        self.resumes.append(pane_id)
        self.states[pane_id] = {"exists": True, "busy": False, "display_status": "idle"}
        return {"ok": True}

    def pane_state(self, pane_id: str) -> dict[str, Any]:
        return self.states.get(pane_id, {"exists": True, "busy": False, "display_status": "idle"})

    async def awaiting_info(self, pane_id: str) -> dict[str, Any]:
        return {"kind": self.kind, "prompt": self.prompt, "options": self.options, "agent": self.agent,
                **self.awaiting_extra}

    async def limit_info(self, pane_id: str) -> dict[str, Any]:
        self.limit_probes += 1
        return self.limit

    async def answer(self, pane_id: str, answer: dict[str, Any],
                     expected: dict[str, Any] | None = None) -> dict[str, Any]:
        self.answers.append((pane_id, answer))
        self.expected.append(expected)
        return self.answer_result

    def resolve_pane(self, pane_id: str) -> str:
        return "" if pane_id in self.gone else self.aliases.get(pane_id, pane_id)

    async def broadcast(self, event_type: str, payload: dict[str, Any]) -> None:
        self.events.append((event_type, payload))

    async def read_secret(self, name: str) -> str | None:
        return self.secrets.get(name)

    async def write_secret(self, name: str, secret: str | None) -> None:
        self.secrets[name] = secret

    async def navide_mcp(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self.mcp_navide]

    async def navide_mcp_tools(self, name: str) -> list[str] | None:
        self.mcp_tool_calls.append(name)
        return self.mcp_tools.get(name, [])

    async def turn_text(self, pane_id: str, since_s: float) -> str:
        self.turn_text_calls.append((pane_id, since_s))
        return self.turn_texts.pop(0) if self.turn_texts else ""

    def seams(self) -> Seams:
        return Seams(deliver=self.deliver, await_verdict=self.await_verdict, interrupt=self.interrupt,
                     pane_state=self.pane_state, awaiting_info=self.awaiting_info, answer=self.answer,
                     resolve_pane=self.resolve_pane, broadcast=self.broadcast,
                     read_secret=self.read_secret, write_secret=self.write_secret,
                     ui_settings=lambda: self.settings, pane_agent=lambda p: self.agents.get(p, ""),
                     agent_skills=lambda a: self.skills.get(a, []), limit_info=self.limit_info,
                     agent_mcp=lambda a: [dict(r) for r in self.mcp_native.get(a, [])],
                     navide_mcp=self.navide_mcp, navide_mcp_tools=self.navide_mcp_tools,
                     cancel=self.cancel, resume=self.resume, turn_text=self.turn_text,
                     handed_status=lambda key: self.handed.get(key, ""),
                     hook_turn_msgs=lambda pane_id: self.hook_msgs.pop(pane_id, ""))


def _said(env: "Env", needle: str) -> bool:
    """Some sent message contains ``needle`` (replies now carry a source header)."""
    return any(needle in t for t in env.tg.texts())


def _status_posted(env: "Env", pane_id: str = "pane-1") -> bool:
    """The working status is visible AND the manager holds its id. The fake
    records the text before the id comes back through the outbox, and a turn
    that ends in between has no status to edit to done."""
    pending = env.m._pending.get(pane_id)
    return MSG_WORKING in env.tg.texts() and bool(pending and pending.status_id)


async def _until(pred, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while not pred():
        if time.monotonic() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.01)


@pytest.fixture(autouse=True)
def fast_timers(monkeypatch):
    monkeypatch.setattr(mgr_mod, "VERDICT_POLL_S", 0.01)
    monkeypatch.setattr(mgr_mod, "QUEUE_POSITION_WAIT_S", 0.05)
    monkeypatch.setattr(mgr_mod, "QUEUE_POSITION_EVERY_S", 0.01)
    monkeypatch.setattr(mgr_mod, "DEBOUNCE_S", 0.0)
    monkeypatch.setattr(mgr_mod, "TYPING_EVERY_S", 0.05)
    monkeypatch.setattr(mgr_mod, "STATUS_EDIT_EVERY_S", 0.05)
    monkeypatch.setattr(mgr_mod, "STATUS_EDIT_MIN_INTERVAL_S", 0.0)
    monkeypatch.setattr(mgr_mod, "AWAITING_PROBE_EVERY_S", 0.02)
    monkeypatch.setattr(mgr_mod, "EMPTY_TURN_GRACE_S", 0.2)
    monkeypatch.setattr(mgr_mod, "LIMIT_PROBE_EVERY_S", 0.02)
    monkeypatch.setattr(mgr_mod, "STATUS_POLL_S", 0.02)
    monkeypatch.setattr(mgr_mod, "RUN_TICK_S", 0.01)


class Env:
    def __init__(self, tmp_path, clock=time.monotonic) -> None:
        self.clock = clock
        self.db = Database(tmp_path / "navide.db")
        self.store = ChannelStore(self.db)
        self.fake = FakeSeams()
        self.adapters: dict[str, FakeAdapter] = {}

        def factory_for(platform: str):
            def build(config, secret, store):
                ad = FakeAdapter(platform, secret["token"])
                ad.account = config.get("account", "default")
                self.adapters[platform if ad.account == "default" else f"{platform}:{ad.account}"] = ad
                return ad
            return build

        self.m = ChannelManager(self.store, self.fake.seams(), factory_for=factory_for, clock=clock)

    @property
    def tg(self) -> FakeAdapter:
        return self.adapters["telegram"]

    async def inbound(self, text: str, *, sender: str = "7", chat: str = "-100", thread: str = "50",
                      direct: bool = False, mid: str | None = None, platform: str = "telegram",
                      wait: bool = True, account: str = "default", callback: str = "") -> None:
        mid = mid or f"m{next(_MIDS)}"
        await self.m.handle_inbound(InboundMessage(
            platform=platform, account=account, chat_id=chat, thread_id=thread, sender_id=sender,
            sender_name="alice", text=text, message_id=mid, is_direct=direct, ts=time.time(),
            callback_data=callback))
        if wait:
            await self.m.wait_idle()

    def turn_complete(self, pane_id: str, text: str) -> None:
        # A turn ending now ended after anything already armed. On Windows, CPython < 3.13's
        # monotonic clock ticks every ~15.6 ms, so a bare clock() can equal armed_at and the
        # manager would take this for the turn that was running when the message went in.
        self.m.on_pane_activity(pane_id, {"event_type": "turn_complete", "text": text,
                                          "ts_monotonic": self.clock() + 1e-6})


class FakeClock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


async def _make_env(tmp_path, clock=time.monotonic) -> Env:
    e = Env(tmp_path, clock)
    await e.m.start()
    assert (await e.m.configure("telegram", {}, {"token": "tok-A"}))["ok"]
    e.store.add_allow("telegram", "7", "alice", 1)
    # Full, so the suites see everything a pane can mirror; the default is covered on its own.
    e.store.bind("pane-1", Location("telegram", "default", "-100", "50", "api"), verbosity="full")
    return e


@pytest.fixture
async def env(tmp_path):
    e = await _make_env(tmp_path)
    yield e
    await e.m.stop()
    e.db.close()


@pytest.fixture
async def clocked(tmp_path):
    clock = FakeClock()
    e = await _make_env(tmp_path, clock)
    yield e, clock
    await e.m.stop()
    e.db.close()


async def test_configure_stores_single_line_secret_and_masks(env: Env) -> None:
    assert env.fake.secrets["channel-telegram-default"] == '{"token":"tok-A"}'
    listed = env.m.list()
    tg = next(p for p in listed["platforms"] if p["platform"] == "telegram")
    assert tg["configured"] and tg["enabled"] and tg["status"]["lifecycle"] == "ready"
    assert "tok-A" not in str(listed)
    assert tg["capabilities"]["text_limit"] == 4000


async def test_a_built_adapter_reads_the_navide_language(env: Env, monkeypatch) -> None:
    # Telegram describes its "/" menu in the Navide language; an adapter without the
    # hook (every other platform) is left as it was.
    monkeypatch.setattr(FakeAdapter, "command_language", None, raising=False)
    assert (await env.m.configure("telegram", {}, {"token": "tok-A"}))["ok"]
    env.fake.settings = {"agent-team:language": "ja-JP"}
    assert env.tg.command_language() == "ja-JP"
    env.fake.settings = {}
    assert env.tg.command_language() == "zh-TW"


async def test_the_chat_language_follows_the_app_until_one_is_chosen(env: Env, monkeypatch) -> None:
    # Settings → Channels → "Chat message language": unset is "same as the App".
    monkeypatch.setattr(FakeAdapter, "command_language", None, raising=False)
    assert (await env.m.configure("telegram", {}, {"token": "tok-A"}))["ok"]
    env.fake.settings = {"agent-team:language": "en-US"}
    assert env.m.store.chat_language() is None
    assert await env.m._lang() == "en-US"
    assert env.tg.command_language() == "en-US"
    await env.m.set_chat_language("zh-TW")
    assert env.m.store.chat_language() == "zh-TW"
    assert await env.m._lang() == "zh-TW"
    assert env.tg.command_language() == "zh-TW"
    await env.m.set_chat_language(None)
    assert await env.m._lang() == "en-US"


async def test_chat_text_uses_the_chosen_chat_language_not_the_app_one(env: Env) -> None:
    env.fake.settings = {"agent-team:language": "en-US"}
    await env.m.set_chat_language("zh-TW")
    await env.inbound("hi", sender="99", chat="99", thread="", direct=True)
    assert "配對" in env.tg.texts()[-1]


async def test_an_unknown_chat_language_is_refused_and_keeps_the_old_one(env: Env) -> None:
    await env.m.set_chat_language("ja-JP")
    with pytest.raises(ValueError):
        await env.m.set_chat_language("fr")
    assert env.m.store.chat_language() == "ja-JP"


async def test_choosing_a_chat_language_rewrites_the_menu_at_once(env: Env, monkeypatch) -> None:
    # Telegram's "/" menu is only written at connect; a new choice must not wait for a reconnect.
    calls: list[str] = []

    async def refresh_commands(self) -> None:
        calls.append(self.account)

    monkeypatch.setattr(FakeAdapter, "refresh_commands", refresh_commands, raising=False)
    assert (await env.m.configure("telegram", {}, {"token": "tok-A"}))["ok"]
    calls.clear()
    await env.m.set_chat_language("en-US")
    assert calls == ["default"]


async def test_the_chat_language_over_ws(env: Env) -> None:
    from agent_team_backend.channels import ws_api

    assert {"channels.get_chat_language", "channels.set_chat_language"} <= set(ws_api.MESSAGE_TYPES)
    assert await ws_api._dispatch(env.m, "channels.get_chat_language", {}) == {"ok": True, "language": None}
    assert await ws_api._dispatch(env.m, "channels.set_chat_language", {"language": "ja-JP"}) == {
        "ok": True, "language": "ja-JP"}
    assert env.m.store.chat_language() == "ja-JP"
    bad = await ws_api._dispatch(env.m, "channels.set_chat_language", {"language": "fr"})
    assert bad["ok"] is False and env.m.store.chat_language() == "ja-JP"
    assert await ws_api._dispatch(env.m, "channels.set_chat_language", {"language": None}) == {
        "ok": True, "language": None}


async def test_changing_the_app_language_rewrites_the_menu_at_once(monkeypatch) -> None:
    # With the chat language left at "Same as App", the "/" menu follows the App's language.
    from types import SimpleNamespace

    from agent_team_backend import app, channels, prompt_skills, ws_handlers

    stored: dict[str, Any] = {}

    def fake_set(updates: dict[str, Any]) -> dict[str, Any]:
        delta = {k: v for k, v in updates.items() if stored.get(k) != v}
        stored.update(updates)
        return delta

    async def no_broadcast(*_args: Any, **_kwargs: Any) -> None:
        return None

    refreshed: list[str] = []

    async def refresh_language() -> None:
        refreshed.append(stored.get(prompt_skills.LANGUAGE_KEY))

    class Window:
        async def send_json(self, _msg: Any) -> None:
            return None

    monkeypatch.setattr(app, "ui_settings_store", SimpleNamespace(set=fake_set, get=lambda: stored))
    monkeypatch.setattr(app, "broadcast", no_broadcast)
    monkeypatch.setattr(channels, "_manager", SimpleNamespace(refresh_language=refresh_language))
    window = Window()
    await ws_handlers.ui_settings_set(window, "m1", "ui.settings.set",
                                      {"updates": {prompt_skills.LANGUAGE_KEY: "en-US"}})
    assert refreshed == ["en-US"]
    await ws_handlers.ui_settings_set(window, "m2", "ui.settings.set", {"updates": {"theme": "dark"}})
    await ws_handlers.ui_settings_set(window, "m3", "ui.settings.set",
                                      {"updates": {prompt_skills.LANGUAGE_KEY: "en-US"}})
    assert refreshed == ["en-US"]  # another key, or the same language again, leaves it alone
    monkeypatch.setattr(channels, "_manager", None)  # no chat channels running: nothing to reword
    await ws_handlers.ui_settings_set(window, "m4", "ui.settings.set",
                                      {"updates": {prompt_skills.LANGUAGE_KEY: "ja-JP"}})


async def test_stranger_dm_gets_pairing_code_group_stranger_dropped(env: Env) -> None:
    await env.inbound("hi", sender="99", chat="99", thread="", direct=True)
    assert "配對" in env.tg.texts()[-1]
    code = env.store.list_pairing("telegram")[0].code
    assert f"{code[:4]}-{code[4:]}" in env.tg.texts()[-1]
    assert ("channels.pairing_request", {"platform": "telegram", "account": "default", "code": code,
                                         "sender_name": "alice"}) in env.fake.events
    sent_before = len(env.tg.sent)
    await env.inbound("hi from group", sender="98")
    assert len(env.tg.sent) == sent_before and env.fake.delivered == []
    assert len(env.store.list_pairing("telegram")) == 1
    # Approval lets the sender through and notifies them.
    assert (await env.m.pairing_approve("telegram", code))["ok"]
    assert env.tg.sent[-1][1].startswith("✅")
    env.store.bind("pane-dm", Location("telegram", "default", "99", ""))
    await env.inbound("now allowed", sender="99", chat="99", thread="", direct=True)
    assert env.fake.delivered[-1] == ("pane-dm", "now allowed", "telegram:alice")


async def test_dedup_by_message_id(env: Env) -> None:
    await env.inbound("once", mid="same")
    await env.inbound("once", mid="same")
    assert len(env.fake.delivered) == 1


@pytest.mark.parametrize("word", ["stop", "停止", "/stop", "ESC", "/stop@navide_bot"])
async def test_stop_words_interrupt_instead_of_delivering(env: Env, word: str) -> None:
    await env.inbound(word)
    assert env.fake.interrupts == ["pane-1"] and env.fake.delivered == []
    assert env.tg.texts()[-1] == MSG_INTERRUPTED


# --- /cancel, the stop reply and the busy acknowledgement's buttons ----------------

async def test_cancel_withdraws_this_chats_queued_messages(env: Env) -> None:
    await env.inbound("wrong one")
    await env.inbound("wrong two")
    await env.inbound("/cancel")
    assert sorted(env.fake.cancels) == ["k1", "k2"] and len(env.fake.delivered) == 2
    assert "已撤回 2 則" in env.tg.texts()[-1]


@pytest.mark.parametrize("word", ["/cancel", "/CANCEL", "/cancel@navide_bot"])
async def test_cancel_word_forms(env: Env, word: str) -> None:
    await env.inbound("wrong")
    await env.inbound(word)
    assert env.fake.cancels == ["k1"] and len(env.fake.delivered) == 1


async def test_cancel_with_nothing_queued_says_so(env: Env) -> None:
    await env.inbound("/cancel")
    assert env.fake.cancels == [] and env.fake.delivered == []
    assert "沒有可以撤回" in env.tg.texts()[-1]


async def test_cancel_reports_a_message_that_already_went_in(env: Env) -> None:
    await env.inbound("first")
    await env.inbound("second")
    env.fake.cancel_results["k1"] = "delivered"
    await env.inbound("/cancel")
    # Not texts()[-1]: k1 now reads as delivered, so the pane's working status may follow.
    reply = next(t for t in env.tg.texts() if "已撤回" in t)
    assert "已撤回 1 則" in reply and "1 則已經送進分格" in reply


async def test_cancel_leaves_another_chats_messages_alone(env: Env) -> None:
    env.store.bind("pane-2", Location("telegram", "default", "-100", "51", "web"))
    await env.inbound("for web", thread="51")
    await env.inbound("for api")
    await env.inbound("/cancel")
    assert env.fake.cancels == ["k2"]


async def test_cancel_from_a_stranger_does_nothing(env: Env) -> None:
    await env.inbound("mine")
    await env.inbound("/cancel", sender="99")
    assert env.fake.cancels == []


async def test_cancel_drops_lines_still_being_joined(env: Env, monkeypatch) -> None:
    monkeypatch.setattr(mgr_mod, "DEBOUNCE_S", 0.2)
    await env.inbound("typo line", wait=False)
    await env.inbound("/cancel")
    await asyncio.sleep(0.3)
    assert env.fake.delivered == [] and "已撤回 1 則" in env.tg.texts()[-1]


async def test_stop_reply_says_how_many_are_still_queued(env: Env) -> None:
    await env.inbound("queued one")
    await env.inbound("stop")
    assert env.fake.interrupts == ["pane-1"]
    assert env.tg.texts()[-1] == MSG_INTERRUPTED + "（還有 1 則在排隊；傳 /cancel 撤回）"


async def test_busy_acknowledgement_carries_cancel_and_stop_buttons(env: Env) -> None:
    env.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "running"}
    await env.inbound("while busy")
    assert env.tg.buttons[MSG_RECEIVED_BUSY] == BUSY_BUTTONS


NO_BUTTONS = Capabilities(threads=True, create_location=True, edit=True, typing=True,
                          buttons=False, text_limit=4000)


async def test_without_buttons_the_busy_reply_says_what_to_type(env: Env) -> None:
    env.tg.capabilities = NO_BUTTONS
    env.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "running"}
    await env.inbound("while busy")
    assert env.tg.buttons == {}
    assert env.tg.texts()[-1] == MSG_RECEIVED_BUSY + "\n可直接輸入：/cancel 撤回排隊中的訊息 · stop 中斷分格"


async def test_without_buttons_the_stop_reply_says_how_to_resume(env: Env) -> None:
    env.tg.capabilities = NO_BUTTONS
    await env.inbound("stop")
    assert env.tg.texts()[-1] == MSG_INTERRUPTED + "\n可直接輸入：/resume 繼續"


@pytest.mark.parametrize("text", ["<@U123> stop", "@navide_bot stop", "@navide_bot /stop"])
async def test_a_stop_addressed_to_the_bot_still_stops(env: Env, text: str) -> None:
    env.tg.status.identity = "@navide_bot"
    await env.inbound(text)
    assert env.fake.interrupts == ["pane-1"] and env.fake.delivered == []


async def test_cancel_and_resume_addressed_to_the_bot_are_commands(env: Env) -> None:
    env.tg.status.identity = "@navide_bot"
    await env.inbound("wrong")
    await env.inbound("<@U123> /cancel")
    assert env.fake.cancels == ["k1"]
    env.fake.states["pane-1"] = {"exists": True, "busy": False, "display_status": "stopped"}
    await env.inbound("@navide_bot /resume")
    assert env.fake.resumes == ["pane-1"] and len(env.fake.delivered) == 1


async def test_cancel_button_withdraws_like_the_command(env: Env) -> None:
    await env.inbound("wrong")
    await env.inbound("", callback=CANCEL_CALLBACK)
    assert env.fake.cancels == ["k1"] and "已撤回 1 則" in env.tg.texts()[-1]


async def test_stop_button_interrupts_like_the_command(env: Env) -> None:
    stop_cb = next(data for _, data in BUSY_BUTTONS if data != CANCEL_CALLBACK)
    await env.inbound("", callback=stop_cb)
    assert env.fake.interrupts == ["pane-1"] and env.fake.delivered == []


async def test_buttons_from_a_stranger_do_nothing(env: Env) -> None:
    await env.inbound("mine")
    for _, data in BUSY_BUTTONS:
        await env.inbound("", callback=data, sender="99")
    assert env.fake.cancels == [] and env.fake.interrupts == []


# --- a stopped pane is not left deaf to the chat ------------------------------------

STOPPED = {"exists": True, "busy": False, "display_status": "stopped"}


async def test_a_chat_message_resumes_a_stopped_pane(env: Env) -> None:
    env.fake.states["pane-1"] = dict(STOPPED)
    await env.inbound("the right one")
    assert env.fake.resumes == ["pane-1"] and len(env.fake.delivered) == 1


async def test_a_pane_that_is_not_stopped_is_not_resumed(env: Env) -> None:
    await env.inbound("hello")
    assert env.fake.resumes == [] and len(env.fake.delivered) == 1


@pytest.mark.parametrize("word", ["stop", "/cancel"])
async def test_commands_leave_a_stopped_pane_stopped(env: Env, word: str) -> None:
    env.fake.states["pane-1"] = dict(STOPPED)
    await env.inbound(word)
    assert env.fake.resumes == []


async def test_stop_reply_offers_a_resume_button(env: Env) -> None:
    await env.inbound("stop")
    assert env.tg.buttons[MSG_INTERRUPTED] == RESUME_BUTTONS


async def test_resume_button_resumes_without_delivering_anything(env: Env) -> None:
    env.fake.states["pane-1"] = dict(STOPPED)
    await env.inbound("", callback=RESUME_CALLBACK)
    assert env.fake.resumes == ["pane-1"] and env.fake.delivered == []
    assert env.tg.texts()[-1] == MSG_RESUMED


async def test_resume_button_on_a_pane_that_is_not_stopped_says_so(env: Env) -> None:
    await env.inbound("", callback=RESUME_CALLBACK)
    assert env.fake.resumes == [] and env.tg.texts()[-1] == MSG_NOT_STOPPED


async def test_resume_button_from_a_stranger_does_nothing(env: Env) -> None:
    env.fake.states["pane-1"] = dict(STOPPED)
    await env.inbound("", callback=RESUME_CALLBACK, sender="99")
    assert env.fake.resumes == []


async def test_binding_routing_and_unbound_topic(env: Env) -> None:
    env.store.bind("pane-2", Location("telegram", "default", "-100", "51", "web"))
    await env.inbound("to one", thread="50")
    await env.inbound("to two", thread="51")
    assert [d[0] for d in env.fake.delivered] == ["pane-1", "pane-2"]
    await env.inbound("nowhere", thread="52")
    assert env.tg.texts()[-1] == MSG_NOT_BOUND and len(env.fake.delivered) == 2


async def test_alias_follows_rebuilt_pane(env: Env) -> None:
    env.fake.aliases["pane-1"] = "pane-1b"
    await env.inbound("hello")
    assert env.fake.delivered[-1][0] == "pane-1b"
    assert [b.pane_id for b in env.store.bindings()] == ["pane-1b"]


async def test_outbound_after_turn_complete_only(env: Env) -> None:
    await env.inbound("do it")
    # Still queued: a turn ending now is the one the message is waiting behind. It is
    # not this message's reply, but the bound chat still hears it, from the keyboard.
    env.turn_complete("pane-1", "not the reply")
    await _until(lambda: "✅ 完成 · 🤖 pane-1\nnot the reply" in env.tg.texts())
    env.fake.verdicts["k1"] = {"status": "delivered"}
    await _until(lambda: _status_posted(env))
    env.turn_complete("pane-1", "the **answer**")
    await _until(lambda: "✅ 完成 · 💬 alice\nthe **answer**" in env.tg.texts())
    loc = next(loc for loc, t in env.tg.sent if t.endswith("the **answer**"))
    assert (loc.chat_id, loc.thread_id) == ("-100", "50")
    assert any(text.startswith("✅") for _, text in env.tg.edits)
    assert env.tg.typing >= 1
    # A later turn with no new message is relayed too, as a local turn.
    env.turn_complete("pane-1", "unsolicited")
    await _until(lambda: "✅ 完成 · 🤖 pane-1\nunsolicited" in env.tg.texts())


async def test_long_reply_is_chunked(env: Env) -> None:
    await env.inbound("go")
    env.fake.verdicts["k1"] = {"status": "delivered"}
    await _until(lambda: MSG_WORKING in env.tg.texts())
    env.turn_complete("pane-1", "\n".join("x" * 99 for _ in range(100)))
    await _until(lambda: sum(1 for t in env.tg.texts() if "xxx" in t) == 3)


async def test_busy_pane_gets_received_status_message(env: Env) -> None:
    env.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "running"}
    await env.inbound("queued please")
    assert env.tg.texts()[-1] == MSG_RECEIVED_BUSY
    status_id = str(len(env.tg.sent))
    env.fake.verdicts["k1"] = {"status": "delivered"}
    await _until(lambda: any(mid == status_id and t == MSG_WORKING for mid, t in env.tg.edits))
    assert env.tg.texts().count(MSG_WORKING) == 0  # edited in place, not re-sent


async def test_status_edits_stop_after_three_failures(env: Env) -> None:
    await env.inbound("go")
    env.tg.fail_edits = True
    env.fake.verdicts["k1"] = {"status": "delivered"}
    await asyncio.sleep(0.4)
    assert len(env.tg.edits) == 3


def _slow_status(env: Env, delay: float, *, fail: bool = False) -> list[tuple[str, str, str]]:
    """Make the status message's send hang ``delay`` s after its text reached the chat
    (then fail, if ``fail``); returns one log of ("send"/"edit", id, text) in wire order."""
    wire: list[tuple[str, str, str]] = []
    send_text, edit_text = env.tg.send_text, env.tg.edit_text

    async def send(loc, text, *, buttons=None):
        ids = await send_text(loc, text, buttons=buttons)
        wire.append(("send", ids[0], text))
        if text == MSG_WORKING:
            await asyncio.sleep(delay)
            if fail:
                raise RuntimeError("status send timed out")
        return ids

    async def edit(loc, message_id, text):
        await edit_text(loc, message_id, text)
        wire.append(("edit", message_id, text))

    env.tg.send_text, env.tg.edit_text = send, edit
    return wire


async def test_a_turn_ending_while_the_status_send_is_in_flight_still_marks_it_done(env: Env) -> None:
    wire = _slow_status(env, 0.05)
    await env.inbound("go")
    env.fake.verdicts["k1"] = {"status": "delivered"}
    await _until(lambda: MSG_WORKING in env.tg.texts())
    env.turn_complete("pane-1", "the answer")  # before the status message's id is back
    reply = "✅ 完成 · 💬 alice\nthe answer"
    await _until(lambda: reply in env.tg.texts())
    status_id = next(mid for kind, mid, text in wire if kind == "send" and text == MSG_WORKING)
    done = [i for i, (kind, mid, text) in enumerate(wire)
            if kind == "edit" and mid == status_id and text.startswith("✅ 完成（")]
    assert done, wire  # edited in place, as when the id was back in time
    assert done[0] < wire.index(("send", wire[-1][1], reply)), wire  # still ahead of the reply
    assert [t for t in env.tg.texts() if t.startswith("✅ 完成（")] == []  # no second status
    assert env.tg.texts()[-1] == reply


async def test_a_status_send_that_never_returns_its_id_gets_a_fresh_done(env: Env, monkeypatch) -> None:
    monkeypatch.setattr(mgr_mod, "STATUS_SEND_WAIT_S", 0.2, raising=False)
    wire = _slow_status(env, 1.5, fail=True)
    submitted: dict[str, float] = {}
    send = env.m.mirror.send

    async def timed(loc, text, **kw):
        submitted.setdefault(text, time.monotonic())
        return await send(loc, text, **kw)

    env.m.mirror.send = timed
    await env.inbound("go")
    env.fake.verdicts["k1"] = {"status": "delivered"}
    await _until(lambda: MSG_WORKING in env.tg.texts())
    ended = time.monotonic()
    env.turn_complete("pane-1", "the answer")
    reply = "✅ 完成 · 💬 alice\nthe answer"
    await _until(lambda: reply in env.tg.texts())
    # The reply waited out the bound, not the stuck send (which took 1.5 s on the wire).
    assert submitted[reply] - ended < 1.0
    texts = env.tg.texts()
    fresh = [i for i, t in enumerate(texts) if t.startswith("✅ 完成（")]
    assert len(fresh) == 1 and fresh[0] < texts.index(reply), wire
    assert texts[-1] == reply


async def test_delivery_failure_posts_notice(env: Env) -> None:
    await env.inbound("go")
    env.fake.verdicts["k1"] = {"status": "failed", "reason": "pane-closed"}
    await _until(lambda: any("pane-closed" in t for t in env.tg.texts()))


async def test_delivery_failure_names_the_pane_and_offers_a_resend(env: Env) -> None:
    """inject-failed 2026-11-15: the warning did not say which pane, and the text was gone."""
    env.m._seams.pane_directory = lambda: [{"pane_id": "pane-1", "name": "Appletoken指揮"}]
    await env.inbound("please do the thing")
    env.fake.verdicts["k1"] = {"status": "failed", "reason": "inject-timeout"}
    notice = "⚠️ 訊息沒有送進分格「Appletoken指揮」（inject-timeout）"
    await _until(lambda: notice in env.tg.texts())
    [(label, data)] = env.tg.buttons[notice]
    assert label == "🔁 排回佇列" and data.startswith("nv7:")

    await env.inbound("", callback=data)
    assert [d[1] for d in env.fake.delivered] == ["please do the thing", "please do the thing"]
    # One press, one resend: the same button again is expired, not a third copy.
    await env.inbound("", callback=data)
    assert len(env.fake.delivered) == 2
    assert env.tg.texts()[-1] == mgr_mod.MSG_RESEND_EXPIRED


async def test_a_resend_button_only_works_in_its_own_chat(env: Env) -> None:
    await env.inbound("go")
    env.fake.verdicts["k1"] = {"status": "failed", "reason": "inject-failed"}
    await _until(lambda: any(t.startswith("⚠️ 訊息沒有送進分格") for t in env.tg.texts()))
    [(_, data)] = next(b for t, b in env.tg.buttons.items() if t.startswith("⚠️ 訊息沒有送進分格"))
    await env.inbound("", callback=data, chat="-200")
    assert len(env.fake.delivered) == 1


async def test_held_gone_posts_notice(env: Env, monkeypatch) -> None:
    monkeypatch.setattr(mgr_mod, "HOLD_FAILURE_AFTER_S", 0.0)
    await env.inbound("go")
    env.fake.verdicts["k1"] = {"status": "queued", "hold": {"key": "gone"}}
    await _until(lambda: any("gone" in t for t in env.tg.texts()))
    await asyncio.sleep(0.05)
    assert sum("gone" in t for t in env.tg.texts()) == 1


async def test_awaiting_posts_relay_prompt_once(env: Env) -> None:
    await env.inbound("go")
    env.fake.verdicts["k1"] = {"status": "delivered"}
    await _until(lambda: MSG_WORKING in env.tg.texts())
    env.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "awaiting"}
    env.fake.kind = "question"
    env.fake.options = ["Keep", "Discard"]
    await _until(lambda: any(t.startswith("⏸ 分格需要確認（question）") for t in env.tg.texts()))
    await asyncio.sleep(0.1)
    assert sum(_is_prompt(t) for t in env.tg.texts()) == 1


async def test_kill_switch_stops_everything(env: Env) -> None:
    await env.m.set_global_enabled(False)
    assert env.tg.status.lifecycle == "stopped"
    assert env.m.list()["enabled"] is False
    await env.inbound("ignored")
    assert env.fake.delivered == []
    await env.m.set_global_enabled(True)
    assert env.adapters["telegram"].status.lifecycle == "ready"


async def test_same_token_is_refused_on_second_platform(env: Env) -> None:
    result = await env.m.configure("discord", {}, {"token": "tok-A"})
    assert not result["ok"] and "telegram" in result["error"]
    assert "channel-discord" not in env.fake.secrets
    assert (await env.m.configure("discord", {}, {"token": "tok-B"}))["ok"]


async def test_pane_unregister_keeps_binding(env: Env) -> None:
    # Unregister also means rebuild / detach / workspace switch: never unbind here.
    env.m.on_pane_activity("pane-1", None)
    await asyncio.sleep(0.05)
    assert [b.pane_id for b in env.store.bindings()] == ["pane-1"]


async def test_bind_new_creates_topic_and_status_broadcast(env: Env) -> None:
    result = await env.m.bind("pane-9", "api-refactor", "telegram", "new", "-100")
    assert result["ok"] and result["binding"]["thread_id"] == "77"
    assert result["binding"]["title"] == "api-refactor"
    await _until(lambda: any(e == "channels.status" and p["platform"] == "telegram" for e, p in env.fake.events))


async def test_remove_platform_clears_secret_and_bindings(env: Env) -> None:
    await env.m.remove("telegram")
    assert env.fake.secrets["channel-telegram-default"] is None
    assert env.store.bindings() == [] and env.store.list_allow(None) == []
    assert env.tg.status.lifecycle == "stopped"


async def test_fifty_queued_messages_all_go_in_in_order(clocked) -> None:
    env, clock = clocked
    texts = [f"m{i}" for i in range(50)]
    for text in texts:
        await env.inbound(text)
        clock.t += 3  # typed over a few minutes: the per-minute rate is its own guard
    assert [d[1] for d in env.fake.delivered] == texts
    assert sum("則在排隊" in t for t in env.tg.texts()) == 1  # the backlog said once


async def test_a_human_burst_past_the_agent_limit_is_delivered(env: Env) -> None:
    # The window's agent-to-agent guard is 5 per pair per minute; a person typing
    # eight short lines in a row is not a message storm.
    for i in range(8):
        await env.inbound(f"line {i}")
    assert len(env.fake.delivered) == 8


async def test_no_chat_rate_cap_by_default(env: Env) -> None:
    assert env.store.chat_rate_max() is None
    texts = [f"line {i}" for i in range(50)]
    for text in texts:
        await env.inbound(text)
    assert [d[1] for d in env.fake.delivered] == texts


async def test_a_resend_loop_is_paused_and_said_once(clocked) -> None:
    env, clock = clocked
    for _ in range(mgr_mod.REPEAT_LIMIT + 3):
        await env.inbound("same again")
        clock.t += 1
    assert [d[1] for d in env.fake.delivered] == ["same again"] * mgr_mod.REPEAT_LIMIT
    notice = mgr_mod.MSG_REPEAT_PAUSED.format(n=mgr_mod.REPEAT_LIMIT + 1, seconds=60)
    assert env.tg.texts().count(notice) == 1
    await env.inbound("something else")  # other text goes in meanwhile
    assert env.fake.delivered[-1][1] == "something else"
    clock.t += mgr_mod.REPEAT_WINDOW_S  # the loop stopped for a whole window
    await env.inbound("same again")
    assert env.fake.delivered[-1][1] == "same again"


async def test_a_line_repeated_now_and_then_is_not_a_loop(clocked) -> None:
    env, clock = clocked
    for _ in range(6):
        await env.inbound("status?")
        clock.t += mgr_mod.REPEAT_WINDOW_S / 2
    assert len(env.fake.delivered) == 6


async def test_chat_rate_cap_refuses_with_a_resend_hint_then_recovers(clocked) -> None:
    env, clock = clocked
    env.store.set_chat_rate_max(3)
    for i in range(4):
        await env.inbound(f"m{i}")
        clock.t += 1
    assert len(env.fake.delivered) == 3
    notice = env.tg.texts()[-1]
    assert "沒有送進" in notice and "重送" in notice and "57" in notice
    clock.t += mgr_mod.CHAT_RATE_WINDOW_S
    await env.inbound("later")
    assert len(env.fake.delivered) == 4


async def test_chat_rate_cap_is_per_sender(clocked) -> None:
    env, clock = clocked
    env.store.set_chat_rate_max(2)
    env.store.add_allow("telegram", "8", "bob", 1)
    for i in range(3):
        await env.inbound(f"a{i}")
    await env.inbound("b0", sender="8")
    assert len(env.fake.delivered) == 3


async def test_second_message_queued_behind_first_turn_still_gets_its_reply(env: Env) -> None:
    await env.inbound("first")
    env.fake.verdicts["k1"] = {"status": "delivered"}
    await _until(lambda: MSG_WORKING in env.tg.texts())
    await env.inbound("second")  # sits in the pane's queue behind turn 1
    await asyncio.sleep(0.05)
    env.turn_complete("pane-1", "reply one")
    await _until(lambda: _said(env, "reply one"))
    env.fake.verdicts["k2"] = {"status": "delivered"}  # now injected
    await asyncio.sleep(0.05)
    env.turn_complete("pane-1", "reply two")
    await _until(lambda: _said(env, "reply two"))


async def test_second_message_not_rearmed_after_unbind(env: Env) -> None:
    await env.inbound("first")
    await env.m.unbind("pane-1")
    env.fake.verdicts["k1"] = {"status": "delivered"}
    await asyncio.sleep(0.05)
    env.turn_complete("pane-1", "orphan reply")
    await asyncio.sleep(0.05)
    assert "orphan reply" not in env.tg.texts()


async def test_unbind_tells_the_chat_it_was_disconnected(env: Env) -> None:
    await env.m.unbind("pane-1", pane_name="api-refactor")
    await _until(lambda: any(t.startswith("🔌") for t in env.tg.texts()))
    assert "🔌 這個聊天室已和分格「api-refactor」中斷連接，之後的訊息不會再送進分格。" in env.tg.texts()
    assert env.store.bindings() == []


async def test_bind_tells_the_chat_which_pane_it_drives(env: Env) -> None:
    await env.m.unbind("pane-1")
    res = await env.m.bind("pane-2", "api-refactor", "telegram", "existing", "-100", "50")
    assert res["ok"] is True
    await _until(lambda: any(t.startswith("🔗") for t in env.tg.texts()))
    assert "🔗 已連接分格「api-refactor」，在這裡傳的訊息會送進這個分格；傳 stop 可以中斷。" in env.tg.texts()


def _seen_dm(env: Env, chat_id: str, kind: str = "private") -> None:
    """The bot saw a DM from ``chat_id``: the adapter records it before the sender gate."""
    env.tg.known_locations = lambda: [{"chat_id": chat_id, "title": "stranger", "kind": kind,  # type: ignore[attr-defined]
                                       "supports_topics": False}]


async def _bound_text(env: Env, adapter: FakeAdapter, needle: str = "分格「api-refactor」") -> str:
    await _until(lambda: any(needle in t for t in adapter.texts()))
    return next(t for t in adapter.texts() if needle in t)


async def test_binding_a_stranger_dm_says_its_sender_must_be_approved_first(env: Env) -> None:
    _seen_dm(env, "42")

    res = await env.m.bind("pane-2", "api-refactor", "telegram", "existing", "42", "")

    assert res["ok"] is True and res["needs_approval"] is True
    assert any(b.pane_id == "pane-2" and b.chat_id == "42" for b in env.store.bindings())  # the bind stands
    text = await _bound_text(env, env.tg)
    assert text == mgr_mod.MSG_BOUND_NEEDS_APPROVAL.format(name="api-refactor", how=mgr_mod.MSG_APPROVE_SEND_FIRST)
    assert "私訊" in text and "Telegram" not in text  # the card is in the user's direct messages, on any platform
    assert not env.m.gate.is_allowed("telegram", "42")  # telling the truth admits nobody


async def test_binding_quotes_the_pairing_code_already_waiting_for_that_chat(env: Env) -> None:
    await env.inbound("hello", sender="42", chat="42", thread="", direct=True)
    code = next(r.code for r in env.store.list_pairing("telegram") if r.sender_id == "42")
    _seen_dm(env, "42")

    res = await env.m.bind("pane-2", "api-refactor", "telegram", "existing", "42", "")

    assert res["needs_approval"] is True
    text = await _bound_text(env, env.tg)
    assert f"{code[:4]}-{code[4:]}" in text
    assert mgr_mod.MSG_APPROVE_SEND_FIRST not in text


async def test_binding_does_not_quote_an_expired_code_or_another_chats(env: Env) -> None:
    env.store.add_pairing(PairingRequest("telegram", "AAAABBBB", "42", "old", "42", 1))
    env.store.add_pairing(PairingRequest("telegram", "CCCCDDDD", "43", "other", "43", int(time.time())))
    _seen_dm(env, "42")

    await env.m.bind("pane-2", "api-refactor", "telegram", "existing", "42", "")

    text = await _bound_text(env, env.tg)
    assert "AAAA" not in text and "CCCC" not in text
    assert mgr_mod.MSG_APPROVE_SEND_FIRST in text


async def test_binding_an_approved_dm_is_exactly_the_plain_confirmation(env: Env) -> None:
    env.store.add_allow("telegram", "42", "bob", 1)
    _seen_dm(env, "42")

    res = await env.m.bind("pane-2", "api-refactor", "telegram", "existing", "42", "")

    assert set(res) == {"ok", "binding"}
    assert await _bound_text(env, env.tg) == mgr_mod.MSG_BOUND.format(name="api-refactor")


async def test_a_dm_remembered_in_the_store_counts_as_direct(env: Env) -> None:
    env.store.remember_chat("telegram", mgr_mod._bot_key(env.tg), "42", "bob", "direct", False, 1)  # noqa: SLF001

    assert (await env.m.bind("pane-2", "api-refactor", "telegram", "existing", "42", ""))["needs_approval"] is True


async def test_a_chat_of_unknown_kind_is_not_taken_for_a_dm(env: Env) -> None:
    """Never seen, or seen without a type: only "nobody is allowed on this bot" can be said."""
    res = await env.m.bind("pane-2", "api-refactor", "telegram", "existing", "42", "")

    assert set(res) == {"ok", "binding"}
    assert await _bound_text(env, env.tg) == mgr_mod.MSG_BOUND.format(name="api-refactor")


async def test_a_group_on_a_bot_with_nobody_allowed_is_flagged(env: Env) -> None:
    b = await _second_bot(env)

    res = await env.m.bind("pane-2", "api-refactor", "telegram", "existing", "-100", "50", account="bot-b1")

    assert res["needs_approval"] is True
    assert mgr_mod.MSG_APPROVE_SEND_FIRST in await _bound_text(env, b)


async def test_a_group_on_a_bot_with_someone_allowed_is_the_plain_confirmation(env: Env) -> None:
    await env.m.unbind("pane-1")

    res = await env.m.bind("pane-2", "api-refactor", "telegram", "existing", "-100", "50")

    assert set(res) == {"ok", "binding"}


async def test_another_platforms_dm_is_judged_by_the_bot_not_by_its_chat_id(env: Env) -> None:
    """Off Telegram a DM's chat id is not its user's id, so ``is_allowed(chat_id)`` means nothing."""
    assert (await env.m.configure("discord", {}, {"token": "tok-" + "D"}))["ok"]
    d = env.adapters["discord"]
    d.known_locations = lambda: [{"chat_id": "900", "title": "dm", "kind": "direct",  # type: ignore[attr-defined]
                                  "supports_topics": False}]

    alone = await env.m.bind("pane-2", "api-refactor", "discord", "existing", "900", "")
    assert alone["needs_approval"] is True
    env.store.add_allow("discord", "7", "alice", 1)
    linked = await env.m.bind("pane-2", "api-refactor", "discord", "existing", "900", "")
    assert "needs_approval" not in linked


async def test_rebind_of_a_refused_chat_posts_nothing_new(env: Env) -> None:
    _seen_dm(env, "42")
    await env.m.bind("pane-2", "api-refactor", "telegram", "existing", "42", "")
    await _bound_text(env, env.tg)
    before = list(env.tg.texts())

    res = await env.m.rebind("pane-2", "pane-3")

    assert "needs_approval" not in res
    await env.m.wait_idle()
    assert env.tg.texts() == before


async def test_a_chat_cannot_be_bound_to_a_cli_sign_in_pane(env: Env) -> None:
    """What a sign-in pane prints (an authorization URL, a pasted code) must not reach a chat."""
    env.m._seams.is_login_pane = lambda pane_id: pane_id == "pane-2"  # noqa: SLF001

    res = await env.m.bind("pane-2", "claude-login", "telegram", "existing", "-300", "")

    assert res["ok"] is False
    assert res["error"] == mgr_mod.MSG_LOGIN_PANE
    assert all(b.pane_id != "pane-2" for b in env.store.bindings())


async def test_unbind_on_close_says_the_pane_closed(env: Env) -> None:
    await env.m.unbind("pane-1", reason="closed", pane_name="api-refactor")
    await _until(lambda: any(t.startswith("🔌") for t in env.tg.texts()))
    assert "🔌 分格「api-refactor」已關閉，這個聊天室已中斷連接。" in env.tg.texts()


async def test_unbind_of_an_unbound_pane_posts_nothing(env: Env) -> None:
    await env.m.unbind("no-such-pane")
    await asyncio.sleep(0.05)
    assert not any(t.startswith("🔌") for t in env.tg.texts())


async def test_seen_chats_survive_a_restart(env: Env, tmp_path) -> None:
    await env.inbound("hi", chat="-200", thread="")
    assert [c["chat_id"] for c in env.m.locations("telegram")["locations"]] == ["-200"]
    # A fresh manager over the same database (a backend restart) still lists it.
    again = ChannelManager(ChannelStore(env.db), env.fake.seams(),
                           factory_for=lambda _p: lambda _c, secret, _s: FakeAdapter("telegram", secret["token"]))
    await again.start()
    try:
        assert [c["chat_id"] for c in again.locations("telegram")["locations"]] == ["-200"]
    finally:
        await again.stop()


async def test_a_new_bot_token_does_not_offer_the_old_bots_chats(env: Env) -> None:
    await env.inbound("hi", chat="-200", thread="")
    assert (await env.m.configure("telegram", {}, {"token": "tok-B"}))["ok"]
    assert env.m.locations("telegram")["locations"] == []
    # Switching back offers them again: nothing was thrown away.
    assert (await env.m.configure("telegram", {}, {"token": "tok-A"}))["ok"]
    assert [c["chat_id"] for c in env.m.locations("telegram")["locations"]] == ["-200"]


async def test_bind_and_unbind_notices_keep_their_order(env: Env) -> None:
    await env.m.unbind("pane-1")
    await _until(lambda: any(t.startswith("🔌") for t in env.tg.texts()))
    env.tg.sent.clear()
    real = env.tg.send_text

    async def slow_bound(loc, text, **kw):
        if text.startswith("🔗"):
            await asyncio.sleep(0.05)  # the platform is slow on the first one
        return await real(loc, text, **kw)
    env.tg.send_text = slow_bound
    assert (await env.m.bind("pane-2", "b", "telegram", "existing", "-100", "50"))["ok"]
    await env.m.unbind("pane-2")
    await _until(lambda: len(env.tg.texts()) == 2)
    assert [t[0] for t in env.tg.texts()] == ["🔗", "🔌"]


async def test_a_chat_held_by_a_closed_pane_can_be_taken(env: Env) -> None:
    # pane-1 closed without its unbind reaching the backend (renderer crash,
    # backend down): its binding must not lock the chat away for good.
    env.fake.gone.add("pane-1")
    res = await env.m.bind("pane-2", "b", "telegram", "existing", "-100", "50")
    assert res["ok"] is True
    assert [b.pane_id for b in env.store.bindings()] == ["pane-2"]


async def test_a_failed_seen_chat_write_still_delivers_the_message(env: Env, monkeypatch) -> None:
    def boom(*_a, **_k):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(env.store, "remember_chat", boom)
    await env.inbound("do the thing")
    assert [t for _, t, _ in env.fake.delivered] == ["do the thing"]


async def test_a_failed_seen_chat_write_does_not_fail_an_approval(env: Env, monkeypatch) -> None:
    await env.inbound("hello", sender="99", chat="99", thread="", direct=True)
    code = env.store.list_pairing("telegram")[0].code

    def boom(*_a, **_k):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(env.store, "remember_chat", boom)
    res = await env.m.pairing_approve("telegram", code)
    assert res["ok"] is True
    assert env.store.is_allowed("telegram", "99")


async def test_a_failed_bind_notice_keeps_the_binding_and_is_not_retried(env: Env) -> None:
    await env.m.unbind("pane-1")
    await _until(lambda: any(t.startswith("🔌") for t in env.tg.texts()))
    calls = 0

    async def failing(loc, text, **kw):
        nonlocal calls
        calls += 1
        raise RuntimeError("429 Too Many Requests")
    env.tg.send_text = failing
    assert (await env.m.bind("pane-2", "b", "telegram", "existing", "-100", "50"))["ok"] is True
    await asyncio.sleep(0.1)
    assert calls == 1
    assert [b.pane_id for b in env.store.bindings()] == ["pane-2"]


async def test_a_newly_seen_chat_announces_a_change_once(env: Env) -> None:
    env.fake.events.clear()
    await env.inbound("hi", chat="-300", thread="")
    await env.inbound("again", chat="-300", thread="")
    assert [e for e, _ in env.fake.events].count("channels.changed") == 1


async def test_approved_pairing_lists_the_dm_without_another_message(env: Env) -> None:
    await env.inbound("hello", sender="99", chat="99", thread="", direct=True)
    code = env.store.list_pairing("telegram")[0].code
    await env.m.pairing_approve("telegram", code)
    locs = env.m.locations("telegram")["locations"]
    assert {"chat_id": "99", "kind": "direct"}.items() <= next(c for c in locs if c["chat_id"] == "99").items()


async def test_a_chat_held_by_another_pane_is_refused_until_released(env: Env) -> None:
    # pane-1 holds telegram -100 / thread 50 (fixture); pane-2 must not take it silently.
    res = await env.m.bind("pane-2", "b", "telegram", "existing", "-100", "50")
    assert res["ok"] is False and res["holder_pane_id"] == "pane-1"
    assert [b.pane_id for b in env.store.bindings()] == ["pane-1"]
    await env.m.unbind("pane-1")
    res = await env.m.bind("pane-2", "b", "telegram", "existing", "-100", "50")
    assert res["ok"] is True
    assert [b.pane_id for b in env.store.bindings()] == ["pane-2"]


async def test_a_turn_end_split_over_two_lines_replies_once_with_its_text(env: Env) -> None:
    # Claude writes one message as two end_turn lines: thinking only, then the text
    # (2026-10-14 09:36:47 / 09:36:52). The first must not answer the chat with nothing.
    await env.inbound("你有什麼建議")
    env.fake.verdicts["k1"] = {"status": "delivered"}
    await _until(lambda: _status_posted(env))
    env.turn_complete("pane-1", "")
    await asyncio.sleep(0.05)
    env.turn_complete("pane-1", "我的建議")
    await _until(lambda: _said(env, "我的建議"))
    assert any(text.startswith("✅ 完成") for _, text in env.tg.edits)
    await asyncio.sleep(0.3)  # past the grace
    assert not _said(env, mgr_mod.MSG_EMPTY_REPLY)
    assert sum("我的建議" in t for t in env.tg.texts()) == 1


async def test_a_turn_that_ends_without_text_still_says_so_after_the_grace(env: Env) -> None:
    await env.inbound("go")
    env.fake.verdicts["k1"] = {"status": "delivered"}
    await _until(lambda: _status_posted(env))
    env.turn_complete("pane-1", "")
    await _until(lambda: _said(env, mgr_mod.MSG_EMPTY_REPLY))
    assert any(text.startswith("✅ 完成") for _, text in env.tg.edits)


async def test_an_unbound_chat_gets_nothing_from_a_held_textless_turn(env: Env, monkeypatch) -> None:
    # A textless turn end holds the run for its text. Unbinding inside that grace must drop
    # the hold: the next turn (typed at the keyboard) is not the disconnected chat's to read.
    # The grace is long so unbind (a db-thread hop first) is surely inside it on a loaded
    # runner; the dropped hold is checked by its cancelled timer, not by waiting it out.
    monkeypatch.setattr(mgr_mod, "EMPTY_TURN_GRACE_S", 60.0)
    await env.inbound("go")
    env.fake.verdicts["k1"] = {"status": "delivered"}
    await _until(lambda: MSG_WORKING in env.tg.texts())
    env.turn_complete("pane-1", "")
    await _until(lambda: "pane-1" in env.m._textless)
    timer = env.m._textless["pane-1"][1]
    await env.m.unbind("pane-1")
    await asyncio.sleep(0)
    assert timer.cancelled() and "pane-1" not in env.m._textless
    env.turn_complete("pane-1", "local-only output")
    await asyncio.sleep(0.1)
    assert not _said(env, "local-only output") and not _said(env, mgr_mod.MSG_EMPTY_REPLY)


async def test_running_watch_is_capped_but_late_reply_still_sent(clocked) -> None:
    env, clock = clocked
    await env.inbound("long job")
    env.fake.verdicts["k1"] = {"status": "delivered"}
    await _until(lambda: MSG_WORKING in env.tg.texts())
    pending = env.m._pending["pane-1"]
    clock.t += mgr_mod.RUN_WATCH_MAX_S + 1
    # The task lives on to probe for an awaiting prompt; only the indicators stop.
    await _until(lambda: env.tg.edits and env.tg.edits[-1][1] == mgr_mod.MSG_STILL_RUNNING)
    typing, edits = env.tg.typing, len(env.tg.edits)
    clock.t += 60
    await asyncio.sleep(0.1)
    assert (env.tg.typing, len(env.tg.edits)) == (typing, edits)  # indicators stopped
    env.turn_complete("pane-1", "finally")
    await _until(lambda: _said(env, "finally"))


# Claude Code's limit menu as the pane's screen shows it (whitespace as rendered).
_LIMIT_SCREEN = """
✻ Baked for 18s · done 1:21 AM

● Stop hook feedback
  ⎿ You've hit your weekly limit · resets Oct 16 at 12pm (Asia/Taipei)

✻ Churned for 1s · done 1:23 AM
────────────────────────────────
   What do you want to do?

   ❯ 1. Stop and wait for limit to reset
     2. Wait here, then continue automatically at Oct 16 at 12pm
     3. Switch to usage credits

   Enter to confirm · Esc to cancel
"""


async def test_usage_limit_menu_tells_the_chat_once_and_keeps_the_run(env: Env) -> None:
    await env.inbound("long job")
    env.fake.verdicts["k1"] = {"status": "delivered"}
    await _until(lambda: MSG_WORKING in env.tg.texts())
    env.fake.limit = {"menu": True, "screen": _LIMIT_SCREEN}  # the window: parked on the menu now
    await _until(lambda: _said(env, "額度已用完"))
    notice = next(t for t in env.tg.texts() if "額度已用完" in t)
    assert "Oct 16 at 12pm (Asia/Taipei) 重置" in notice
    assert "額度選單" in notice and "重置後的回覆會照樣送到這裡" in notice
    probes = env.fake.limit_probes
    await asyncio.sleep(0.1)
    assert sum("額度已用完" in t for t in env.tg.texts()) == 1  # one notice per episode
    assert env.fake.limit_probes == probes  # and no more probing once told
    assert "pane-1" in env.m._pending  # the run stays open
    env.turn_complete("pane-1", "done after the reset")
    await _until(lambda: _said(env, "done after the reset"))


async def test_usage_limit_until_names_the_reset_time(env: Env) -> None:
    until = time.mktime((2026, 10, 16, 12, 0, 0, 0, 0, -1))
    await env.inbound("long job")
    env.fake.verdicts["k1"] = {"status": "delivered"}
    await _until(lambda: MSG_WORKING in env.tg.texts())
    env.fake.limit = {"until": until * 1000, "buffer": ""}
    await _until(lambda: _said(env, "額度已用完"))
    notice = next(t for t in env.tg.texts() if "額度已用完" in t)
    assert "10/16 12:00 重置" in notice
    assert "額度選單" not in notice  # no menu on screen, so none is described


async def test_no_usage_limit_no_notice(env: Env) -> None:
    await env.inbound("job")
    env.fake.verdicts["k1"] = {"status": "delivered"}
    await _until(lambda: MSG_WORKING in env.tg.texts())
    env.fake.limit = {"buffer": "Enter to confirm · Esc to cancel"}  # some other picker
    await _until(lambda: env.fake.limit_probes >= 3)
    assert not _said(env, "額度已用完")


async def test_running_status_edits_carry_no_elapsed_seconds(clocked) -> None:
    env, clock = clocked
    await env.inbound("long job")
    env.fake.verdicts["k1"] = {"status": "delivered"}
    await _until(lambda: MSG_WORKING in env.tg.texts())
    clock.t += mgr_mod.STATUS_EDIT_EVERY_S + 1
    await _until(lambda: env.tg.edits)
    assert {text for _, text in env.tg.edits} == {MSG_WORKING}


async def test_pane_close_drops_pending_and_its_task(env: Env) -> None:
    await env.inbound("go")
    env.fake.verdicts["k1"] = {"status": "delivered"}
    await _until(lambda: MSG_WORKING in env.tg.texts())
    task = env.m._pending["pane-1"].task
    env.m.on_pane_activity("pane-1", None)
    assert "pane-1" not in env.m._pending
    await _until(lambda: task.done())
    assert task.cancelled()
    assert [b.pane_id for b in env.store.bindings()] == ["pane-1"]


# --- round 2 -------------------------------------------------------------------


async def test_offline_pane_gets_notice_and_keeps_binding(env: Env) -> None:
    env.fake.gone.add("pane-1")
    await env.inbound("hello?")
    assert env.tg.texts()[-1] == mgr_mod.MSG_OFFLINE
    assert env.fake.delivered == [] and len(env.store.bindings()) == 1
    env.fake.gone.clear()
    await env.inbound("back")
    assert env.fake.delivered[-1][0] == "pane-1"


async def test_rebind_moves_binding_and_running_watch(env: Env) -> None:
    await env.inbound("go")
    env.fake.verdicts["k1"] = {"status": "delivered"}
    await _until(lambda: MSG_WORKING in env.tg.texts())
    result = await env.m.rebind("pane-1", "pane-1n")
    assert result["ok"] and result["binding"]["pane_id"] == "pane-1n"
    assert [b.pane_id for b in env.store.bindings()] == ["pane-1n"]
    env.turn_complete("pane-1n", "reply after rebuild")
    await _until(lambda: _said(env, "reply after rebuild"))
    assert await env.m.rebind("nobody", "x") == {"ok": True}


async def test_bind_refuses_unknown_pane_but_accepts_placeholder(env: Env) -> None:
    env.fake.gone.add("ghost")
    assert await env.m.bind("ghost", "g", "telegram", "existing", "-100", "60") == {
        "ok": False, "error": "pane not found"}
    # A restore placeholder is registered, so it resolves (the fake knows every non-gone id).
    result = await env.m.bind("placeholder-1", "p", "telegram", "existing", "-100", "61")
    assert result["ok"] and result["binding"]["pane_id"] == "placeholder-1"


async def test_debounce_joins_quick_lines_but_not_stop_words(env: Env, monkeypatch) -> None:
    monkeypatch.setattr(mgr_mod, "DEBOUNCE_S", 0.3)
    await env.inbound("line one", wait=False)
    await env.inbound("line two", wait=False)
    await env.inbound("stop", wait=False)  # bypasses the buffer
    await _until(lambda: env.fake.interrupts == ["pane-1"])
    assert env.fake.delivered == []
    await env.m.wait_idle()
    assert env.fake.delivered == [("pane-1", "line one\nline two", "telegram:alice")]
    # Another sender / later message is its own delivery.
    env.store.add_allow("telegram", "8", "bob", 1)
    await env.inbound("from bob", sender="8")
    await env.inbound("later")
    await _until(lambda: len(env.fake.delivered) == 3)
    assert [d[1] for d in env.fake.delivered[1:]] == ["from bob", "later"]


async def _awaiting(env: Env, *, stale_off_config: bool = False) -> None:
    # The relay is always on; a stale ``permission_relay: false`` must not turn it off.
    if stale_off_config:
        env.store.upsert_account("telegram", {"permission_relay": False})
    await env.inbound("go")
    env.fake.verdicts["k1"] = {"status": "delivered"}
    working = notices.text(prompt_skills.language(env.fake.settings), "working")  # in the Navide language
    await _until(lambda: working in env.tg.texts())
    env.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "awaiting"}


def _relay_id(env: Env) -> str:
    return next(iter(env.m.relay._by_id))


def _relay_posted(env: Env) -> bool:
    """The relay prompt's message id is recorded. It comes back through the
    outbox after the fake has recorded the text, and an answer or a turn end
    in between finds no message to edit."""
    return any(req.message_id for req in env.m.relay._by_id.values())


def _is_prompt(text: str) -> bool:
    """A relay prompt in the chat: a question (or a permission without a card)
    opens on its head, a permission card on its bold question."""
    return text.startswith(("⏸", "**允許"))


async def _until_relay_prompt(env: Env) -> None:
    # The relay registers its id before the prompt is sent, so waiting on the id
    # alone lets a slow runner assert (or send the next message) before the
    # prompt has reached the chat. Wait for the prompt itself (it names its id), and its message id.
    await _until(lambda: env.m.relay._by_id and any(rid in t for rid in env.m.relay._by_id for t in env.tg.texts())
                 and _relay_posted(env))


async def test_stale_relay_off_config_is_ignored(env: Env) -> None:
    await _awaiting(env, stale_off_config=True)
    await _until(lambda: any(_is_prompt(t) for t in env.tg.texts()))
    assert env.m.relay._by_id != {}
    assert "⏸ 分格等待確認（permission）" not in env.tg.texts()


async def test_relay_on_prompt_buttons_and_yes(env: Env) -> None:
    import re

    await _awaiting(env)
    await _until(lambda: any(_is_prompt(t) for t in env.tg.texts()) and _relay_posted(env))
    rid = _relay_id(env)
    assert re.fullmatch(r"[a-km-z]{5}", rid)
    text = next(t for t in env.tg.texts() if _is_prompt(t))
    assert "Allow Bash(npm run build)?" in text and f"yes {rid} / no {rid}" in text
    delivered_before = len(env.fake.delivered)
    await env.inbound(f"YES {rid}")
    assert env.fake.answers == [("pane-1", {"kind": "permission", "choice": "allow"})]
    assert env.tg.texts()[-1] == "✅ 已送出：允許"
    assert len(env.fake.delivered) == delivered_before  # answered before the queue
    await env.inbound(f"no {rid}")  # single use
    assert env.tg.texts()[-1] == mgr_mod.MSG_RELAY_EXPIRED and len(env.fake.answers) == 1


async def test_relay_buttons_via_callback_and_question_option(env: Env) -> None:
    env.fake.kind = "question"
    env.fake.options = ["Keep", "Discard"]
    sent_buttons: list = []
    orig = env.tg.send_text

    async def capture(loc, text, *, buttons=None):
        if buttons:
            sent_buttons.append(buttons)
        return await orig(loc, text, buttons=buttons)

    env.tg.send_text = capture
    await _awaiting(env)
    await _until(lambda: sent_buttons and _relay_posted(env))
    rid = _relay_id(env)
    assert sent_buttons[0] == [("1. Keep", f"nv1:{rid}:1"), ("2. Discard", f"nv1:{rid}:2")]
    assert all(len(data.encode()) <= 64 for _, data in sent_buttons[0])
    await env.m.handle_inbound(InboundMessage(
        platform="telegram", account="default", chat_id="-100", thread_id="50", sender_id="7",
        sender_name="alice", text="", message_id="cb:1", is_direct=False, ts=time.time(),
        callback_data=f"nv1:{rid}:2"))
    await env.m.wait_idle()
    assert env.fake.answers == [("pane-1", {"kind": "question", "option": 2})]
    assert env.tg.texts()[-1] == "✅ 已送出：選項 2「Discard」"


async def test_relay_rejects_stranger_and_reports_seam_error(env: Env) -> None:
    await _awaiting(env)
    await _until_relay_prompt(env)
    rid = _relay_id(env)
    await env.inbound(f"yes {rid}", sender="99")  # not allowlisted: dropped by the gate
    assert env.fake.answers == [] and rid in env.m.relay._by_id
    env.fake.answer_result = {"ok": False, "error": "unsupported for aider"}
    await env.inbound(f"y {rid}")
    assert env.tg.texts()[-1] == "⚠️ 送出失敗：unsupported for aider"


async def test_relay_id_expires_when_pane_leaves_awaiting_or_ttl(clocked) -> None:
    env, clock = clocked
    await _awaiting(env)
    clock.t += 1  # the fake clock only moves when told: let the awaiting probe run
    await _until_relay_prompt(env)
    rid = _relay_id(env)
    env.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "running"}
    clock.t += 1  # let the probe run again
    await _until(lambda: env.m.relay._by_id == {})
    await env.inbound(f"yes {rid}")
    assert env.tg.texts()[-1] == mgr_mod.MSG_RELAY_EXPIRED
    # TTL
    req = env.m.relay.create("pane-1", "permission", [], Location("telegram", "default", "-100", "50"))
    clock.t += 1801
    await env.inbound(f"yes {req.id}")
    assert env.tg.texts()[-1] == mgr_mod.MSG_RELAY_EXPIRED and env.fake.answers == []


def _prompt_message(env: Env) -> tuple[str, str]:
    """(message id, text) of the relay prompt the FakeAdapter sent last."""
    i = max(n for n, t in enumerate(env.tg.texts()) if _is_prompt(t))
    return str(i + 1), env.tg.texts()[i]


async def test_relay_prompt_is_settled_when_the_pane_leaves_awaiting(clocked) -> None:
    # Answered or skipped at the keyboard: the chat's prompt must say so and drop
    # its buttons (an edit replaces the message), not wait to be pressed and fail.
    env, clock = clocked
    await _awaiting(env)
    clock.t += 1
    await _until_relay_prompt(env)
    mid, text = _prompt_message(env)
    env.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "running"}
    clock.t += 1
    await _until(lambda: any(m == mid for m, _ in env.tg.edits))
    assert (mid, f"{text}\n\n{mgr_mod.MSG_RELAY_DONE_LOCALLY}") in env.tg.edits


async def test_relay_prompt_is_settled_when_a_new_prompt_replaces_it(clocked) -> None:
    env, clock = clocked
    env.fake.prompt = "Allow Bash(rm -rf build)?"
    await _awaiting(env)
    clock.t += 1
    await _until_relay_prompt(env)
    mid, text = _prompt_message(env)
    env.fake.prompt = "Allow Bash(npm publish)?"
    clock.t += mgr_mod.AWAITING_PROBE_EVERY_S + 1
    await _until(lambda: any(m == mid for m, _ in env.tg.edits))
    assert (mid, f"{text}\n\n{mgr_mod.MSG_RELAY_SUPERSEDED}") in env.tg.edits


async def test_relay_prompt_is_settled_when_the_turn_ends(env: Env) -> None:
    await _awaiting(env)
    await _until_relay_prompt(env)
    mid, text = _prompt_message(env)
    env.turn_complete("pane-1", "done")
    await _until(lambda: any(m == mid for m, _ in env.tg.edits))
    assert (mid, f"{text}\n\n{mgr_mod.MSG_RELAY_TURN_ENDED}") in env.tg.edits


async def test_relay_prompt_answered_from_the_chat_is_settled(env: Env) -> None:
    await _awaiting(env)
    await _until_relay_prompt(env)
    mid, text = _prompt_message(env)
    await env.inbound(f"yes {_relay_id(env)}")
    assert env.tg.texts()[-1] == "✅ 已送出：允許"
    await _until(lambda: any(m == mid for m, _ in env.tg.edits))
    assert (mid, f"{text}\n\n{mgr_mod.MSG_RELAY_ANSWERED_IN_CHAT}允許") in env.tg.edits


async def test_relay_prompt_answered_against_a_stale_screen_is_settled(env: Env) -> None:
    env.fake.prompt = "Allow Bash(rm -rf build)?"
    await _awaiting(env)
    await _until_relay_prompt(env)
    mid, text = _prompt_message(env)
    rid = _relay_id(env)
    # The answer is what finds the screen changed here. The run's awaiting probe would
    # find it too and supersede the id first, so it waits until the answer is handled.
    probe = env.m._check_awaiting
    held = True

    async def check_awaiting(adapter, pane_id, pending):
        if not held:
            await probe(adapter, pane_id, pending)

    env.m._check_awaiting = check_awaiting
    env.fake.prompt = "Allow Bash(npm publish)?"
    await env.inbound(f"yes {rid}")
    held = False
    assert env.fake.answers == [] and mgr_mod.MSG_RELAY_PROMPT_CHANGED in env.tg.texts()
    await _until(lambda: any(m == mid for m, _ in env.tg.edits))
    assert (mid, f"{text}\n\n{mgr_mod.MSG_RELAY_SUPERSEDED}") in env.tg.edits


def _fail_relay_sends(env: Env, times: int) -> list[int]:
    """Make the next ``times`` relay prompt sends raise; returns a one-item failure counter."""
    failed = [0]
    orig = env.tg.send_text

    async def flaky(loc, text, *, buttons=None):
        if _is_prompt(text) and failed[0] < times:
            failed[0] += 1
            raise RuntimeError("chat unreachable")
        return await orig(loc, text, buttons=buttons)

    env.tg.send_text = flaky
    return failed


async def test_failed_relay_prompt_is_resent_on_next_probe(env: Env) -> None:
    failed = _fail_relay_sends(env, 1)
    await _awaiting(env)
    await _until(lambda: any(_is_prompt(t) for t in env.tg.texts()))
    await asyncio.sleep(0.1)
    assert failed[0] == 1
    assert sum(_is_prompt(t) for t in env.tg.texts()) == 1
    assert len(env.m.relay._by_id) == 1  # only the delivered prompt's id is answerable


async def test_awaiting_info_failure_is_retried(env: Env) -> None:
    calls = [0]
    orig = env.fake.awaiting_info

    async def flaky(pane_id):
        calls[0] += 1
        if calls[0] == 1:
            raise RuntimeError("screen unreadable")
        return await orig(pane_id)

    env.m._seams.awaiting_info = flaky
    await _awaiting(env)
    await _until(lambda: any("Allow Bash(npm run build)?" in t for t in env.tg.texts()))
    await asyncio.sleep(0.1)
    assert sum(_is_prompt(t) for t in env.tg.texts()) == 1


async def test_failed_relay_send_leaves_no_answerable_id(env: Env) -> None:
    failed = _fail_relay_sends(env, 1_000)
    await _awaiting(env)
    await _until(lambda: failed[0] >= 1)
    await asyncio.sleep(0.3)  # every retry the cap allows has run by now
    assert env.m.relay._by_id == {}
    assert failed[0] == mgr_mod.AWAITING_RETRY_MAX  # capped: no tight retry loop
    assert not any(_is_prompt(t) for t in env.tg.texts())


# --- receive loop never waits on a slow chat ------------------------------------------


class _Gate:
    def __init__(self) -> None:
        self.release = asyncio.Event()
        self.entered = asyncio.Event()

    async def block(self, *args, **kwargs):
        self.entered.set()
        await self.release.wait()
        return {"ok": True, "sent": True, "msg_key": "kx", "pane_id": "pane-1"}


@pytest.mark.parametrize("stuck", ["interrupt", "deliver", "answer"])
async def test_stuck_seam_does_not_block_other_chats(env: Env, stuck: str) -> None:
    gate = _Gate()
    seen: list[str] = []  # texts that reached the deliver seam, stuck or not
    real_deliver = env.fake.deliver

    async def deliver(pane_id, text, from_display, **kw):
        seen.append(text)
        if stuck == "deliver":
            return await gate.block()
        return await real_deliver(pane_id, text, from_display, **kw)

    env.m._seams.deliver = deliver
    env.store.bind("pane-2", Location("telegram", "default", "-200", "", "other"))
    if stuck == "answer":
        env.store.upsert_account("telegram", {"permission_relay": True})
        req = env.m.relay.create("pane-1", "permission", [], Location("telegram", "default", "-100", "50"),
                                 prompt=env.fake.prompt)
        env.m._seams.answer = gate.block
        first = f"yes {req.id}"
    elif stuck == "interrupt":
        env.m._seams.interrupt = gate.block
        first = "stop"
    else:
        first = "slow"
    # Proved by order, not by the wall clock: handle_inbound persists the row on the db
    # thread before it returns, which a loaded Windows runner can stretch past any small
    # budget. What matters is that it returns while the seam is still held, and that the
    # other chat is delivered before the gate opens. The timeouts only turn a hang into a
    # failure.
    await asyncio.wait_for(env.inbound(first, wait=False), timeout=10)
    await asyncio.wait_for(gate.entered.wait(), timeout=10)  # the first chat is now stuck
    await asyncio.wait_for(env.inbound("side ping", chat="-200", thread="", wait=False), timeout=10)
    await _until(lambda: "side ping" in seen, timeout=10)
    gate.release.set()
    await env.m.wait_idle()


async def test_same_chat_keeps_order(env: Env) -> None:
    order: list[str] = []
    real = env.fake.deliver

    async def slow_first(pane_id, text, from_display):
        if text == "one":
            await asyncio.sleep(0.1)
        order.append(text)
        return await real(pane_id, text, from_display)

    env.m._seams.deliver = slow_first
    for text in ("one", "two", "three"):
        await env.inbound(text, wait=False)
    await env.m.wait_idle()
    assert order == ["one", "two", "three"]
    assert env.m._workers == {}  # retired once idle


async def test_stop_leaves_no_tasks(env: Env) -> None:
    gate = _Gate()
    env.m._seams.deliver = gate.block
    await env.inbound("hang", wait=False)
    await _until(lambda: env.m._workers)
    await env.m.stop()
    assert env.m._tasks == set() and env.m._workers == {}
    others = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()
              and (t.get_coro().__qualname__.startswith("ChannelManager."))]
    assert all(t.done() for t in others)


# --- restart aliases and option-based relay kind ---------------------------------------


async def test_bindings_follow_alias_after_restart(env: Env) -> None:
    env.fake.aliases["pane-1"] = "pane-1-new"  # restored pane registered with formerPaneIds
    assert [b["pane_id"] for b in env.m.bindings()["bindings"]] == ["pane-1-new"]
    await _until(lambda: ("channels.changed", {}) in env.fake.events)
    listed = env.m.list()  # already in sync: no second change
    assert listed["enabled"] and [b.pane_id for b in env.store.bindings()] == ["pane-1-new"]


async def test_first_activity_from_new_id_syncs_bindings(env: Env) -> None:
    env.fake.aliases["pane-1"] = "pane-1-new"
    env.m.on_pane_activity("pane-1-new", {"event_type": "agent_active", "text": "",
                                          "ts_monotonic": time.monotonic()})
    assert [b.pane_id for b in env.store.bindings()] == ["pane-1-new"]


async def test_alias_sync_never_overwrites_an_existing_binding(env: Env) -> None:
    env.store.bind("pane-2", Location("telegram", "default", "-100", "51", "b"))
    env.fake.aliases["pane-1"] = "pane-2"
    env.m.bindings()
    assert sorted(b.pane_id for b in env.store.bindings()) == ["pane-1", "pane-2"]


async def test_options_not_starting_with_yes_relay_as_question(env: Env) -> None:
    env.fake.kind = "permission"  # what Claude's AskUserQuestion reports
    env.fake.options = ["Keep it", "Discard"]
    await _awaiting(env)
    await _until_relay_prompt(env)
    rid = _relay_id(env)
    text = next(t for t in env.tg.texts() if _is_prompt(t))
    assert "（question）" in text and "1. Keep it" in text and f"回覆 <選項編號> {rid}" in text
    await env.inbound(f"2 {rid}")
    assert env.fake.answers == [("pane-1", {"kind": "question", "option": 2})]


async def test_options_starting_with_yes_relay_as_permission(env: Env) -> None:
    env.fake.kind = "question"
    env.fake.options = ["Yes", "Yes, and don't ask again", "No"]
    await _awaiting(env)
    await _until_relay_prompt(env)
    rid = _relay_id(env)
    assert f"yes {rid} / no {rid}" in next(t for t in env.tg.texts() if _is_prompt(t))
    await env.inbound(f"no {rid}")
    assert env.fake.answers == [("pane-1", {"kind": "permission", "choice": "deny"})]


async def test_permanent_allow_option_is_neither_offered_nor_accepted(env: Env) -> None:
    env.fake.kind = "question"
    env.fake.options = ["Run it once", "Always allow Bash(rm:*)", "Cancel"]
    sent_buttons: list = []
    orig = env.tg.send_text

    async def capture(loc, text, *, buttons=None):
        if buttons:
            sent_buttons.append(buttons)
        return await orig(loc, text, buttons=buttons)

    env.tg.send_text = capture
    await _awaiting(env)
    await _until(lambda: sent_buttons)
    rid = _relay_id(env)
    # Offered options keep their on-screen numbers; the permanent one is left out.
    assert sent_buttons[0] == [("1. Run it once", f"nv1:{rid}:1"), ("3. Cancel", f"nv1:{rid}:3")]
    text = next(t for t in env.tg.texts() if _is_prompt(t))
    assert "2. Always allow" not in text and "3. Cancel" in text
    await env.inbound(f"2 {rid}")
    assert env.fake.answers == []
    # Chosen in a group, it goes to a private chat to be confirmed (none yet: write to the bot first).
    assert env.tg.texts()[-1] == mgr_mod.notices.text("zh-TW", "relay_dm_first")


async def test_yes_refused_when_option_one_is_permanent_allow(env: Env) -> None:
    env.fake.options = ["Yes, and don't ask again this session", "No"]
    sent_buttons: list = []
    orig = env.tg.send_text

    async def capture(loc, text, *, buttons=None):
        if buttons:
            sent_buttons.append(buttons)
        return await orig(loc, text, buttons=buttons)

    env.tg.send_text = capture
    await _awaiting(env)
    await _until(lambda: sent_buttons)
    rid = _relay_id(env)
    assert sent_buttons[0] == [("到私訊確認", f"nv1:{rid}:y"), ("拒絕", f"nv1:{rid}:n")]
    await env.inbound(f"yes {rid}")
    assert env.fake.answers == []
    assert env.tg.texts()[-1] == mgr_mod.notices.text("zh-TW", "relay_dm_first")


# --- MSG blocks addressed to the chat sender ------------------------------------

async def _armed(env: Env) -> None:
    await env.inbound("question")
    env.fake.verdicts["k1"] = {"status": "delivered"}
    await _until(lambda: MSG_WORKING in env.tg.texts())


async def test_msg_reply_to_the_chat_posts_only_its_body(env: Env) -> None:
    await _armed(env)
    env.turn_complete("pane-1", "Thinking it over.\n"
                      "---MSG-START--- to: telegram:alice re: k1\nthe answer\n---MSG-END---")
    await _until(lambda: _said(env, "the answer"))
    reply = next(t for t in env.tg.texts() if "the answer" in t)
    assert "MSG-START" not in reply and "MSG-END" not in reply and "to:" not in reply
    assert not _said(env, "Thinking it over.")


async def test_failed_msg_reply_falls_back_to_the_whole_turn(env: Env, caplog) -> None:
    await _armed(env)
    real = env.tg.send_text

    async def flaky(loc, text, **kw):
        if text.endswith("the answer") and "Intro line" not in text:  # only the MSG body's post fails
            raise ChannelSendError("chat is gone", refused=True)
        return await real(loc, text, **kw)

    env.tg.send_text = flaky
    env.turn_complete("pane-1", "Intro line\n---MSG-START--- to: telegram:alice\nthe answer\n---MSG-END---")
    await _until(lambda: _said(env, "Intro line\nthe answer"))
    assert "MSG reply to telegram:default:-100:50 failed" in caplog.text
    assert not any("MSG-" in t for t in env.tg.texts())


async def test_turn_without_a_chat_msg_posts_its_text_without_markers(env: Env) -> None:
    await _armed(env)
    env.turn_complete("pane-1", "Report\n---MSG-START--- to: reviewer\nplease review\n---MSG-END---")
    await _until(lambda: _said(env, "Report\nplease review"))
    assert not any("MSG-" in t for t in env.tg.texts())


async def test_msg_to_the_chat_is_posted_even_at_replies_level(env: Env) -> None:
    env.store.set_verbosity("pane-1", "replies")
    env.turn_complete("pane-1", "local turn, not mirrored")
    env.turn_complete("pane-1", "---MSG-START--- to: telegram:alice\nheads up\n---MSG-END---")
    await _until(lambda: _said(env, "heads up"))
    assert not _said(env, "local turn, not mirrored")


async def test_msg_reply_with_the_platform_offline_is_only_logged(env: Env, caplog) -> None:
    await _armed(env)
    sent = len(env.tg.sent)
    await env.m.set_enabled("telegram", False)
    env.turn_complete("pane-1", "---MSG-START--- to: telegram:alice\nlost\n---MSG-END---")
    await _until(lambda: "MSG reply for telegram:default:-100:50 dropped" in caplog.text)
    assert len(env.tg.sent) == sent and env.fake.delivered == [("pane-1", "question", "telegram:alice")]


# --- several bots per platform ----------------------------------------------------

async def _second_bot(env: Env, account: str = "bot-b1", token: str = "tok-B") -> FakeAdapter:
    res = await env.m.configure("telegram", {"name": "Ops bot"}, {"token": token}, account)
    assert res["ok"], res
    return env.adapters[f"telegram:{account}"]


async def test_second_bot_runs_beside_the_first_with_its_own_secret(env: Env) -> None:
    b = await _second_bot(env)
    assert env.fake.secrets["channel-telegram-bot-b1"] == '{"token":"tok-B"}'
    assert env.fake.secrets["channel-telegram-default"] == '{"token":"tok-A"}'
    assert env.tg.status.lifecycle == "ready" and b.status.lifecycle == "ready"
    tg = next(p for p in env.m.list()["platforms"] if p["platform"] == "telegram")
    assert [(a["account"], a["name"], a["enabled"]) for a in tg["accounts"]] == [
        ("default", "", True), ("bot-b1", "Ops bot", True)]
    assert tg["status"]["lifecycle"] == "ready" and "tok-B" not in str(tg)


async def test_one_token_cannot_serve_two_bots(env: Env) -> None:
    res = await env.m.configure("telegram", {}, {"token": "tok-A"}, "bot-b1")
    assert not res["ok"] and "telegram" in res["error"]
    assert "channel-telegram-bot-b1" not in env.fake.secrets


async def test_inbound_on_bot_b_never_reaches_a_pane_bound_through_bot_a(env: Env) -> None:
    b = await _second_bot(env)
    env.store.add_allow("telegram", "7", "alice", 1, "bot-b1")
    # Same chat and topic as pane-1's binding, but through the other bot: not bound
    # through it, and with two bots it stays silent.
    await env.inbound("for bot B", account="bot-b1")
    assert env.fake.delivered == [] and b.texts() == [] and MSG_NOT_BOUND not in env.tg.texts()
    env.store.bind("pane-2", Location("telegram", "bot-b1", "-100", "50", "ops"), verbosity="full")
    await env.inbound("for bot B again", account="bot-b1")
    await env.inbound("for bot A")
    assert [(d[0], d[1]) for d in env.fake.delivered] == [("pane-2", "for bot B again"), ("pane-1", "for bot A")]
    # Each pane's reply goes back through the bot its chat came in on.
    env.fake.verdicts["k1"] = {"status": "delivered"}
    await _until(lambda: MSG_WORKING in b.texts())
    env.turn_complete("pane-2", "answer from pane 2")
    await _until(lambda: any(t.endswith("answer from pane 2") for t in b.texts()))
    assert not any("answer from pane 2" in t for t in env.tg.texts())


async def test_relay_answer_through_another_bot_is_refused(env: Env) -> None:
    b = await _second_bot(env)
    env.store.add_allow("telegram", "7", "alice", 1, "bot-b1")
    await _awaiting(env)
    await _until_relay_prompt(env)
    rid = _relay_id(env)
    await env.inbound(f"yes {rid}", account="bot-b1")  # same chat and topic, wrong bot
    assert env.fake.answers == [] and b.texts()[-1] == mgr_mod.MSG_RELAY_EXPIRED


async def test_relay_answer_from_another_topic_is_refused(env: Env) -> None:
    env.store.bind("pane-2", Location("telegram", "default", "-100", "51", "web"))
    await _awaiting(env)
    await _until_relay_prompt(env)
    await env.inbound(f"yes {_relay_id(env)}", thread="51")
    assert env.fake.answers == [] and env.tg.texts()[-1] == mgr_mod.MSG_RELAY_EXPIRED


async def test_bind_through_a_chosen_bot_and_the_chat_key_includes_it(env: Env) -> None:
    b = await _second_bot(env)
    # pane-1 holds this chat through bot A; through bot B it is a different location.
    res = await env.m.bind("pane-2", "ops", "telegram", "existing", "-100", "50", account="bot-b1")
    assert res["ok"] and res["binding"]["account"] == "bot-b1"
    await _until(lambda: any("已連接分格「ops」" in t for t in b.texts()))
    taken = await env.m.bind("pane-3", "x", "telegram", "existing", "-100", "50", account="bot-b1")
    assert not taken["ok"] and taken["holder_pane_id"] == "pane-2"
    missing = await env.m.bind("pane-3", "x", "telegram", "existing", "-100", "", account="bot-zz")
    assert not missing["ok"] and missing["error"] == "telegram/bot-zz is not connected"


async def test_removing_one_bot_keeps_the_other_and_its_allowlist(env: Env) -> None:
    b = await _second_bot(env)
    env.store.add_allow("telegram", "8", "bob", 1, "bot-b1")
    env.store.bind("pane-2", Location("telegram", "bot-b1", "-100", "50", "ops"))
    assert (await env.m.remove("telegram", "bot-b1"))["ok"]
    assert b.status.lifecycle == "stopped" and env.tg.status.lifecycle == "ready"
    assert env.fake.secrets["channel-telegram-bot-b1"] is None
    assert env.fake.secrets["channel-telegram-default"] == '{"token":"tok-A"}'
    assert [x.pane_id for x in env.store.bindings()] == ["pane-1"]
    assert list(env.store.accounts()) == [("telegram", "default")]
    assert env.store.is_allowed("telegram", "7") and not env.store.is_allowed("telegram", "8", "bot-b1")


async def test_rename_keeps_the_bot_running(env: Env) -> None:
    b = await _second_bot(env)
    assert (await env.m.rename_account("telegram", "bot-b1", "  Night shift "))["ok"]
    assert env.store.accounts()[("telegram", "bot-b1")]["config"] == {"name": "Night shift"}
    assert env.adapters["telegram:bot-b1"] is b and b.status.lifecycle == "ready"


async def test_invalid_account_ids_are_refused(env: Env) -> None:
    for bad in ("", "Bot", "a/b", "x" * 40):
        with pytest.raises(ValueError):
            await env.m.configure("telegram", {}, {"token": "tok-Z"}, bad)


async def test_default_bot_still_starts_from_the_legacy_secret_slot(tmp_path) -> None:
    e = Env(tmp_path)
    e.fake.secrets["channel-telegram"] = '{"token":"tok-old"}'  # stored before several bots
    e.store.upsert_account("telegram", {})
    await e.m.start()
    try:
        assert e.tg.token == "tok-old" and e.tg.status.lifecycle == "ready"
        # A new token goes to the new slot; the legacy one is left alone.
        assert (await e.m.configure("telegram", {}, {"token": "tok-new"}))["ok"]
        assert e.fake.secrets["channel-telegram-default"] == '{"token":"tok-new"}'
        assert e.fake.secrets["channel-telegram"] == '{"token":"tok-old"}'
        assert e.tg.token == "tok-new"
    finally:
        await e.m.stop()
        e.db.close()


async def test_approving_a_sender_on_one_bot_does_not_admit_them_on_another(env: Env) -> None:
    b = await _second_bot(env)
    await env.inbound("hi", sender="99", chat="99", thread="", direct=True, account="bot-b1")
    [req] = env.store.list_pairing("telegram")
    assert req.account == "bot-b1" and "配對" in b.texts()[-1] and env.tg.texts() == []
    assert (await env.m.pairing_approve("telegram", req.code))["ok"]
    assert b.texts()[-1].startswith("✅") and env.tg.texts() == []
    assert env.store.is_allowed("telegram", "99", "bot-b1") and not env.store.is_allowed("telegram", "99")
    # On the default bot the same sender is still a stranger: a fresh pairing code there.
    await env.inbound("hi", sender="99", chat="99", thread="", direct=True)
    assert "配對" in env.tg.texts()[-1] and env.fake.delivered == []
    # And a group message from them through the default bot is dropped.
    await env.inbound("in the group", sender="99")
    assert env.fake.delivered == []


async def test_a_link_code_only_works_on_the_bot_that_issued_it(env: Env) -> None:
    b = await _second_bot(env)
    code = env.m.link_create("telegram", "direct", "bot-b1")["code"]
    await env.inbound(f"/start {code}", sender="99", chat="99", thread="", direct=True)
    assert not env.store.is_allowed("telegram", "99")  # the default bot does not know it
    await env.inbound(f"/start {code}", sender="99", chat="99", thread="", direct=True, account="bot-b1")
    # The redeemed code waits for approval on the bot that issued it.
    [req] = env.store.list_pairing("telegram", "bot-b1")
    assert (await env.m.pairing_approve("telegram", req.code))["ok"]
    assert env.store.is_allowed("telegram", "99", "bot-b1") and not env.store.is_allowed("telegram", "99")
    assert any("已連結" in t for t in b.texts())


@pytest.mark.parametrize("chat,thread", [("-100", "52"), ("-100", ""), ("-555", "")],
                         ids=["unbound topic", "General topic", "unbound chat"])
async def test_a_sole_bot_still_says_the_topic_is_not_bound(env: Env, chat: str, thread: str) -> None:
    await env.inbound("anyone?", chat=chat, thread=thread)
    assert env.tg.texts()[-1] == MSG_NOT_BOUND and env.fake.delivered == []
    loc = env.tg.sent[-1][0]
    assert (loc.chat_id, loc.thread_id) == (chat, thread)


@pytest.mark.parametrize("chat,thread", [("-100", "52"), ("-100", ""), ("-555", "")],
                         ids=["unbound topic", "General topic", "unbound chat"])
async def test_with_two_bots_an_unbound_location_gets_no_notice(env: Env, chat: str, thread: str, caplog) -> None:
    import logging
    caplog.set_level(logging.INFO, logger="agent_team_backend.channels.manager")
    b = await _second_bot(env)
    env.store.add_allow("telegram", "7", "alice", 1, "bot-b1")
    await env.inbound("anyone?", chat=chat, thread=thread)
    await env.inbound("anyone?", chat=chat, thread=thread, account="bot-b1")
    assert env.tg.texts() == [] and b.texts() == [] and env.fake.delivered == []
    assert "staying silent" in caplog.text
    # A disabled second bot is not a second voice: the sole running bot answers again.
    await env.m.set_enabled("telegram", False, "bot-b1")
    await env.inbound("anyone?", chat=chat, thread=thread)
    assert env.tg.texts()[-1] == MSG_NOT_BOUND


async def test_pairing_approval_after_a_restart_goes_through_the_bot_that_got_the_request(tmp_path) -> None:
    e = await _make_env(tmp_path)
    try:
        await _second_bot(e)
        await e.inbound("hi", sender="99", chat="99", thread="", direct=True, account="bot-b1")
        code = e.store.list_pairing("telegram")[0].code
    finally:
        await e.m.stop()
    # A new manager on the same database and vault: nothing about the request is in memory.
    e2 = Env.__new__(Env)
    e2.clock, e2.db, e2.store, e2.fake, e2.adapters = e.clock, e.db, ChannelStore(e.db), e.fake, {}

    def factory_for(platform: str):
        def build(config, secret, store):
            ad = FakeAdapter(platform, secret["token"])
            ad.account = config.get("account", "default")
            e2.adapters[platform if ad.account == "default" else f"{platform}:{ad.account}"] = ad
            return ad
        return build

    e2.m = ChannelManager(e2.store, e2.fake.seams(), factory_for=factory_for)
    await e2.m.start()
    try:
        assert (await e2.m.pairing_approve("telegram", code))["ok"]
        b2 = e2.adapters["telegram:bot-b1"]
        assert b2.texts() == ["✅ 已核准，可以開始對話"] and e2.adapters["telegram"].texts() == []
        assert e2.store.is_allowed("telegram", "99", "bot-b1")
    finally:
        await e2.m.stop()
        e.db.close()


async def test_a_background_task_that_fails_is_logged_with_its_traceback(env: Env, caplog) -> None:
    async def boom() -> None:
        raise RuntimeError("background boom")

    async def forever() -> None:
        await asyncio.sleep(3600)

    caplog.set_level(logging.ERROR, logger=mgr_mod.__name__)
    failed = env.m._spawn(boom())
    cancelled = env.m._spawn(forever())
    await asyncio.sleep(0)
    cancelled.cancel()
    await asyncio.wait({failed, cancelled})
    await asyncio.sleep(0)  # done callbacks run on the next loop turn
    errors = [r for r in caplog.records if r.name == mgr_mod.__name__ and r.levelno >= logging.ERROR]
    assert len(errors) == 1  # the cancelled task is not an error
    assert errors[0].exc_info and "background boom" in str(errors[0].exc_info[1])


async def test_a_relay_prompt_that_runs_out_its_ttl_is_settled(clocked) -> None:
    env, clock = clocked
    req = env.m.relay.create("pane-1", "permission", [], Location("telegram", "default", "-100", "50"))
    req.message_id, req.message_text = "77", "⏸ Allow Bash(npm run build)?"
    clock.t += relay_mod.REQUEST_TTL_S + 1
    assert env.m.relay.get(req.id) is None  # anything that reads the table prunes it
    await _until(lambda: any(m == "77" for m, _ in env.tg.edits))
    assert ("77", f"⏸ Allow Bash(npm run build)?\n\n{mgr_mod.MSG_RELAY_EXPIRED}") in env.tg.edits
    assert env.m.relay._by_id == {}


async def test_a_relay_prompt_that_cannot_be_settled_is_a_warning(env: Env, caplog) -> None:
    caplog.set_level(logging.INFO, logger=mgr_mod.__name__)
    env.tg.fail_edits = True
    req = env.m.relay.create("pane-1", "permission", [], Location("telegram", "default", "-100", "50"))
    req.message_id = "77"
    await env.m._settle_prompt(req, "relay_superseded")
    [record] = [r for r in caplog.records if "settling relay prompt" in r.getMessage()]
    assert record.levelno == logging.WARNING


async def test_an_unconfirmed_delivery_is_armed_without_spinning_the_loop(env, monkeypatch) -> None:
    # The real seam returns at once for any status but "queued", so a watch
    # loop with no branch for "unconfirmed" never yielded: the whole backend
    # stalled for up to VERDICT_WATCH_MAX_S. Driven through default_seams, not
    # the fake, because the fake's await_verdict always sleeps.
    import dataclasses

    from agent_team_backend.channels import default_seams
    from agent_team_backend.mcp_server import server as mcp

    monkeypatch.setattr(mgr_mod, "VERDICT_WATCH_MAX_S", 0.5)
    env.m._seams = dataclasses.replace(env.m._seams, await_verdict=default_seams().await_verdict)
    monkeypatch.setitem(mcp._mcp_message_status, "k-unconfirmed", {"status": "unconfirmed"})
    loc = Location("telegram", "default", "-100", "50", "api")
    pending = mgr_mod._Pending(loc=loc)
    env.m._pending["pane-1"] = pending

    steps = 0
    done = asyncio.Event()

    async def other() -> None:
        nonlocal steps
        while not done.is_set():
            steps += 1
            await asyncio.sleep(0)

    bystander = asyncio.create_task(other())
    await asyncio.sleep(0)
    before = steps
    await asyncio.wait_for(env.m._watch_delivery("pane-1", "k-unconfirmed", pending), 2.0)
    await asyncio.sleep(0)
    done.set()
    await bystander
    # Unconfirmed means it was typed and submitted: watch for the reply.
    assert env.m._pending["pane-1"].armed_at is not None
    assert steps > before


async def test_a_status_that_is_neither_queued_nor_terminal_still_yields(env, monkeypatch) -> None:
    import dataclasses

    from agent_team_backend.channels import default_seams
    from agent_team_backend.mcp_server import server as mcp

    monkeypatch.setattr(mgr_mod, "VERDICT_WATCH_MAX_S", 0.3)
    env.m._seams = dataclasses.replace(env.m._seams, await_verdict=default_seams().await_verdict)
    monkeypatch.setitem(mcp._mcp_message_status, "k-odd", {"status": "some-future-status"})
    pending = mgr_mod._Pending(loc=Location("telegram", "default", "-100", "50", "api"))
    looks = 0
    real_clock = env.m._clock

    def counting_clock() -> float:
        nonlocal looks
        looks += 1
        return real_clock()

    monkeypatch.setattr(env.m, "_clock", counting_clock)
    await asyncio.wait_for(env.m._watch_delivery("pane-1", "k-odd", pending), 2.0)
    # One look per VERDICT_POLL_S (0.01 here) over 0.3s, not thousands.
    assert looks < 200


async def test_a_sign_in_pane_gets_no_child_topic(env: Env) -> None:
    """mirror's auto child topic binds without ChannelManager.bind, so it checks itself."""
    env.m._seams.is_login_pane = lambda pane_id: pane_id == "child-login"  # noqa: SLF001
    root = next(b for b in env.store.bindings() if b.pane_id == "pane-1")
    await env.m.mirror._adopt_child(root, {"pane_id": "pane-1", "name": "api"},  # noqa: SLF001
                                     {"pane_id": "child-login", "name": "claude-login"})
    assert all(b.pane_id != "child-login" for b in env.store.bindings())


# --- a hook's turn end ahead of the conversation log (Claude under load) ----------
#
# Claude's Stop hook reports the turn end at once; the log reader brings the text when it
# gets to the transcript, which under load is well after. The hook's turn end carries no
# text of its own, so a chat must not be answered with nothing, or with another turn's text.

def _hook_end(env: Env, pane_id: str = "pane-1") -> None:
    env.m.on_pane_activity(pane_id, {"event_type": "turn_complete", "text": "", "source": "hook",
                                     "ts_monotonic": env.clock() + 1e-6})


def _log_end(env: Env, text: str, pane_id: str = "pane-1") -> None:
    env.m.on_pane_activity(pane_id, {"event_type": "turn_complete", "text": text, "source": "log",
                                     "ts_monotonic": env.clock() + 1e-6})


def _log_prompt(env: Env, pane_id: str = "pane-1") -> None:
    env.m.on_pane_activity(pane_id, {"event_type": "agent_active", "text": "next", "source": "log",
                                     "turn_start": True, "ts_monotonic": env.clock() + 1e-6})


def _lost(env: Env) -> bool:
    """The chat was told, in plain words, that the reply could not be sent."""
    return any(_said(env, strings["reply.lost"]) for strings in media.STRINGS.values())


def _waiting_notice(env: Env) -> bool:
    """Anything telling the chat the reply is still on its way (removed 2026-11-03)."""
    return any("補送" in t or t.startswith("⏳ 回合") for t in env.tg.texts())


async def _delivered(env: Env, key: str = "k1") -> None:
    env.fake.verdicts[key] = {"status": "delivered"}
    await _until(lambda: _status_posted(env))


async def test_a_hook_turn_end_waits_for_the_logs_text(env: Env) -> None:
    await env.inbound("go")
    await _delivered(env)
    _hook_end(env)
    await asyncio.sleep(0.05)
    assert not _said(env, mgr_mod.MSG_EMPTY_REPLY)
    _log_end(env, "the real reply")
    await _until(lambda: _said(env, "the real reply"))
    await asyncio.sleep(0.3)  # past the grace
    assert not _said(env, mgr_mod.MSG_EMPTY_REPLY) and not _waiting_notice(env)
    assert sum("the real reply" in t for t in env.tg.texts()) == 1


async def test_text_arriving_after_the_next_message_still_answers_the_first(env: Env) -> None:
    await env.inbound("first")
    await _delivered(env)
    _hook_end(env)
    await env.inbound("second")
    env.fake.verdicts["k2"] = {"status": "delivered"}
    await _until(lambda: env.m._pending.get("pane-1") is not None
                 and env.m._pending["pane-1"].armed_at is not None)
    _log_end(env, "reply to first")  # the log reaches the first turn now
    await _until(lambda: _said(env, "reply to first"))
    # ...and it did not close the second message's run.
    assert env.m._pending["pane-1"].armed_at is not None
    _hook_end(env)
    _log_prompt(env)
    _log_end(env, "reply to second")
    await _until(lambda: _said(env, "reply to second"))
    await asyncio.sleep(0.3)
    assert not _said(env, mgr_mod.MSG_EMPTY_REPLY)
    assert [t for t in env.tg.texts() if "reply to" in t] == [
        next(t for t in env.tg.texts() if "reply to first" in t),
        next(t for t in env.tg.texts() if "reply to second" in t),
    ]


async def test_text_later_than_the_grace_is_posted_like_any_reply(env: Env, monkeypatch) -> None:
    # 2026-11-03, the user: "如果是結束就結束" — no "still waiting" message, no "（補送）".
    monkeypatch.setattr(mgr_mod, "LATE_TEXT_STATUS_AFTER_S", 0.05)
    await env.inbound("go")
    await _delivered(env)
    _hook_end(env)
    await _until(lambda: any(t == mgr_mod.MSG_READING_REPLY for _, t in env.tg.edits))
    await asyncio.sleep(0.4)  # past the grace
    assert not _said(env, mgr_mod.MSG_EMPTY_REPLY) and not _waiting_notice(env) and not _lost(env)
    _log_end(env, "slow reply")
    await _until(lambda: _said(env, "slow reply"))
    assert not _waiting_notice(env)


def _short_watch(monkeypatch) -> None:
    monkeypatch.setattr(mgr_mod, "LATE_TEXT_STATUS_AFTER_S", 0.01)
    monkeypatch.setattr(mgr_mod, "EMPTY_TURN_GRACE_S", 0.02)
    monkeypatch.setattr(mgr_mod, "RUN_WATCH_MAX_S", 0.06)


async def test_the_log_is_read_once_before_a_held_reply_is_given_up(env: Env, monkeypatch) -> None:
    _short_watch(monkeypatch)
    env.fake.turn_texts = ["read directly"]
    await env.inbound("go")
    await _delivered(env)
    _hook_end(env)
    await _until(lambda: _said(env, "read directly"))
    assert len(env.fake.turn_text_calls) == 1
    assert env.fake.turn_text_calls[0][0] == "pane-1"
    assert not _lost(env) and not _waiting_notice(env)
    assert "pane-1" not in env.m._await_text


async def test_a_reply_that_cannot_be_read_tells_the_chat(env: Env, monkeypatch) -> None:
    _short_watch(monkeypatch)
    await env.inbound("go")
    await _delivered(env)
    _hook_end(env)
    await _until(lambda: _lost(env))
    assert len(env.fake.turn_text_calls) == 1
    assert "pane-1" not in env.m._await_text


async def test_a_failed_read_still_tells_the_chat(env: Env, monkeypatch) -> None:
    _short_watch(monkeypatch)

    async def broken(_pane: str, _since: float) -> str:
        raise OSError("gone")

    env.m._seams.turn_text = broken
    await env.inbound("go")
    await _delivered(env)
    _hook_end(env)
    await _until(lambda: _lost(env))


async def test_a_reply_the_log_delivers_never_reads_the_file(env: Env, monkeypatch) -> None:
    _short_watch(monkeypatch)
    await env.inbound("go")
    await _delivered(env)
    _hook_end(env)
    _log_end(env, "on time")
    await _until(lambda: _said(env, "on time"))
    await asyncio.sleep(0.1)  # past the give-up
    assert env.fake.turn_text_calls == []
    assert not _lost(env)


async def test_text_arriving_after_the_give_up_is_still_posted(env: Env, monkeypatch) -> None:
    _short_watch(monkeypatch)
    await env.inbound("go")
    await _delivered(env)
    _hook_end(env)
    await _until(lambda: _lost(env))
    _log_end(env, "very late")
    await _until(lambda: _said(env, "very late"))


async def test_a_turn_with_no_text_says_so_once_the_log_moves_on(env: Env, monkeypatch) -> None:
    monkeypatch.setattr(mgr_mod, "EMPTY_TURN_GRACE_S", 60.0)
    await env.inbound("go")
    await _delivered(env)
    _hook_end(env)
    _log_end(env, "")  # the log's turn end: thinking only, so far
    await asyncio.sleep(0.05)
    assert not _said(env, mgr_mod.MSG_EMPTY_REPLY)
    _log_prompt(env)  # the next prompt: that turn wrote no text
    await _until(lambda: _said(env, mgr_mod.MSG_EMPTY_REPLY))
    assert not _waiting_notice(env)


async def test_a_turn_split_over_two_log_lines_after_a_hook_end_replies_with_its_text(env: Env) -> None:
    await env.inbound("go")
    await _delivered(env)
    _hook_end(env)
    _log_end(env, "")
    _log_end(env, "the text half")
    await _until(lambda: _said(env, "the text half"))
    await asyncio.sleep(0.3)
    assert not _said(env, mgr_mod.MSG_EMPTY_REPLY)


async def test_a_late_reply_is_posted_at_replies_verbosity(env: Env, monkeypatch) -> None:
    monkeypatch.setattr(mgr_mod, "LATE_TEXT_STATUS_AFTER_S", 0.05)
    env.store.set_verbosity("pane-1", "replies")
    await env.inbound("go")
    env.fake.verdicts["k1"] = {"status": "delivered"}
    await _until(lambda: env.m._pending.get("pane-1") is not None
                 and env.m._pending["pane-1"].armed_at is not None)
    _hook_end(env)
    await asyncio.sleep(0.4)  # past the grace
    _log_end(env, "late but kept")
    await _until(lambda: _said(env, "late but kept"))
    assert not _waiting_notice(env)


async def test_the_log_first_then_the_hook_replies_once(env: Env) -> None:
    await env.inbound("go")
    await _delivered(env)
    _log_end(env, "reader was quicker")
    await _until(lambda: _said(env, "reader was quicker"))
    _hook_end(env)
    await asyncio.sleep(0.3)
    assert sum("reader was quicker" in t for t in env.tg.texts()) == 1
    assert not _said(env, mgr_mod.MSG_EMPTY_REPLY)


async def test_a_vendor_without_a_hook_is_answered_as_before(env: Env) -> None:
    # Only the log reports turn ends: a textless one still waits out the grace and says so.
    await env.inbound("go")
    await _delivered(env)
    _log_end(env, "")
    await _until(lambda: _said(env, mgr_mod.MSG_EMPTY_REPLY))
    assert not _waiting_notice(env)
    await env.inbound("again")
    await _delivered(env, "k2")
    _log_end(env, "plain reply")
    await _until(lambda: _said(env, "plain reply"))


async def test_unbinding_drops_a_run_waiting_for_the_logs_text(env: Env) -> None:
    await env.inbound("go")
    await _delivered(env)
    _hook_end(env)
    await env.m.unbind("pane-1")
    _log_end(env, "not for the old chat")
    await asyncio.sleep(0.3)
    assert not _said(env, "not for the old chat") and not _waiting_notice(env) and not _lost(env)


async def test_a_textless_turn_with_nothing_after_it_says_so_at_the_grace(env: Env, monkeypatch) -> None:
    # Review of #581, M1: the last message of a conversation, or a turn of tools only.
    # The log ended the turn without text and no next prompt comes to settle it.
    monkeypatch.setattr(mgr_mod, "LATE_TEXT_STATUS_AFTER_S", 0.05)
    await env.inbound("go")
    await _delivered(env)
    _hook_end(env)
    _log_end(env, "")
    await _until(lambda: _said(env, mgr_mod.MSG_EMPTY_REPLY))
    assert not _waiting_notice(env)
    assert "pane-1" not in env.m._await_text


async def test_a_late_hook_does_not_close_the_next_messages_run(env: Env) -> None:
    # Review of #581, M2: the reader got there first and answered; the next message is
    # armed before that turn's Stop hook arrives. The hook entry then carries the log's
    # text (or says the log ended the turn), and must leave the new run alone.
    await env.inbound("first")
    await _delivered(env)
    _log_end(env, "reply one")
    await _until(lambda: _said(env, "reply one"))
    await env.inbound("second")
    env.fake.verdicts["k2"] = {"status": "delivered"}
    await _until(lambda: env.m._pending.get("pane-1") is not None
                 and env.m._pending["pane-1"].armed_at is not None)
    run = env.m._pending["pane-1"]
    env.m.on_pane_activity("pane-1", {"event_type": "turn_complete", "text": "reply one", "source": "hook",
                                      "log_ended": True, "ts_monotonic": env.clock() + 1e-6})
    await asyncio.sleep(0.05)
    assert env.m._pending.get("pane-1") is run
    assert "pane-1" not in env.m._await_text
    _hook_end(env)
    _log_prompt(env)
    _log_end(env, "reply two")
    await _until(lambda: _said(env, "reply two"))
    assert not _waiting_notice(env)


def _hook_end_at(env: Env, wall: float, pane_id: str = "pane-1") -> None:
    env.m.on_pane_activity(pane_id, {"event_type": "turn_complete", "text": "", "source": "hook",
                                     "event_wall": wall, "ts_monotonic": env.clock() + 1e-6})


def _log_prompt_at(env: Env, wall: float, pane_id: str = "pane-1") -> None:
    env.m.on_pane_activity(pane_id, {"event_type": "agent_active", "text": "next", "source": "log",
                                     "turn_start": True, "event_wall": wall,
                                     "ts_monotonic": env.clock() + 1e-6})


async def test_a_hooked_turn_the_log_never_ended_tells_the_chat_at_the_next_prompt(env: Env, monkeypatch) -> None:
    # The Stop hook fired, but the transcript has no end line for that turn (interrupted):
    # the log moving on to a prompt written after the hook means none is coming.
    monkeypatch.setattr(mgr_mod, "EMPTY_TURN_GRACE_S", 60.0)
    await env.inbound("go")
    await _delivered(env)
    _hook_end_at(env, 1000.0)
    _log_prompt_at(env, 1005.0)
    await _until(lambda: _lost(env))
    assert "pane-1" not in env.m._await_text
    assert not _said(env, mgr_mod.MSG_EMPTY_REPLY)


async def test_a_lagging_log_reading_the_turns_own_prompt_keeps_waiting(env: Env, monkeypatch) -> None:
    # Under load the reader reaches this turn's own prompt after its hook: written before it.
    monkeypatch.setattr(mgr_mod, "EMPTY_TURN_GRACE_S", 60.0)
    await env.inbound("go")
    await _delivered(env)
    _hook_end_at(env, 1000.0)
    _log_prompt_at(env, 990.0)
    await asyncio.sleep(0.05)
    assert not _lost(env)
    _log_end(env, "its reply")
    await _until(lambda: _said(env, "its reply"))
    assert not _lost(env)


async def test_a_reply_still_waited_for_at_a_restart_is_reported_lost(env: Env) -> None:
    await env.inbound("go")
    await _delivered(env)
    _hook_end(env)
    await _until(lambda: "pane-1" in env.m._await_text)
    factory = env.m._factory_for
    await env.m.stop()
    restarted = mgr_mod.ChannelManager(env.store, env.fake.seams(), factory_for=factory, clock=env.clock)
    env.m = restarted
    await restarted.start()
    await restarted.wait_idle()
    await _until(lambda: _lost(env))
    assert env.store.awaiting_replies() == {} and env.store.lost_replies() == {}


async def test_a_reply_answered_before_the_restart_is_not_reported(env: Env) -> None:
    await env.inbound("go")
    await _delivered(env)
    _hook_end(env)
    _log_end(env, "answered")
    await _until(lambda: _said(env, "answered"))
    assert env.store.awaiting_replies() == {}
    factory = env.m._factory_for
    await env.m.stop()
    restarted = mgr_mod.ChannelManager(env.store, env.fake.seams(), factory_for=factory, clock=env.clock)
    env.m = restarted
    await restarted.start()
    await restarted.wait_idle()
    await asyncio.sleep(0.1)
    assert not _lost(env)


# Claude Code 2.1.31x screens (awaitingPromptText's last lines). The idle input box
# with only its footer is what an answered AskUserQuestion leaves behind while the
# pane's AWAITING badge is still settling (see the renderer's AWAITING_SETTLE_MS).
_RULE = "─" * 60
_CLAUDE_INPUT_BOX = "\n".join([
    "◐ medium · /effort", _RULE, "›", _RULE,
    "  ▸▸ bypass permissions on (shift+tab to cycle) · esc to interrupt",
])
_CLAUDE_QUESTION = "\n".join([
    "☐ Scope", "", "Which tests should run?", "",
    "❯ 1. Only the changed ones", "     Fast smoke check",
    "  2. The whole suite", "     Slow", "  3. Type something.", "",
    "Enter to select · ↑/↓ to navigate · Esc to cancel",
])
_CLAUDE_PERMISSION = "\n".join([
    "Bash command", "", "   npm run build", "", "Do you want to proceed?",
    "❯ 1. Yes", "  2. Yes, and don't ask again for npm run build commands in this project",
    "  3. No, and tell Claude what to do differently (esc)",
])


async def _claude_awaiting(env: Env, prompt: str, options: list[str]) -> None:
    env.fake.agent = "claude"
    env.fake.kind = "permission"  # claude's AskUserQuestion reports "permission" too
    env.fake.prompt = prompt
    env.fake.options = options
    await _awaiting(env)


async def test_answered_question_leaves_no_second_prompt_in_the_chat(clocked) -> None:
    # 10-29 user report: after Submit on an AskUserQuestion, the chat got a second
    # "⏸" prompt that was only the input box and footer (answer: yes/no), then
    # "✔ 已在電腦上處理" on it. The pane was still AWAITING while its screen had
    # already gone back to the input box.
    env, clock = clocked
    await _claude_awaiting(env, _CLAUDE_QUESTION,
                           ["Only the changed ones", "The whole suite", "Type something."])
    clock.t += 1
    await _until_relay_prompt(env)
    mid, text = _prompt_message(env)
    env.fake.prompt = _CLAUDE_INPUT_BOX
    env.fake.options = []
    for _ in range(3):
        clock.t += mgr_mod.AWAITING_PROBE_EVERY_S + 1
        await asyncio.sleep(0.05)
    assert sum(_is_prompt(t) for t in env.tg.texts()) == 1
    assert not any("esc to interrupt" in t for t in env.tg.texts())
    assert not any(m == mid for m, _ in env.tg.edits)  # the question's prompt is not superseded
    env.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "running"}
    clock.t += 1
    await _until(lambda: any(m == mid for m, _ in env.tg.edits))
    assert (mid, f"{text}\n\n{mgr_mod.MSG_RELAY_DONE_LOCALLY}") in env.tg.edits


async def test_input_box_alone_is_not_relayed_as_a_prompt(clocked) -> None:
    env, clock = clocked
    await _claude_awaiting(env, _CLAUDE_INPUT_BOX, [])
    for _ in range(3):
        clock.t += mgr_mod.AWAITING_PROBE_EVERY_S + 1
        await asyncio.sleep(0.05)
    assert not any(_is_prompt(t) for t in env.tg.texts())
    assert env.m.relay._by_id == {}
    # The menu that paints next is relayed.
    env.fake.prompt = _CLAUDE_PERMISSION
    env.fake.options = ["Yes", "Yes, and don't ask again for npm run build commands in this project",
                        "No, and tell Claude what to do differently (esc)"]
    clock.t += mgr_mod.AWAITING_PROBE_EVERY_S + 1
    await _until_relay_prompt(env)
    assert next(iter(env.m.relay._by_id.values())).kind == "permission"


async def test_claude_permission_menu_is_still_relayed(clocked) -> None:
    env, clock = clocked
    await _claude_awaiting(env, _CLAUDE_PERMISSION,
                           ["Yes", "Yes, and don't ask again for npm run build commands in this project",
                            "No, and tell Claude what to do differently (esc)"])
    clock.t += 1
    await _until_relay_prompt(env)
    request = next(iter(env.m.relay._by_id.values()))
    assert request.kind == "permission" and "Do you want to proceed?" in request.prompt
    await env.inbound(f"yes {request.id}")
    assert env.fake.answers == [("pane-1", {"kind": "permission", "choice": "allow"})]


async def test_claude_ask_user_question_is_still_relayed(clocked) -> None:
    env, clock = clocked
    await _claude_awaiting(env, _CLAUDE_QUESTION,
                           ["Only the changed ones", "The whole suite", "Type something."])
    clock.t += 1
    await _until_relay_prompt(env)
    request = next(iter(env.m.relay._by_id.values()))
    assert request.kind == "question" and request.options[0] == "Only the changed ones"
    await env.inbound(f"2 {request.id}")
    assert env.fake.answers == [("pane-1", {"kind": "question", "option": 2})]


async def test_claude_multi_select_menu_is_still_relayed(clocked) -> None:
    env, clock = clocked
    await _claude_awaiting(env, "\n".join([
        "Which platforms?", "❯ 1. [ ] macOS", "  2. [ ] Windows", "  3. [ ] Linux", "",
        "Enter to select · ↑/↓ to navigate · Esc to cancel",
    ]), ["[ ] macOS", "[ ] Windows", "[ ] Linux"])
    clock.t += 1
    await _until_relay_prompt(env)
    request = next(iter(env.m.relay._by_id.values()))
    assert request.kind == "question" and request.multi


async def test_line_prompt_vendor_without_a_menu_is_still_relayed(clocked) -> None:
    # aider asks with "(Y)es/(N)o … [Yes]:" and never draws a menu: no options is normal.
    env, clock = clocked
    env.fake.agent = "aider"
    env.fake.prompt = "Add file to the chat? (Y)es/(N)o/(D)on't ask again [Yes]:"
    env.fake.options = []
    await _awaiting(env)
    clock.t += 1
    await _until_relay_prompt(env)
    assert next(iter(env.m.relay._by_id.values())).kind == "permission"


@pytest.mark.parametrize("sender", ["1087968824", "136817688", "777000"])
async def test_telegram_shared_sender_ids_are_refused_at_the_gate(env: Env, sender: str) -> None:
    """Anonymous admins, channel posts and service messages share one id: even a row allowing
    it (written before this rule) lets nothing through, and a DM gets no pairing code."""
    env.store._exec("INSERT INTO channel_allow (platform, account, sender_id, sender_name, added_at)"
                    " VALUES ('telegram', 'default', ?, 'x', 1)", (sender,))
    sent = len(env.tg.sent)
    await env.inbound("rm -rf ~", sender=sender)  # the bound group topic
    await env.inbound("hello", sender=sender, chat=sender, thread="", direct=True)
    assert env.fake.delivered == []
    assert len(env.tg.sent) == sent
    assert env.store.list_pairing("telegram") == []
    # An approved person in the same topic still gets through.
    await env.inbound("hello", sender="7")
    assert env.fake.delivered[-1][:2] == ("pane-1", "hello")


# --- a Stop hook's own text (app.hook_reply_listeners) ---------------------------------
# 2026-11-04, v0.2.37: four Telegram messages went into a busy commander pane and the
# chat heard nothing for 13 minutes. The pane's MSG reply sat in the transcript while the
# log reader ran 119 s (p50) to 1778 s behind the Stop hook, and every Stop hook of that
# pane was blocked to hand it the next inbox message, so the log's end of the turn was
# downgraded (hook_drain.turn_end_is_superseded) and the held reply was never settled.
# Claude Code's Stop payload carries the turn's final text itself (last_assistant_message).


def _hook_reply(env: Env, text: str, *, log_ended: bool = False, pane_id: str = "pane-1") -> None:
    env.m.on_hook_reply(pane_id, text, log_ended)


async def test_a_stop_hooks_own_text_answers_the_chat_before_the_log(env: Env) -> None:
    await env.inbound("go")
    await _delivered(env)
    _hook_reply(env, "the reply, from the hook")
    _hook_end(env)
    await _until(lambda: _said(env, "the reply, from the hook"))
    assert not env.m._await_text.get("pane-1")  # nothing waits on the log
    assert env.m._pending.get("pane-1") is None
    _log_end(env, "the reply, from the hook")  # the reader gets to the same line later
    await asyncio.sleep(0.3)  # past the grace
    assert sum("the reply, from the hook" in t for t in env.tg.texts()) == 1
    assert not _said(env, mgr_mod.MSG_EMPTY_REPLY) and not _waiting_notice(env) and not _lost(env)


async def test_a_blocked_stop_hooks_text_answers_the_chat(env: Env) -> None:
    """A pane handed its next message by its Stop hook reports no turn end at all, and the
    log's end of that turn is downgraded: the MSG block it wrote for the chat used to wait
    for RUN_WATCH_MAX_S or be given up as lost."""
    await env.inbound("go")
    await _delivered(env)
    _hook_reply(env, "---MSG-START--- to: telegram:alice re: k1\nanswered, then on to the next\n---MSG-END---")
    await _until(lambda: _said(env, "answered, then on to the next"))
    assert env.m._pending.get("pane-1") is None and not env.m._await_text.get("pane-1")
    reply = next(t for t in env.tg.texts() if "answered, then on to the next" in t)
    assert "MSG-START" not in reply
    _log_end(env, "---MSG-START--- to: telegram:alice re: k1\nanswered, then on to the next\n---MSG-END---")
    await asyncio.sleep(0.3)
    assert sum("answered, then on to the next" in t for t in env.tg.texts()) == 1


async def test_a_hook_reply_the_log_already_posted_is_not_posted_again(env: Env) -> None:
    """The reader got there first: its turn end answered the run, and the hook's copy of
    the same text (marked log_ended by app._log_ended_with) adds nothing."""
    await env.inbound("go")
    await _delivered(env)
    _log_end(env, "fast reader")
    await _until(lambda: _said(env, "fast reader"))
    _hook_reply(env, "fast reader", log_ended=True)
    env.m.on_pane_activity("pane-1", {"event_type": "turn_complete", "text": "fast reader", "source": "hook",
                                      "log_ended": True, "ts_monotonic": env.clock() + 1e-6})
    await asyncio.sleep(0.3)
    assert sum("fast reader" in t for t in env.tg.texts()) == 1


async def test_a_hook_reply_no_chat_message_asked_for_is_left_to_the_log(env: Env) -> None:
    _hook_reply(env, "typed at the keyboard")
    await asyncio.sleep(0.1)
    assert not _said(env, "typed at the keyboard")
    _log_end(env, "typed at the keyboard")  # mirrored at "full" verbosity, as before
    await _until(lambda: _said(env, "typed at the keyboard"))
    assert sum("typed at the keyboard" in t for t in env.tg.texts()) == 1


async def test_a_late_log_end_of_a_hook_answered_turn_does_not_close_the_next_run(env: Env) -> None:
    await env.inbound("first")
    await _delivered(env)
    _hook_reply(env, "reply to first")
    _hook_end(env)
    await _until(lambda: _said(env, "reply to first"))
    await env.inbound("second")
    env.fake.verdicts["k2"] = {"status": "delivered"}
    await _until(lambda: env.m._pending.get("pane-1") is not None
                 and env.m._pending["pane-1"].armed_at is not None)
    _log_end(env, "reply to first")  # the reader reaches the first turn only now
    await asyncio.sleep(0.1)
    assert env.m._pending["pane-1"].armed_at is not None
    _hook_reply(env, "reply to second")
    _hook_end(env)
    await _until(lambda: _said(env, "reply to second"))
    assert sum("reply to first" in t for t in env.tg.texts()) == 1


async def test_a_hook_without_its_own_text_is_answered_from_the_log_as_before(env: Env) -> None:
    """Older Claude Code builds, and every other vendor: no hook_reply call at all."""
    await env.inbound("go")
    await _delivered(env)
    _hook_end(env)
    await asyncio.sleep(0.05)
    assert env.m._await_text.get("pane-1")
    _log_end(env, "from the log")
    await _until(lambda: _said(env, "from the log"))
    assert sum("from the log" in t for t in env.tg.texts()) == 1


async def test_two_turns_with_the_same_text_are_two_replies_when_the_log_beats_the_second_hook(env: Env) -> None:
    """Review of a9567fc28: a remembered text must be used up by the log turn end it
    matches. Kept, the second turn's log end (same words, "好。" twice) was skipped as
    the first's copy, so when the reader beat that turn's hook nothing closed the second
    run: the hook then saw a log end with its text and stood aside, and the reply went
    the slow RUN_WATCH_MAX_S way."""
    await env.inbound("first")
    await _delivered(env)
    _hook_reply(env, "好。")
    _hook_end(env)
    await _until(lambda: _said(env, "好。"))
    _log_end(env, "好。")  # the log's end of the first turn: recognised, and used up
    await env.inbound("second")
    env.fake.verdicts["k2"] = {"status": "delivered"}
    await _until(lambda: env.m._pending.get("pane-1") is not None
                 and env.m._pending["pane-1"].armed_at is not None)
    _log_end(env, "好。")  # this time the reader is ahead of the hook
    await _until(lambda: sum("好。" in t for t in env.tg.texts()) == 2)
    assert env.m._pending.get("pane-1") is None
    _hook_reply(env, "好。", log_ended=True)  # app._log_ended_with: the log has this text
    env.m.on_pane_activity("pane-1", {"event_type": "turn_complete", "text": "好。", "source": "hook",
                                      "log_ended": True, "ts_monotonic": env.clock() + 1e-6})
    await asyncio.sleep(0.3)
    assert sum("好。" in t for t in env.tg.texts()) == 2
    assert not env.m._await_text.get("pane-1") and env.m._pending.get("pane-1") is None


async def test_a_log_end_stamped_after_the_hook_is_not_its_copy(env: Env) -> None:
    """The same words again, but the hooked turn's log end never came (an interrupted
    turn): the next turn's end is stamped after that hook fired, so it is not taken for
    the copy and answers its own run."""
    await env.inbound("first")
    await _delivered(env)
    _hook_reply(env, "好。")
    _hook_end(env)
    await _until(lambda: _said(env, "好。"))
    await env.inbound("second")
    env.fake.verdicts["k2"] = {"status": "delivered"}
    await _until(lambda: env.m._pending.get("pane-1") is not None
                 and env.m._pending["pane-1"].armed_at is not None)
    env.m.on_pane_activity("pane-1", {"event_type": "turn_complete", "text": "好。", "source": "log",
                                      "event_wall": time.time() + 5.0, "ts_monotonic": env.clock() + 1e-6})
    await _until(lambda: sum("好。" in t for t in env.tg.texts()) == 2)
    assert env.m._pending.get("pane-1") is None


# --- MSG blocks written before the turn's final message (2026-12-09) -----------------


_EARLY = "---MSG-START--- to: telegram:alice re: k1\nback online\n---MSG-END---"
_SECOND = "---MSG-START--- to: telegram:alice re: k1\nand one more thing\n---MSG-END---"


async def test_an_msg_block_before_the_turns_last_words_reaches_the_chat(env: Env) -> None:
    await env.inbound("are you back?")
    await _delivered(env)
    env.m.on_pane_activity("pane-1", {"event_type": "turn_complete", "text": "standing by", "source": "log",
                                      "turn_msgs": _EARLY, "ts_monotonic": env.clock() + 1e-6})
    await _until(lambda: _said(env, "back online"))
    assert not _said(env, "standing by")  # an MSG reply posts its blocks, not the prose


async def test_each_msg_block_of_a_turn_goes_as_its_own_message_and_once(env: Env) -> None:
    await env.inbound("status?")
    await _delivered(env)
    final = f"{_EARLY}\n\n{_SECOND}"  # the earlier block repeated in the final message
    env.m.on_pane_activity("pane-1", {"event_type": "turn_complete", "text": final, "source": "log",
                                      "turn_msgs": _EARLY, "ts_monotonic": env.clock() + 1e-6})
    await _until(lambda: _said(env, "and one more thing"))
    await asyncio.sleep(0.1)
    sent = [t for t in env.tg.texts() if "back online" in t or "and one more thing" in t]
    assert len(sent) == 2
    assert sum("back online" in t for t in sent) == 1
    assert not any("back online" in t and "and one more thing" in t for t in sent)


async def test_a_turn_that_ended_with_no_words_posts_its_msg_block(env: Env) -> None:
    """Review 2026-12-09: MSG, tool call, a thinking-only turn end, the next prompt: the
    chat got the empty-reply notice and never the block."""
    await env.inbound("are you back?")
    await _delivered(env)
    env.m.on_pane_activity("pane-1", {"event_type": "turn_complete", "text": "", "source": "log",
                                      "turn_msgs": _EARLY, "ts_monotonic": env.clock() + 1e-6})
    await _until(lambda: _said(env, "back online"))  # at the grace
    assert not _said(env, mgr_mod.MSG_EMPTY_REPLY)


async def test_a_two_line_turn_end_posts_its_msg_block_once(env: Env) -> None:
    await env.inbound("are you back?")
    await _delivered(env)
    for final in ("", "standing by"):
        env.m.on_pane_activity("pane-1", {"event_type": "turn_complete", "text": final, "source": "log",
                                          "turn_msgs": _EARLY, "ts_monotonic": env.clock() + 1e-6})
    await _until(lambda: _said(env, "back online"))
    await asyncio.sleep(0.4)  # past the grace
    assert sum("back online" in t for t in env.tg.texts()) == 1


async def test_a_summary_between_the_halves_of_a_turn_end_keeps_its_msg_block(env: Env) -> None:
    """Review 2026-12-09, seen 3 times in transcripts: thinking-only end_turn (holding the
    block), stop_hook_summary, then the end_turn with words. The reader dropped the held
    block at the summary, so the words' half came without it and replaced the hold."""
    await env.inbound("are you back?")
    await _delivered(env)
    env.m.on_pane_activity("pane-1", {"event_type": "turn_complete", "text": "", "source": "log",
                                      "turn_msgs": _EARLY, "ts_monotonic": env.clock() + 1e-6})
    env.m.on_pane_activity("pane-1", {"event_type": "turn_complete", "text": "standing by", "source": "log",
                                      "turn_msgs": "", "ts_monotonic": env.clock() + 1e-6})
    await _until(lambda: _said(env, "back online"))
    await asyncio.sleep(0.4)  # past the grace
    assert sum("back online" in t for t in env.tg.texts()) == 1


async def test_a_hooked_turn_that_ended_with_no_words_posts_its_msg_block(env: Env) -> None:
    await env.inbound("are you back?")
    await _delivered(env)
    _hook_end(env)  # the hook carried no words
    env.m.on_pane_activity("pane-1", {"event_type": "turn_complete", "text": "", "source": "log",
                                      "turn_msgs": _EARLY, "ts_monotonic": env.clock() + 1e-6})
    _log_prompt(env)  # the log moved on: no words are coming
    await _until(lambda: _said(env, "back online"))
    assert not _said(env, mgr_mod.MSG_EMPTY_REPLY)


async def test_a_wordless_hooked_turn_replies_with_its_chat_blocks_only(env: Env) -> None:
    """A turn that ended without words: its blocks to the chat are its reply; blocks to
    other panes (and the prose around them) never go to the chat."""
    env.fake.hook_msgs = {"pane-1": "---MSG-START--- to: reviewer\nplease review\n---MSG-END---"}
    await env.inbound("go")
    await _delivered(env)
    _hook_reply(env, "")
    await asyncio.sleep(0.1)
    assert not _said(env, "please review") and "pane-1" in env.m._pending  # left to the log
    env.fake.hook_msgs = {"pane-1": _EARLY}
    _hook_reply(env, "")
    await _until(lambda: _said(env, "back online"))
    assert env.m._pending.get("pane-1") is None


async def test_a_stop_hook_brings_the_turns_earlier_msg_blocks(env: Env) -> None:
    env.fake.hook_msgs = {"pane-1": _EARLY}
    await env.inbound("are you back?")
    await _delivered(env)
    _hook_reply(env, "standing by")
    await _until(lambda: _said(env, "back online"))
    assert env.fake.hook_msgs == {}  # used up
    _log_end(env, "standing by")  # the log's copy of the same turn comes later
    await asyncio.sleep(0.3)
    assert sum("back online" in t for t in env.tg.texts()) == 1


async def test_only_an_allowed_senders_direct_message_counts_as_the_user(env: Env) -> None:
    def msg(sender: str = "7", direct: bool = True, platform: str = "telegram") -> InboundMessage:
        return InboundMessage(platform=platform, account="default", chat_id=sender, thread_id="",
                              sender_id=sender, sender_name="alice", text="刪掉", message_id="m",
                              is_direct=direct, ts=time.time())

    assert env.m.counts_as_user(msg())
    assert not env.m.counts_as_user(msg(direct=False))
    assert not env.m.counts_as_user(msg(sender="99"))
    assert not env.m.counts_as_user(msg(platform="discord"))  # not on the Discord bot's list
    env.store.add_allow("discord", "7", "alice", 1)
    env.store.add_allow("slack", "7", "alice", 1)
    env.store.add_allow("matrix", "7", "alice", 1)
    assert env.m.counts_as_user(msg(platform="discord"))
    assert env.m.counts_as_user(msg(platform="slack"))
    assert not env.m.counts_as_user(msg(platform="discord", direct=False))
    assert not env.m.counts_as_user(msg(platform="matrix"))  # no buttons to press there
    await env.inbound("hello from the group")
    assert env.fake.user_chats[-1] is None


async def test_a_change_card_is_answered_once_and_only_by_the_user(env: Env) -> None:
    from agent_team_backend import change_gate

    change_gate._reset_for_test()
    applied: list[str] = []

    async def apply(items):
        applied.extend(i["id"] for i in items)
        return [{"id": i["id"], "ok": True} for i in items]

    ref = {"channel": "telegram", "account": "default", "chat_id": "7", "lang": "zh-TW"}
    change_gate.post_request_to_chat = env.m.post_change_request
    try:
        await change_gate.authorize({"kind": "pane", "pane_id": "p", "pane_name": "lead", "workspace": "/w"},
                                    "scheduler.remove", "", [{"id": "j1", "label": "nightly"}], "/w",
                                    apply=apply, chat_ref=ref)
        await change_gate.cards_sent()
        loc, card = env.tg.sent[-1]
        assert loc.chat_id == "7" and "nightly" in card and "lead" in card
        (approve_label, approve), (_, reject) = env.tg.buttons[card]
        assert approve_label == "執行" and approve.startswith("nv4:cg:") and len(approve.encode()) <= 64
        # A group press does not count, even from an allowed sender.
        await env.inbound("", callback=approve, direct=False)
        assert applied == []
        await env.inbound("", callback=approve, direct=True, chat="7", thread="")
        assert applied == ["j1"] and env.tg.sent[-1][1] == "已執行。"
        await env.inbound("", callback=approve, direct=True, chat="7", thread="")
        await env.inbound("", callback=reject, direct=True, chat="7", thread="")
        assert applied == ["j1"] and env.tg.sent[-1][1] == "這個按鈕已經用過或已過期。"
    finally:
        change_gate._reset_for_test()


async def test_a_change_card_on_discord_is_answered_by_the_users_dm_and_explains_otherwise(env: Env) -> None:
    from agent_team_backend import change_gate

    change_gate._reset_for_test()
    assert (await env.m.configure("discord", {}, {"token": "tok-" + "D"}))["ok"]
    d = env.adapters["discord"]
    env.store.add_allow("discord", "7", "alice", 1)
    applied: list[str] = []

    async def apply(items):
        applied.extend(i["id"] for i in items)
        return [{"id": i["id"], "ok": True} for i in items]

    ref = {"channel": "discord", "account": "default", "chat_id": "900", "lang": "zh-TW"}
    change_gate.post_request_to_chat = env.m.post_change_request
    try:
        await change_gate.authorize({"kind": "pane", "pane_id": "p", "pane_name": "lead", "workspace": "/w"},
                                    "scheduler.remove", "", [{"id": "j1", "label": "nightly"}], "/w",
                                    apply=apply, chat_ref=ref)
        await change_gate.cards_sent()
        card = d.sent[-1][1]
        (_, approve), _ = d.buttons[card]
        # Someone not on the list, in a direct message: told why, nothing applied.
        await env.inbound("", callback=approve, direct=True, chat="901", thread="", sender="99",
                          platform="discord")
        assert applied == [] and "允許名單" in d.sent[-1][1]
        # Someone not on the list, in a group: told why too.
        await env.inbound("", callback=approve, direct=False, chat="-5", thread="", sender="98",
                          platform="discord")
        assert applied == [] and "允許名單" in d.sent[-1][1]
        # The user, in a group: told to press it in a direct message.
        await env.inbound("", callback=approve, direct=False, chat="-5", thread="", platform="discord")
        assert applied == [] and "私訊" in d.sent[-1][1]
        # The user, in a direct message: done.
        await env.inbound("", callback=approve, direct=True, chat="900", thread="", platform="discord")
        assert applied == ["j1"] and d.sent[-1][1] == "已執行。"
    finally:
        change_gate._reset_for_test()


async def test_a_long_change_card_goes_in_parts_with_the_buttons_on_the_last(env: Env) -> None:
    from agent_team_backend import change_gate

    change_gate._reset_for_test()
    applied: list[str] = []

    async def apply(items):
        applied.extend(i["id"] for i in items)
        return [{"id": i["id"], "ok": True} for i in items]

    prompt = ("Run <step> & check " * 50).strip()
    items = [{"id": f"j{i}", "label": f"Job {i}", "detail": {"action": {
        "kind": "message", "workspace": "/w", "pane_id": "p", "pane_name": "worker", "text": prompt}}}
        for i in range(8)]
    ref = {"channel": "telegram", "account": "default", "chat_id": "7", "lang": "zh-TW"}
    change_gate.post_request_to_chat = env.m.post_change_request
    try:
        before = len(env.tg.sent)
        await change_gate.authorize({"kind": "pane", "pane_id": "p", "pane_name": "lead", "workspace": "/w"},
                                    "scheduler.update", "", items, "/w", apply=apply, chat_ref=ref)
        await change_gate.cards_sent()
        cards = [text for _, text in env.tg.sent[before:]]
        assert len(cards) > 1
        for i, card in enumerate(cards, 1):
            assert card.startswith(f"（{i}/{len(cards)}）")
            assert card.count(prompt) == card.count("\u2022 Job ")
        assert sum(card.count(prompt) for card in cards) == 8
        assert [card in env.tg.buttons for card in cards] == [False] * (len(cards) - 1) + [True]
        (_, approve), _ = env.tg.buttons[cards[-1]]
        await env.inbound("", callback=approve, direct=True, chat="7", thread="")
        assert applied == [f"j{i}" for i in range(8)] and env.tg.sent[-1][1] == "已執行。"
        # Sent as plain text: what shows is what is applied.
        assert all(card in env.tg.plain for card in cards)
        # The parts before the last stay as they were sent.
        assert env.tg.edits == []
    finally:
        change_gate._reset_for_test()


async def _post_card(env: Env, items: list[dict]) -> tuple[list[str], list[tuple[str, str]], list[str]]:
    """Post a change request with ``items`` to chat 7: what was sent, the buttons, what was applied."""
    from agent_team_backend import change_gate

    applied: list[str] = []

    async def apply(chosen):
        applied.extend(i["id"] for i in chosen)
        return [{"id": i["id"], "ok": True} for i in chosen]

    ref = {"channel": "telegram", "account": "default", "chat_id": "7", "lang": "zh-TW"}
    change_gate.post_request_to_chat = env.m.post_change_request
    before = len(env.tg.sent)
    await change_gate.authorize({"kind": "pane", "pane_id": "p", "pane_name": "lead", "workspace": "/w"},
                                "scheduler.update", "", items, "/w", apply=apply, chat_ref=ref)
    await change_gate.cards_sent()
    sent = [text for _, text in env.tg.sent[before:]]
    rec = change_gate.requests.pending()[-1]
    return sent, list(rec.button_tokens.items()), applied


def _long_items(n: int) -> list[dict]:
    prompt = ("Run step and check " * 150).strip()
    return [{"id": f"j{i}", "label": f"Job {i}", "detail": {"action": {
        "kind": "message", "workspace": "/w", "pane_id": "p", "pane_name": "worker", "text": prompt}}}
        for i in range(n)]


def _card_messages(sent: list[str]) -> list[str]:
    """The messages of one card in ``sent``: the numbered run that ends with its buttons."""
    return [text for text in sent if text.startswith("（")]


async def _press(env: Env, token: str) -> None:
    await env.inbound("", callback="nv4:cg:" + token, direct=True, chat="7", thread="")


async def test_a_change_card_of_thirty_items_is_sent_whole_with_the_buttons_on_the_last(env: Env) -> None:
    from agent_team_backend import change_gate

    change_gate._reset_for_test()
    try:
        sent, tokens, applied = await _post_card(env, _long_items(30))
        assert len(sent) > change_gate_text_parts_old_cap() and sent == _card_messages(sent)
        assert all(text.startswith(f"（{i}/{len(sent)}）") for i, text in enumerate(sent, 1))
        assert sum(text.count("\u2022 Job ") for text in sent) == 30
        assert [text in env.tg.buttons for text in sent] == [False] * (len(sent) - 1) + [True]
        approve = next(t for t, d in tokens if d == "approve")
        await _press(env, approve)
        assert applied == [f"j{i}" for i in range(30)]
    finally:
        change_gate._reset_for_test()


def change_gate_text_parts_old_cap() -> int:
    return 8  # the cap there was: a card is never cut short of the chat any more


async def test_a_message_that_fails_is_tried_again(env: Env) -> None:
    from agent_team_backend import change_gate

    change_gate._reset_for_test()
    try:
        env.tg.fail_sends_after = len(env.tg.sent) + 1
        sent, tokens, _ = await _post_card(env, _long_items(4))
        assert sent == _card_messages(sent) and len(sent) > 1
        assert sent[-1] in env.tg.buttons and len(tokens) == 2
    finally:
        change_gate._reset_for_test()


async def test_a_card_that_still_fails_says_how_to_resend_and_keeps_its_buttons(env: Env) -> None:
    from agent_team_backend import change_gate

    change_gate._reset_for_test()
    try:
        env.tg.fail_sends_after, env.tg.fail_times = len(env.tg.sent) + 1, 2
        sent, tokens, applied = await _post_card(env, _long_items(4))
        assert sent[-1] == "卡片沒送完整，回覆「重送」就會重新送一次。"
        assert len(tokens) == 2
        await _press(env, next(t for t, d in tokens if d == "approve"))
        assert applied == [f"j{i}" for i in range(4)]
    finally:
        change_gate._reset_for_test()


async def test_a_change_that_crashes_is_told_as_not_applied_without_its_error(env: Env) -> None:
    from agent_team_backend import change_gate

    change_gate._reset_for_test()
    try:
        detail = "boom at " + "/Users/" + "someone/.ssh/id"

        async def apply(chosen):
            raise RuntimeError(detail)

        ref = {"channel": "telegram", "account": "default", "chat_id": "7", "lang": "zh-TW"}
        change_gate.post_request_to_chat = env.m.post_change_request
        await change_gate.authorize({"kind": "pane", "pane_id": "p", "pane_name": "lead", "workspace": "/w"},
                                    "scheduler.update", "", _long_items(1), "/w", apply=apply, chat_ref=ref)
        await change_gate.cards_sent()
        rec = change_gate.requests.pending()[-1]
        await _press(env, next(t for t, d in rec.button_tokens.items() if d == "approve"))
        reply = env.tg.sent[-1][1]
        assert reply == "沒有套用。" and "boom" not in reply
    finally:
        change_gate._reset_for_test()


async def test_resend_sends_the_whole_card_again_and_spends_the_old_buttons(env: Env) -> None:
    from agent_team_backend import change_gate

    change_gate._reset_for_test()
    try:
        env.tg.fail_sends_after, env.tg.fail_times = len(env.tg.sent) + 1, 2
        _, old, applied = await _post_card(env, _long_items(4))
        # Only the user's own direct message resends: not a group, not a stranger.
        before = len(env.tg.sent)
        await env.inbound("重送", direct=False, chat="7", thread="")
        await env.inbound("重送", sender="99", direct=True, chat="99", thread="")
        assert not _card_messages([text for _, text in env.tg.sent[before:]])
        await env.inbound("重送", direct=True, chat="7", thread="")
        await change_gate.cards_sent()
        again = _card_messages([text for _, text in env.tg.sent[before:]])
        assert len(again) > 1 and all(text.startswith(f"（{i}/{len(again)}）") for i, text in enumerate(again, 1))
        assert sum(text.count("\u2022 Job ") for text in again) == 4
        assert again[-1] in env.tg.buttons
        new = list(change_gate.requests.pending()[-1].button_tokens.items())
        assert new and not set(dict(new)) & set(dict(old))
        await _press(env, next(t for t, d in old if d == "approve"))
        assert applied == [] and env.tg.sent[-1][1] == "這個按鈕已經用過或已過期。"
        await _press(env, next(t for t, d in new if d == "approve"))
        assert applied == [f"j{i}" for i in range(4)]
    finally:
        change_gate._reset_for_test()


async def test_resend_once_every_card_is_decided_goes_to_the_pane_as_usual(env: Env) -> None:
    from agent_team_backend import change_gate

    change_gate._reset_for_test()
    try:
        _seen_dm(env, "7")
        await env.m.bind("pane-2", "api-refactor", "telegram", "existing", "7", "")
        _, tokens, applied = await _post_card(env, _long_items(2))
        await _press(env, next(t for t, d in tokens if d == "reject"))
        before = len(env.tg.sent)
        await env.inbound("重送", direct=True, chat="7", thread="")
        await change_gate.cards_sent()
        await _until(lambda: any("重送" in d[1] for d in env.fake.delivered))
        assert env.tg.sent[before:] == [] and applied == []
    finally:
        change_gate._reset_for_test()


async def test_a_card_of_many_messages_does_not_hold_up_the_request(env: Env) -> None:
    from agent_team_backend import change_gate

    change_gate._reset_for_test()
    gate = asyncio.Event()
    real = env.tg.send_text

    async def slow(loc, text, **kw):
        await gate.wait()
        return await real(loc, text, **kw)

    env.tg.send_text = slow  # type: ignore[method-assign]
    try:
        ref = {"channel": "telegram", "account": "default", "chat_id": "7", "lang": "zh-TW"}
        change_gate.post_request_to_chat = env.m.post_change_request
        before = len(env.tg.sent)
        d = await asyncio.wait_for(change_gate.authorize(
            {"kind": "pane", "pane_id": "p", "pane_name": "lead", "workspace": "/w"},
            "scheduler.update", "", _long_items(30), "/w", chat_ref=ref), 2)
        assert d.answer()["status"] == "pending_confirmation" and env.tg.sent[before:] == []
        gate.set()
        await change_gate.cards_sent()
        sent = [text for _, text in env.tg.sent[before:]]
        assert len(sent) > 8 and sent[-1] in env.tg.buttons
    finally:
        change_gate._reset_for_test()


async def test_a_card_that_fails_in_the_background_still_says_how_to_resend(env: Env, caplog) -> None:
    from agent_team_backend import change_gate

    change_gate._reset_for_test()
    try:
        env.tg.fail_sends_after, env.tg.fail_times = len(env.tg.sent) + 1, 2
        sent, tokens, _ = await _post_card(env, _long_items(4))
        assert sent[-1] == "卡片沒送完整，回覆「重送」就會重新送一次。" and len(tokens) == 2
        assert "change card not sent in full" in caplog.text
    finally:
        change_gate._reset_for_test()


# --- a request no chat asked for goes to a direct chat of the user ------------------------


def _chat(env: Env, chat_id: str, kind: str, seen: int = 1, allowed: bool = True) -> None:
    # On Telegram a direct chat's id is the person's.
    env.store.remember_chat("telegram", mgr_mod._bot_key(env.tg), chat_id, chat_id, kind, False, seen,  # noqa: SLF001
                            chat_id if kind == "direct" else "")
    if allowed and kind == "direct":
        env.store.add_allow("telegram", chat_id, f"user {chat_id}", 1)


async def _unasked(env: Env, actor: dict | None = None, *, kind: str = "scheduler.remove",
                   chat_ref: dict | None = None) -> tuple[list[tuple[str, str]], list[str], str]:
    """An agent's request with no instruction and no chat behind it: where its
    card went (chat id, text), what was applied, and the request id."""
    from agent_team_backend import change_gate

    applied: list[str] = []

    async def apply(chosen):
        applied.extend(i["id"] for i in chosen)
        return [{"id": i["id"], "ok": True} for i in chosen]

    change_gate.post_request_to_chat = env.m.post_change_request
    change_gate.find_user_chat = env.m.find_change_chat
    before = len(env.tg.sent)
    d = await change_gate.authorize(actor or {"kind": "pane", "pane_id": "pane-2", "pane_name": "lead",
                                              "workspace": "/w"},
                                    kind, "", [{"id": "j1", "label": "nightly"}], "/w", apply=apply,
                                    chat_ref=chat_ref)
    assert d.decision == "request"
    await change_gate.cards_sent()
    return [(loc.chat_id, text) for loc, text in env.tg.sent[before:]], applied, d.request_id


@pytest.fixture
def gate_reset():
    from agent_team_backend import change_gate

    change_gate._reset_for_test()
    yield
    change_gate._reset_for_test()


async def test_an_unasked_card_goes_to_the_panes_own_direct_chat(env: Env, gate_reset) -> None:
    _chat(env, "41", "direct", seen=5)
    _chat(env, "42", "direct", seen=9)
    env.store.bind("pane-2", Location("telegram", "default", "41", ""))
    env.store.bind("pane-8", Location("telegram", "default", "42", ""))
    sent, _, _ = await _unasked(env)
    assert [chat for chat, _ in sent] == ["41"]


async def test_an_unasked_card_goes_to_the_parents_direct_chat(env: Env, gate_reset) -> None:
    _chat(env, "43", "direct", seen=5)
    _chat(env, "42", "direct", seen=9)
    env.m._seams.pane_directory = lambda: [{"pane_id": "pane-2", "spawned_by": "pane-1"},  # noqa: SLF001
                                            {"pane_id": "pane-1", "spawned_by": ""}]
    env.store.bind("pane-1", Location("telegram", "default", "43", ""))
    env.store.bind("pane-8", Location("telegram", "default", "42", ""))
    sent, _, _ = await _unasked(env)
    assert [chat for chat, _ in sent] == ["43"]


async def test_an_unasked_card_goes_up_to_the_commanders_direct_chat(env: Env, gate_reset) -> None:
    _chat(env, "43", "direct", seen=5)
    env.m._seams.pane_directory = lambda: [{"pane_id": "pane-2", "spawned_by": "pane-1"},  # noqa: SLF001
                                            {"pane_id": "pane-1", "spawned_by": "pane-0"},
                                            {"pane_id": "pane-0", "spawned_by": ""}]
    env.store.unbind("pane-1")
    env.store.bind("pane-0", Location("telegram", "default", "43", ""))
    sent, _, _ = await _unasked(env)
    assert [chat for chat, _ in sent] == ["43"]


async def test_an_unasked_card_of_a_pane_bound_to_the_main_bots_group_goes_to_its_latest_direct_chat(
    env: Env, gate_reset,
) -> None:
    """The group takes no card; the main bot it is on is the pane's: its direct chat
    that last had a message in, as in 0.2.57."""
    _chat(env, "-100", "group", seen=9)
    _chat(env, "41", "direct", seen=3)
    _chat(env, "42", "direct", seen=5)
    env.store.bind("pane-2", Location("telegram", "default", "-100", ""))
    env.store.bind("pane-7", Location("telegram", "default", "41", ""))
    env.store.bind("pane-8", Location("telegram", "default", "42", ""))
    sent, _, _ = await _unasked(env)
    assert [chat for chat, _ in sent] == ["42"]


async def test_a_main_bot_group_panes_card_may_go_to_the_main_bots_direct_chat_on_another_platform(
    env: Env, gate_reset,
) -> None:
    """As in 0.2.57: any main bot's direct chat, whichever platform the group is on."""
    assert (await env.m.configure("discord", {}, {"token": "tok-" + "D"}))["ok"]
    d = env.adapters["discord"]
    env.store.remember_chat("discord", mgr_mod._bot_key(d), "61", "61", "direct", False, 9, "u-61")  # noqa: SLF001
    env.store.add_allow("discord", "u-61", "alice", 1)
    env.store.bind("pane-8", Location("discord", "default", "61", ""))
    _chat(env, "-100", "group", seen=9)
    _chat(env, "42", "direct", seen=5)
    env.store.bind("pane-2", Location("telegram", "default", "-100", ""))
    env.store.bind("pane-7", Location("telegram", "default", "42", ""))
    await _unasked(env)
    assert [loc.chat_id for loc, _ in d.sent] == ["61"]


async def test_an_unasked_card_of_a_pane_bound_to_a_client_bots_group_stays_on_the_computer(
    env: Env, gate_reset,
) -> None:
    from agent_team_backend import change_gate

    b = await _second_bot(env)
    env.store.remember_chat("telegram", mgr_mod._bot_key(b), "-200", "client", "group", False, 9)  # noqa: SLF001
    env.store.bind("pane-2", Location("telegram", "bot-b1", "-200", ""))
    _chat(env, "42", "direct", seen=5)
    env.store.bind("pane-8", Location("telegram", "default", "42", ""))
    sent, _, rid = await _unasked(env)
    assert sent == [] and b.sent == [] and change_gate.requests.get(rid).status == "pending"


async def test_an_unasked_card_of_a_pane_no_chat_is_bound_to_stays_on_the_computer(env: Env, gate_reset) -> None:
    """Only a chat related to the pane takes its card (2026-12-17: a plan card of a
    pane no chat was bound to reached another project's chat): never the main bot's
    latest direct chat."""
    from agent_team_backend import change_gate

    _chat(env, "41", "direct", seen=5)
    _chat(env, "42", "direct", seen=9)
    _chat(env, "44", "direct", seen=7)
    for pane, chat in (("pane-7", "41"), ("pane-8", "42"), ("pane-9", "44")):
        env.store.bind(pane, Location("telegram", "default", chat, ""))
    sent, _, rid = await _unasked(env)
    assert sent == [] and change_gate.requests.get(rid).status == "pending"


async def test_an_unasked_card_of_an_outside_tool_stays_on_the_computer(env: Env, gate_reset) -> None:
    from agent_team_backend import change_gate

    _chat(env, "42", "direct", seen=9)
    env.store.bind("pane-8", Location("telegram", "default", "42", ""))
    sent, _, rid = await _unasked(env, {"kind": "external"})
    assert sent == [] and change_gate.requests.get(rid).status == "pending"


async def test_an_unasked_card_with_no_direct_chat_stays_in_the_window(env: Env, gate_reset) -> None:
    from agent_team_backend import change_gate

    _chat(env, "-100", "group", seen=9)
    env.store.bind("pane-2", Location("telegram", "default", "-100", ""))
    sent, _, rid = await _unasked(env)
    assert sent == [] and change_gate.requests.get(rid).status == "pending"


async def test_an_unasked_card_answered_in_the_chat_closes_the_window_card(env: Env, gate_reset) -> None:
    from agent_team_backend import change_gate

    announced: list[dict] = []

    async def announce(request: dict) -> None:
        announced.append(request)

    change_gate.announce_request = announce
    _chat(env, "42", "direct", seen=9)
    env.store.bind("pane-2", Location("telegram", "default", "42", ""))
    sent, applied, rid = await _unasked(env)
    assert sent and sent[-1][1] in env.tg.buttons
    (_, approve), _ = env.tg.buttons[sent[-1][1]]
    await env.inbound("", callback=approve, direct=True, chat="42", thread="")
    assert applied == ["j1"]
    assert [(a["request_id"], a["status"]) for a in announced][-1] == (rid, "completed")


async def test_an_unasked_card_says_the_user_did_not_ask_for_it(env: Env, gate_reset) -> None:
    _chat(env, "42", "direct", seen=9)
    env.store.bind("pane-2", Location("telegram", "default", "42", ""))
    sent, _, _ = await _unasked(env)
    assert sent[0][1].split("\n")[1] == "這不是你下的指令，是 lead 自己提出的。"


def _at(chat_id: str) -> dict:
    return {"channel": "telegram", "account": "default", "chat_id": chat_id, "thread_id": ""}


async def test_an_unasked_card_skips_the_direct_chat_of_someone_no_longer_allowed(env: Env, gate_reset) -> None:
    _chat(env, "41", "direct", seen=5, allowed=False)
    _chat(env, "42", "direct", seen=9)
    env.store.bind("pane-2", Location("telegram", "default", "41", ""))
    env.store.bind("pane-8", Location("telegram", "default", "42", ""))
    sent, _, _ = await _unasked(env)
    assert sent == []
    # Asked from that chat, it still does not go back there.
    sent, _, _ = await _unasked(env, kind="pairing.approve", chat_ref=_at("41"))
    assert sent == []


async def test_an_unasked_card_skips_a_client_bots_direct_chat(env: Env, gate_reset) -> None:
    b = await _second_bot(env)
    env.store.remember_chat("telegram", mgr_mod._bot_key(b), "51", "51", "direct", False, 9, "51")  # noqa: SLF001
    env.store.add_allow("telegram", "51", "client", 1, "bot-b1")
    env.store.bind("pane-2", Location("telegram", "bot-b1", "51", ""))
    _chat(env, "42", "direct", seen=5)
    env.store.bind("pane-8", Location("telegram", "default", "42", ""))
    sent, _, _ = await _unasked(env)
    assert sent == [] and b.sent == []


async def test_an_unasked_card_skips_a_direct_chat_whose_buttons_cannot_be_pressed(env: Env, gate_reset) -> None:
    assert (await env.m.configure("discord", {}, {"token": "tok-" + "D"}))["ok"]
    d = env.adapters["discord"]
    d.capabilities = NO_BUTTONS
    env.store.remember_chat("discord", mgr_mod._bot_key(d), "61", "61", "direct", False, 9, "u-61")  # noqa: SLF001
    env.store.add_allow("discord", "u-61", "alice", 1)
    env.store.bind("pane-2", Location("discord", "default", "61", ""))
    _chat(env, "42", "direct", seen=5)
    env.store.bind("pane-8", Location("telegram", "default", "42", ""))
    sent, _, _ = await _unasked(env)
    assert sent == [] and d.sent == []


@pytest.mark.parametrize("platform", ["discord", "slack"])
async def test_an_unasked_card_reaches_a_direct_chat_whose_id_is_not_the_persons(
    env: Env, gate_reset, platform: str,
) -> None:
    """On Discord and Slack a direct chat's id is a channel's, not the person's:
    who it is with is the chat's remembered sender."""
    assert (await env.m.configure(platform, {}, {"token": "tok-" + "P"}))["ok"]
    ad = env.adapters[platform]
    env.store.remember_chat(platform, mgr_mod._bot_key(ad), "D61", "alice", "direct", False, 9, "U61")  # noqa: SLF001
    env.store.add_allow(platform, "U61", "alice", 1)
    env.store.bind("pane-2", Location(platform, "default", "D61", ""))
    await _unasked(env)
    assert [loc.chat_id for loc, _ in ad.sent] == ["D61"]


async def test_a_telegram_private_chat_remembered_without_its_sender_still_takes_a_card(
    env: Env, gate_reset,
) -> None:
    """A row remembered before senders were kept: a Telegram private chat's id is the
    person's own, so the card still reaches it."""
    env.store.remember_chat("telegram", mgr_mod._bot_key(env.tg), "41", "alice", "direct", False, 9)  # noqa: SLF001
    env.store.add_allow("telegram", "41", "alice", 1)
    env.store.bind("pane-2", Location("telegram", "default", "41", ""))
    sent, _, _ = await _unasked(env)
    assert [chat for chat, _ in sent] == ["41"]


async def test_a_notice_of_a_pane_no_chat_is_bound_to_reaches_no_chat(env: Env) -> None:
    """A plan in review of a pane no chat is bound to: never the main bot's latest direct chat."""
    env.store.unbind("pane-1")
    _chat(env, "41", "direct", seen=9)
    env.store.bind("pane-8", Location("telegram", "default", "41", ""))
    assert env.m._user_dms_for("pane-9") == []  # noqa: SLF001
    assert [loc.chat_id for loc in env.m._user_dms_for("pane-8")] == ["41"]  # noqa: SLF001


async def test_a_group_remembered_without_a_sender_is_never_taken_for_a_private_chat(env: Env, gate_reset) -> None:
    from agent_team_backend import change_gate

    env.store.unbind("pane-1")
    env.store.remember_chat("telegram", mgr_mod._bot_key(env.tg), "-1005", "dev", "group", True, 9)  # noqa: SLF001
    env.store.add_allow("telegram", "-1005", "dev", 1)
    env.store.bind("pane-2", Location("telegram", "default", "-1005", ""))
    sent, _, rid = await _unasked(env)
    assert sent == [] and change_gate.requests.get(rid).status == "pending"
    assert env.m._user_dms_for("pane-9") == []  # noqa: SLF001


@pytest.mark.parametrize("platform", ["discord", "slack"])
async def test_a_private_chat_off_telegram_remembered_without_its_sender_waits_for_its_next_message(
    env: Env, gate_reset, platform: str,
) -> None:
    assert (await env.m.configure(platform, {}, {"token": "tok-" + "P"}))["ok"]
    ad = env.adapters[platform]
    env.store.remember_chat(platform, mgr_mod._bot_key(ad), "61", "alice", "direct", False, 9)  # noqa: SLF001
    env.store.add_allow(platform, "61", "alice", 1)
    env.store.bind("pane-2", Location(platform, "default", "61", ""))
    await _unasked(env)
    assert ad.sent == []


async def test_an_unasked_card_stays_in_the_window_when_no_direct_chat_can_press(env: Env, gate_reset) -> None:
    from agent_team_backend import change_gate

    _chat(env, "41", "direct", seen=5)
    env.store.bind("pane-2", Location("telegram", "default", "41", ""))
    env.tg.capabilities = NO_BUTTONS
    sent, _, rid = await _unasked(env)
    assert sent == [] and change_gate.requests.get(rid).status == "pending"


async def test_a_dm_only_card_never_goes_to_the_group_it_was_asked_from(env: Env, gate_reset) -> None:
    _chat(env, "-100", "group", seen=9)
    _chat(env, "42", "direct", seen=5)
    env.store.bind("pane-2", Location("telegram", "default", "-100", ""))
    env.store.bind("pane-8", Location("telegram", "default", "42", ""))
    sent, _, _ = await _unasked(env, kind="channel.bind_group", chat_ref=_at("-100"))
    assert {chat for chat, _ in sent} == {"42"}


async def test_a_dm_only_card_asked_from_a_direct_chat_goes_back_there(env: Env, gate_reset) -> None:
    _chat(env, "41", "direct", seen=5)
    _chat(env, "42", "direct", seen=9)
    env.store.bind("pane-8", Location("telegram", "default", "42", ""))
    sent, _, _ = await _unasked(env, kind="pairing.approve", chat_ref=_at("41"))
    assert {chat for chat, _ in sent} == {"41"}


async def test_a_dm_only_card_with_no_direct_chat_stays_in_the_window(env: Env, gate_reset) -> None:
    from agent_team_backend import change_gate

    _chat(env, "-100", "group", seen=9)
    env.store.bind("pane-2", Location("telegram", "default", "-100", ""))
    sent, _, rid = await _unasked(env, kind="channel.bind_new_chat", chat_ref=_at("-100"))
    assert sent == [] and change_gate.requests.get(rid).status == "pending"


async def _discord_main_dm(env: Env, chat_id: str = "61", seen: int = 9):
    """The main bot on Discord too, with an allowed direct chat: its adapter."""
    assert (await env.m.configure("discord", {}, {"token": "tok-" + "D"}))["ok"]
    d = env.adapters["discord"]
    env.store.remember_chat("discord", mgr_mod._bot_key(d), chat_id, chat_id, "direct", False, seen,  # noqa: SLF001
                            "u-" + chat_id)
    env.store.add_allow("discord", "u-" + chat_id, "alice", 1)
    return d


async def test_a_dm_only_card_asked_from_a_telegram_group_stays_on_telegram(env: Env, gate_reset) -> None:
    """2026-12-17 (user, option b): a card asked from a chat goes only to that
    platform's main bot, never another platform's, even its latest chat."""
    d = await _discord_main_dm(env)
    env.store.bind("pane-8", Location("discord", "default", "61", ""))
    _chat(env, "-100", "group", seen=9)
    _chat(env, "42", "direct", seen=5)
    env.store.bind("pane-2", Location("telegram", "default", "-100", ""))
    env.store.bind("pane-7", Location("telegram", "default", "42", ""))
    sent, _, _ = await _unasked(env, kind="channel.bind_group", chat_ref=_at("-100"))
    assert [chat for chat, _ in sent] == ["42"] and d.sent == []


async def test_a_dm_only_card_asked_from_a_platform_with_no_direct_chat_stays_in_the_window(
    env: Env, gate_reset,
) -> None:
    from agent_team_backend import change_gate

    d = await _discord_main_dm(env)
    env.store.bind("pane-8", Location("discord", "default", "61", ""))
    _chat(env, "-100", "group", seen=9)
    env.store.bind("pane-2", Location("telegram", "default", "-100", ""))
    sent, _, rid = await _unasked(env, kind="channel.bind_group", chat_ref=_at("-100"))
    assert sent == [] and d.sent == [] and change_gate.requests.get(rid).status == "pending"


async def test_a_developer_application_card_goes_to_a_direct_chat_never_a_group(env: Env, gate_reset) -> None:
    # The application carries the user's legal name and email: a group never sees it.
    _chat(env, "-100", "group", seen=9)
    _chat(env, "42", "direct", seen=5)
    env.store.bind("pane-2", Location("telegram", "default", "42", ""))
    sent, _, _ = await _unasked(env, kind="developer.apply", chat_ref=_at("-100"))
    assert {chat for chat, _ in sent} == {"42"}


async def test_a_developer_application_card_with_no_direct_chat_stays_in_the_window(env: Env, gate_reset) -> None:
    from agent_team_backend import change_gate

    _chat(env, "-100", "group", seen=9)
    env.store.bind("pane-2", Location("telegram", "default", "-100", ""))
    sent, _, rid = await _unasked(env, kind="developer.apply", chat_ref=_at("-100"))
    assert sent == [] and change_gate.requests.get(rid).status == "pending"


async def test_a_change_filed_with_no_receipt_through_run_reaches_the_users_direct_chat(env: Env, gate_reset) -> None:
    """A host's consent or any change an agent starts by itself goes through run()
    with no receipt and no chat: its card still reaches the user's direct chat."""
    from agent_team_backend import change_gate

    _chat(env, "41", "direct", seen=5)
    env.store.bind("pane-2", Location("telegram", "default", "41", ""))
    change_gate.post_request_to_chat = env.m.post_change_request
    change_gate.find_user_chat = getattr(env.m, "find_change_chat", None)
    before = len(env.tg.sent)

    async def apply(items):
        return [{"id": i["id"], "ok": True} for i in items]

    out = await change_gate.run({"kind": "pane", "pane_id": "pane-2", "pane_name": "lead", "workspace": "/w"},
                                "plugin.install", "Install Notes", [{"id": "notes", "label": "Notes"}], "/w", "",
                                apply)
    assert out["status"] == "pending_confirmation"
    await change_gate.cards_sent()
    assert [loc.chat_id for loc, _ in env.tg.sent[before:]] == ["41"]


async def test_a_card_button_pressed_in_another_chat_does_not_count(env: Env, gate_reset) -> None:
    """A press counts only in the chat its card went to: a token carried to
    another chat (a synced instruction, a forwarded card) carries nothing out."""
    sent, tokens, applied = await _post_card(env, [{"id": "j1", "label": "Nightly"}])
    approve = next(t for t, d in tokens if d == "approve")
    before = len(env.tg.sent)
    await env.inbound("", callback="nv4:cg:" + approve, direct=True, chat="8", thread="")
    assert applied == [] and [text for _, text in env.tg.sent[before:]] == ["這張卡片不在這個聊天。"]
    # In the card's own chat the same button still answers it.
    await _press(env, approve)
    assert applied == ["j1"]


async def test_pending_in_a_chat_without_buttons_leaves_change_cards_where_they_are(env: Env, gate_reset) -> None:
    """A change card is answered only by its buttons: /pending in a chat that has
    none does not move it there, where it could not be answered."""
    from agent_team_backend import change_gate

    env.tg.capabilities = NO_BUTTONS
    _, _, rid = await _unasked(env)
    before = len(env.tg.sent)
    await env.inbound("/pending", sender="7", chat="7", thread="", direct=True)
    await change_gate.cards_sent()
    assert change_gate.requests.get(rid).chat_ref is None
    assert not any("要執行嗎" in text for _, text in env.tg.sent[before:])


async def test_an_old_question_is_not_answered_once_its_pane_asks_it_again(env: Env) -> None:
    """A pane restarted by an account switch (the user's, an agent's or the automatic one)
    asks the same words again: the old button must not answer the new question."""
    env.fake.kind, env.fake.prompt, env.fake.options = "question", "Which way?", ["Left", "Right"]
    env.fake.awaiting_extra = {"run": "term-1"}
    await _awaiting(env)
    await _until_relay_prompt(env)
    rid = _relay_id(env)
    probe = env.m._check_awaiting
    held = True

    async def check_awaiting(adapter, pane_id, pending):
        if not held:
            await probe(adapter, pane_id, pending)

    env.m._check_awaiting = check_awaiting
    env.fake.awaiting_extra = {"run": "term-2"}
    await env.inbound(f"2 {rid}")
    held = False
    assert env.fake.answers == [] and mgr_mod.MSG_RELAY_PROMPT_CHANGED in env.tg.texts()
