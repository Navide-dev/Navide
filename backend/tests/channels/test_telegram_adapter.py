from __future__ import annotations

import asyncio
import dataclasses
import threading
import time

import httpx
import pytest

from agent_team_backend.channels import telegram as telegram_mod
from agent_team_backend.channels import store as store_mod
from agent_team_backend.channels.base import ChannelSendError, InboundMessage, Location
from agent_team_backend.channels.store import ChannelStore
from agent_team_backend.channels.telegram import CONFLICT_MIN_ATTEMPT, TelegramAdapter
from agent_team_backend.db import Database

from .fake_telegram import FakeBotApi

TOKEN = "12345:SECRET"


class MemOffsets:
    def __init__(self) -> None:
        self.rows: dict[tuple[str, str], tuple[str, int]] = {}
        self.seen: set[tuple[str, str, str, int]] = set()

    def get_offset(self, platform: str, account: str, bot_id: str) -> int | None:
        row = self.rows.get((platform, account))
        return row[1] if row and row[0] == bot_id else None

    def set_offset(self, platform: str, account: str, bot_id: str, offset: int) -> None:
        self.rows[(platform, account)] = (bot_id, offset)

    def update_seen(self, platform: str, account: str, bot_id: str, update_id: int) -> bool:
        return (platform, account, bot_id, update_id) in self.seen

    def mark_update_seen(self, platform: str, account: str, bot_id: str, update_id: int) -> None:
        self.seen.add((platform, account, bot_id, update_id))


async def _until(pred, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not pred():
        if time.monotonic() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.02)


def _adapter(api: FakeBotApi, offsets: MemOffsets | None = None, token: str = TOKEN) -> TelegramAdapter:
    return TelegramAdapter(token, base_url=api.base_url, offset_store=offsets,
                           backoff=lambda attempt, r: 0.05, poll_timeout_s=1)


@pytest.fixture
def api():
    with FakeBotApi(TOKEN) as fake:
        yield fake


async def test_poll_delivers_messages_and_persists_offset(api: FakeBotApi) -> None:
    offsets = MemOffsets()
    got: list[InboundMessage] = []

    async def emit(msg: InboundMessage) -> None:
        got.append(msg)

    ad = _adapter(api, offsets)
    uid = api.push_message(chat_id=42, text="hello")
    await ad.start(emit)
    try:
        await _until(lambda: got)
        assert ad.status.lifecycle == "ready" and ad.status.identity == "@navide_bot"
        assert ad.status.display_name == "Navide"  # getMe's first_name, for the app's channel labels
        m = got[0]
        assert (m.chat_id, m.sender_id, m.text, m.is_direct, m.thread_id) == ("42", "7", "hello", True, "")
        assert (m.sender_username, m.sender_display) == ("alice", "")  # the fake sender has no first name
        assert api.calls_of("deleteWebhook") == [{"drop_pending_updates": False}]
        await _until(lambda: offsets.rows.get(("telegram", "default")) == ("12345", uid + 1))
    finally:
        await ad.stop()
    assert ad.status.lifecycle == "stopped"


async def test_offset_resumes_for_same_bot_and_is_discarded_for_other_bot(api: FakeBotApi) -> None:
    offsets = MemOffsets()
    offsets.set_offset("telegram", "default", "12345", 777)
    ad = _adapter(api, offsets)

    async def emit(msg: InboundMessage) -> None:
        pass

    await ad.start(emit)
    await _until(lambda: api.calls_of("getUpdates"))
    await ad.stop()
    assert api.calls_of("getUpdates")[0]["offset"] == 777

    # Stored offset belongs to another bot id: the new bot starts without one.
    api.calls.clear()
    offsets.rows[("telegram", "default")] = ("99999", 555)
    ad2 = _adapter(api, offsets)
    await ad2.start(emit)
    await _until(lambda: api.calls_of("getUpdates"))
    await ad2.stop()
    assert "offset" not in api.calls_of("getUpdates")[0]


async def test_409_reports_another_consumer_and_recovers(api: FakeBotApi) -> None:
    api.fail("getUpdates", 409, "Conflict: terminated by other getUpdates request", times=2)
    got: list[InboundMessage] = []

    async def emit(msg: InboundMessage) -> None:
        got.append(msg)

    ad = TelegramAdapter(TOKEN, base_url=api.base_url, backoff=lambda a, r: 0.3, poll_timeout_s=1)
    await ad.start(emit)
    try:
        await _until(lambda: ad.status.lifecycle == "recovering")
        assert "409" in ad.status.last_error and "另一個程式" in ad.status.last_error
        assert TOKEN not in ad.status.last_error
        api.push_message(chat_id=1, text="after")
        await _until(lambda: got)
        assert ad.status.lifecycle == "ready" and ad.status.last_error == ""
    finally:
        await ad.stop()


async def test_backoff_restarts_after_a_successful_poll(api: FakeBotApi) -> None:
    # Three failures, then polling works, then one more failure: that one is a
    # fresh drop and must wait the first-step delay, not the fourth.
    attempts: list[int] = []

    def backoff(attempt: int, _r: float) -> float:
        attempts.append(attempt)
        return 0.01

    async def emit(_msg: InboundMessage) -> None:
        pass

    api.fail("getUpdates", 500, "Internal Server Error", times=3)
    ad = TelegramAdapter(TOKEN, base_url=api.base_url, backoff=backoff, poll_timeout_s=1, stable_s=0.0)
    await ad.start(emit)
    try:
        await _until(lambda: len(attempts) == 3 and ad.status.lifecycle == "ready"
                     and len(api.calls_of("getUpdates")) >= 5)
        api.fail("getUpdates", 500, "Internal Server Error")
        await _until(lambda: len(attempts) == 4)
        assert attempts == [1, 2, 3, 1]
    finally:
        await ad.stop()


async def test_a_session_that_answers_then_drops_at_once_keeps_backing_off(api: FakeBotApi) -> None:
    # Same rule as ReceiveLoop: only a session that stayed up READY_STABLE_S
    # restarts the series, or a server that answers once and fails would be
    # retried at the first-step delay forever.
    attempts: list[int] = []

    def backoff(attempt: int, _r: float) -> float:
        attempts.append(attempt)
        return 0.01

    async def emit(_msg: InboundMessage) -> None:
        pass

    api.fail("getUpdates", 500, "Internal Server Error", times=3)
    ad = TelegramAdapter(TOKEN, base_url=api.base_url, backoff=backoff, poll_timeout_s=1, stable_s=10.0)
    await ad.start(emit)
    try:
        await _until(lambda: len(attempts) == 3 and ad.status.lifecycle == "ready"
                     and len(api.calls_of("getUpdates")) >= 5)
        assert ad.status.reconnect_attempts == 0  # the status still shows a live session
        api.fail("getUpdates", 500, "Internal Server Error")
        await _until(lambda: len(attempts) == 4)
        assert attempts == [1, 2, 3, 4]
    finally:
        await ad.stop()


async def test_409_starts_backoff_at_the_conflict_floor(api: FakeBotApi) -> None:
    # Another getUpdates consumer holds the bot: retrying fast only fights it
    # for messages, so a conflict never starts at the first-step delay.
    attempts: list[int] = []

    def backoff(attempt: int, _r: float) -> float:
        attempts.append(attempt)
        return 0.01

    async def emit(_msg: InboundMessage) -> None:
        pass

    api.fail("getUpdates", 409, "Conflict: terminated by other getUpdates request")
    ad = TelegramAdapter(TOKEN, base_url=api.base_url, backoff=backoff, poll_timeout_s=1)
    await ad.start(emit)
    try:
        await _until(lambda: attempts)
        assert attempts[0] == CONFLICT_MIN_ATTEMPT
    finally:
        await ad.stop()


@pytest.mark.parametrize("code", [401, 404])
async def test_auth_failure_blocks_and_stops(api: FakeBotApi, code: int) -> None:
    api.fail("getMe", code, "Unauthorized" if code == 401 else "Not Found")

    async def emit(msg: InboundMessage) -> None:
        pass

    ad = _adapter(api)
    await ad.start(emit)
    await _until(lambda: ad.status.lifecycle == "blocked")
    await asyncio.sleep(0.2)
    assert len(api.calls_of("getMe")) == 1  # no retry before the next token check
    assert ad.status.blocked_at is not None and ad.status.next_auth_check_at is not None
    await ad.stop()


async def test_a_blocked_bot_checks_the_token_again_and_resumes(api: FakeBotApi) -> None:
    # Rejected at start and at the first check; the second check answers.
    api.fail("getMe", 401, "Unauthorized", times=2)
    got: list[InboundMessage] = []

    async def emit(msg: InboundMessage) -> None:
        got.append(msg)

    ad = TelegramAdapter(TOKEN, base_url=api.base_url, backoff=lambda a, r: 0.05, poll_timeout_s=1,
                         auth_recheck_s=0.3)
    await ad.start(emit)
    try:
        await _until(lambda: ad.status.lifecycle == "blocked")
        blocked_at = ad.status.blocked_at
        assert blocked_at is not None and ad.status.recovered_at is None
        assert ad.status.next_auth_check_at is not None and ad.status.next_auth_check_at > blocked_at
        assert "401" in ad.status.last_error and TOKEN not in ad.status.last_error
        await _until(lambda: len(api.calls_of("getMe")) == 2)
        assert ad.status.lifecycle == "blocked" and ad.status.blocked_at == blocked_at
        api.push_message(chat_id=42, text="back")
        await _until(lambda: got)
        assert ad.status.lifecycle == "ready" and ad.status.last_error == ""
        assert ad.status.blocked_at is None and ad.status.next_auth_check_at is None
        assert ad.status.recovered_at is not None and ad.status.recovered_at >= blocked_at
    finally:
        await ad.stop()


async def test_a_token_rejected_mid_session_blocks_then_resumes(api: FakeBotApi) -> None:
    api.fail("getUpdates", 401, "Unauthorized")
    got: list[InboundMessage] = []

    async def emit(msg: InboundMessage) -> None:
        got.append(msg)

    ad = TelegramAdapter(TOKEN, base_url=api.base_url, backoff=lambda a, r: 0.05, poll_timeout_s=1,
                         auth_recheck_s=0.3)
    await ad.start(emit)
    try:
        await _until(lambda: ad.status.lifecycle == "blocked")
        api.push_message(chat_id=42, text="after")
        await _until(lambda: got)
        assert ad.status.lifecycle == "ready" and ad.status.recovered_at is not None
    finally:
        await ad.stop()


async def test_a_network_failure_during_the_token_check_stays_blocked(api: FakeBotApi) -> None:
    api.fail("getMe", 401, "Unauthorized")
    ad = TelegramAdapter(TOKEN, base_url=api.base_url, backoff=lambda a, r: 0.05, poll_timeout_s=1,
                         auth_recheck_s=0.2)
    real_call = ad._call
    checks: list[str] = []

    async def call(method, params=None, timeout=None):
        if method == "getMe" and ad.status.lifecycle == "blocked" and len(checks) < 2:
            checks.append(method)
            raise httpx.ConnectError("network down")
        return await real_call(method, params, timeout)

    ad._call = call  # type: ignore[method-assign]
    await ad.start(_noop)
    try:
        await _until(lambda: len(checks) == 2)
        assert ad.status.lifecycle == "blocked" and "401" in ad.status.last_error
        await _until(lambda: ad.status.lifecycle == "ready")
        assert ad.status.blocked_at is None
    finally:
        await ad.stop()


async def test_429_on_send_honours_retry_after(api: FakeBotApi) -> None:
    api.fail("sendMessage", 429, "Too Many Requests: retry after 1", retry_after=1)
    ad = _adapter(api)
    t0 = time.monotonic()
    ids = await ad.send_text(Location("telegram", "default", "42"), "hi")
    assert time.monotonic() - t0 >= 0.9
    assert len(ids) == 1 and len(api.calls_of("sendMessage")) == 2


async def test_non_429_send_error_is_not_retried(api: FakeBotApi) -> None:
    api.fail("sendMessage", 400, "Bad Request: chat not found")
    ad = _adapter(api)
    with pytest.raises(ChannelSendError):
        await ad.send_text(Location("telegram", "default", "42"), "hi")
    assert len(api.calls_of("sendMessage")) == 1


async def test_send_html_falls_back_to_plain_on_parse_error(api: FakeBotApi) -> None:
    api.fail("sendMessage", 400, "Bad Request: can't parse entities: unexpected end tag")
    ad = _adapter(api)
    await ad.send_text(Location("telegram", "default", "42"), "**bold** <x>")
    first, second = api.calls_of("sendMessage")
    assert first["parse_mode"] == "HTML" and first["text"] == "<b>bold</b> &lt;x&gt;"
    assert "parse_mode" not in second and second["text"] == "**bold** <x>"


async def test_send_text_plain_shows_markup_characters_as_they_are(api: FakeBotApi) -> None:
    ad = _adapter(api)
    await ad.send_text(Location("telegram", "default", "42"), "**bold** _x_ `y` <z>",
                       buttons=[("Go", "nv4:cg:t")], plain=True)
    (sent,) = api.calls_of("sendMessage")
    assert "parse_mode" not in sent and sent["text"] == "**bold** _x_ `y` <z>"
    assert sent["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == "nv4:cg:t"


async def test_long_text_is_chunked_at_4000(api: FakeBotApi) -> None:
    ad = _adapter(api)
    ids = await ad.send_text(Location("telegram", "default", "42"), ("word " * 2000).strip())
    sent = api.calls_of("sendMessage")
    assert len(ids) == len(sent) == 3
    assert all(len(p["text"]) <= 4000 for p in sent)


async def test_topics_create_and_general_topic_omits_thread(api: FakeBotApi) -> None:
    ad = _adapter(api)
    loc = await ad.create_location("-100", "api-refactor")
    assert loc.thread_id == "50" and loc.title == "api-refactor"
    assert api.calls_of("createForumTopic") == [{"chat_id": "-100", "name": "api-refactor"}]
    await ad.send_text(loc, "in topic")
    await ad.send_text(Location("telegram", "default", "-100", "1"), "in general")
    await ad.send_typing(loc)
    topic_send, general_send = api.calls_of("sendMessage")
    assert topic_send["message_thread_id"] == 50
    assert "message_thread_id" not in general_send
    assert api.calls_of("sendChatAction") == [{"chat_id": "-100", "message_thread_id": 50, "action": "typing"}]


async def test_create_topic_without_rights_gives_clear_error(api: FakeBotApi) -> None:
    api.fail("createForumTopic", 400, "Bad Request: not enough rights to create a topic")
    ad = _adapter(api)
    with pytest.raises(ChannelSendError, match="管理主題"):
        await ad.create_location("-100", "x")


async def test_inbound_topic_vs_general_thread_ids(api: FakeBotApi) -> None:
    got: list[InboundMessage] = []

    async def emit(msg: InboundMessage) -> None:
        got.append(msg)

    ad = _adapter(api)
    api.push_message(chat_id=-100, text="topic", chat_type="supergroup", thread_id=50, topic=True, forum=True)
    api.push_message(chat_id=-100, text="general", chat_type="supergroup", forum=True)
    await ad.start(emit)
    try:
        await _until(lambda: len(got) == 2)
    finally:
        await ad.stop()
    assert [(m.thread_id, m.is_direct) for m in got] == [("50", False), ("", False)]
    assert ad.known_locations() == [
        {"chat_id": "-100", "title": "chat-100", "kind": "supergroup", "supports_topics": True}
    ]


async def test_buttons_are_laid_out_in_rows_that_fit_a_phone(api: FakeBotApi) -> None:
    ad = _adapter(api)
    loc = Location("telegram", "default", "42")
    options = [(f"{n}. Option {n}", f"nv1:abcde:{n}") for n in range(1, 10)]
    await ad.send_text(loc, "pick one", buttons=options)
    rows = api.calls_of("sendMessage")[0]["reply_markup"]["inline_keyboard"]
    assert [b["callback_data"] for row in rows for b in row] == [d for _, d in options]  # order kept
    assert len(rows) > 1
    assert all(len(row) <= 3 and sum(len(b["text"]) for b in row) <= 24 for row in rows)
    long = [("1. Yes, and don't ask again for this command", "nv1:abcde:1"), ("2. No", "nv1:abcde:2")]
    await ad.send_text(loc, "approve?", buttons=long)
    rows = api.calls_of("sendMessage")[1]["reply_markup"]["inline_keyboard"]
    assert [[b["text"] for b in row] for row in rows] == [[long[0][0]], [long[1][0]]]  # a long label gets its own row


async def test_edit_buttons_and_callback(api: FakeBotApi) -> None:
    got: list[InboundMessage] = []

    async def emit(msg: InboundMessage) -> None:
        got.append(msg)

    ad = _adapter(api)
    loc = Location("telegram", "default", "42")
    await ad.send_text(loc, "approve?", buttons=[("Yes", "nv1:abcde:y"), ("No", "nv1:abcde:n")])
    markup = api.calls_of("sendMessage")[0]["reply_markup"]
    assert markup["inline_keyboard"][0][1] == {"text": "No", "callback_data": "nv1:abcde:n"}
    await ad.edit_text(loc, "9", "working…")
    assert api.calls_of("editMessageText")[0]["message_id"] == 9
    # No reply_markup: Telegram drops the inline keyboard, as a settled prompt needs.
    assert "reply_markup" not in api.calls_of("editMessageText")[0]

    api.push_callback(chat_id=42, data="nv1:abcde:y")
    await ad.start(emit)
    try:
        await _until(lambda: got)
    finally:
        await ad.stop()
    assert got[0].callback_data == "nv1:abcde:y" and got[0].text == ""
    assert api.calls_of("answerCallbackQuery")


async def test_edit_buttons_replaces_only_the_keyboard(api: FakeBotApi) -> None:
    api.handlers["editMessageReplyMarkup"] = lambda params: True
    ad = _adapter(api)
    await ad.edit_buttons(Location("telegram", "default", "42"), "9",
                          [("✓ 1. Lint", "nv1:abcde:t1"), ("送出", "nv1:abcde:s")])
    call = api.calls_of("editMessageReplyMarkup")[0]
    assert call["message_id"] == 9 and "text" not in call
    flat = [b for row in call["reply_markup"]["inline_keyboard"] for b in row]
    assert flat == [{"text": "✓ 1. Lint", "callback_data": "nv1:abcde:t1"},
                    {"text": "送出", "callback_data": "nv1:abcde:s"}]
    api.fail("editMessageReplyMarkup", 400, "Bad Request: message is not modified")
    await ad.edit_buttons(Location("telegram", "default", "42"), "9", [("送出", "nv1:abcde:s")])


async def test_edit_not_modified_is_ignored(api: FakeBotApi) -> None:
    api.fail("editMessageText", 400, "Bad Request: message is not modified")
    ad = _adapter(api)
    await ad.edit_text(Location("telegram", "default", "42"), "3", "same")


def test_fingerprint_is_sha256_of_token() -> None:
    import hashlib

    ad = TelegramAdapter(TOKEN)
    assert ad.token_fingerprint() == hashlib.sha256(TOKEN.encode()).hexdigest()


async def test_create_adapter_uses_self_hosted_api_base(api: FakeBotApi) -> None:
    from agent_team_backend.channels.telegram import create_adapter

    ad = create_adapter({"api_base": api.base_url + "/"}, {"token": TOKEN})
    me = await ad._call("getMe")
    assert me["username"] == "navide_bot"
    assert api.calls_of("getMe")


def test_create_adapter_defaults_to_public_api() -> None:
    from agent_team_backend.channels.telegram import DEFAULT_BASE_URL, create_adapter

    ad = create_adapter({}, {"token": TOKEN})
    assert ad._base == f"{DEFAULT_BASE_URL}/bot{TOKEN}"


@pytest.mark.parametrize("base", ["file:///etc/passwd", "ftp://example.com", "api.telegram.org", "http://"])
def test_create_adapter_rejects_non_http_api_base(base: str) -> None:
    from agent_team_backend.channels.telegram import create_adapter

    with pytest.raises(ValueError, match="api_base"):
        create_adapter({"api_base": base}, {"token": TOKEN})


async def test_stop_ends_polling_even_if_a_cancel_is_swallowed(api: FakeBotApi, monkeypatch) -> None:
    # anyio's connect_tcp (under httpx) uncancels its host task when a cancel lands
    # while its happy-eyeballs task group winds down: the poll loop carries on.
    ad = _adapter(api)
    real_call = ad._call
    swallowed: list[str] = []
    polling = asyncio.Event()

    async def call(method, params=None, timeout=None):
        if method == "getUpdates" and not swallowed:
            polling.set()
            try:
                await asyncio.sleep(3600)
            except asyncio.CancelledError:
                asyncio.current_task().uncancel()
                swallowed.append(method)
                return []
        return await real_call(method, params, timeout)

    monkeypatch.setattr(ad, "_call", call)

    async def emit(msg: InboundMessage) -> None:
        pass

    await ad.start(emit)
    # Stop only once the poll is parked inside getUpdates, so the cancel always
    # lands where it is swallowed (a fixed sleep raced it on a loaded machine).
    await asyncio.wait_for(polling.wait(), timeout=5)
    started = time.monotonic()
    # Not wait_for: a stop that swallows wait_for's own cancel returns normally.
    done, _ = await asyncio.wait({asyncio.ensure_future(ad.stop())}, timeout=3)
    assert done, "stop() did not return"
    assert time.monotonic() - started < 2
    assert swallowed and ad.status.lifecycle == "stopped"


# --- Managed Bots (Bot API 9.6) ------------------------------------------------


def _collect() -> tuple[list[InboundMessage], object]:
    got: list[InboundMessage] = []

    async def emit(msg: InboundMessage) -> None:
        got.append(msg)

    return got, emit


async def test_messages_and_button_presses_are_delivered_as_before(api: FakeBotApi) -> None:
    """Locks the message and callback_query paths: exactly these inbound values, in order."""
    got, emit = _collect()
    api.push_message(chat_id=42, text="hello", sender_id=7, username="alice")
    api.push_callback(chat_id=42, data="nv1:abcde:y", sender_id=7)
    api.push_message(chat_id=42, text="", sender_id=7)  # no text: skipped
    ad = _adapter(api)
    await ad.start(emit)
    try:
        await _until(lambda: len(got) >= 2)
        await _until(lambda: api.calls_of("answerCallbackQuery"))
    finally:
        await ad.stop()
    msg, cb = got
    assert (msg.platform, msg.account, msg.chat_id, msg.thread_id, msg.sender_id, msg.sender_name,
            msg.text, msg.message_id, msg.is_direct, msg.callback_data, msg.reply_to_id) == (
        "telegram", "default", "42", "", "7", "alice", "hello", "42:1", True, "", "")
    assert (cb.chat_id, cb.sender_id, cb.text, cb.callback_data, cb.message_id.startswith("cb:q")) == (
        "42", "7", "", "nv1:abcde:y", True)
    assert len(got) == 2


async def test_polling_asks_for_managed_bot_updates_too(api: FakeBotApi) -> None:
    got, emit = _collect()
    ad = _adapter(api)
    await ad.start(emit)
    try:
        await _until(lambda: api.calls_of("getUpdates"))
    finally:
        await ad.stop()
    assert api.calls_of("getUpdates")[0]["allowed_updates"] == ["message", "callback_query", "managed_bot"]


@pytest.mark.parametrize("flag, expected", [(True, True), (False, False), (None, False)])
async def test_get_me_says_whether_the_bot_can_manage_bots(flag, expected) -> None:
    with FakeBotApi(TOKEN, can_manage_bots=flag) as fake:
        got, emit = _collect()
        ad = _adapter(fake)
        await ad.start(emit)
        try:
            await _until(lambda: ad.status.lifecycle == "ready")
        finally:
            await ad.stop()
    assert ad.status.can_manage_bots is expected
    assert dataclasses.asdict(ad.status)["can_manage_bots"] is expected


async def test_can_manage_bots_is_kept_while_recovering() -> None:
    # Settings → Channels keeps Telegram's "Create a New Bot" (disabled) through a
    # reconnect, which relies on the last getMe answer staying in the status.
    with FakeBotApi(TOKEN, can_manage_bots=True) as fake:
        got, emit = _collect()
        ad = TelegramAdapter(TOKEN, base_url=fake.base_url, backoff=lambda a, r: 0.5, poll_timeout_s=1)
        await ad.start(emit)
        try:
            await _until(lambda: ad.status.lifecycle == "ready")
            fake.fail("getUpdates", 502, "Bad Gateway", times=1)
            await _until(lambda: ad.status.lifecycle == "recovering")
            assert ad.status.connected is False
            assert dataclasses.asdict(ad.status)["can_manage_bots"] is True
        finally:
            await ad.stop()


async def test_a_managed_bot_update_goes_to_the_handler_and_not_to_chats(api: FakeBotApi) -> None:
    got, emit = _collect()
    handled: list[dict] = []

    async def on_managed_bot(update: dict) -> None:
        handled.append(update)

    ad = _adapter(api)
    ad.on_managed_bot = on_managed_bot
    api.push_managed_bot(creator_id=7, bot_id=999, bot_username="made_bot")
    api.push_message(chat_id=42, text="after")
    await ad.start(emit)
    try:
        await _until(lambda: handled and got)
    finally:
        await ad.stop()
    assert handled == [{
        "user": {"id": 7, "is_bot": False, "first_name": "neil"},
        "bot": {"id": 999, "is_bot": True, "first_name": "Navide bot", "username": "made_bot"},
    }]
    assert [m.text for m in got] == ["after"]


async def test_a_managed_bot_update_without_a_handler_is_skipped(api: FakeBotApi) -> None:
    got, emit = _collect()
    offsets = MemOffsets()
    ad = _adapter(api, offsets)
    uid = api.push_managed_bot(creator_id=7, bot_id=999)
    api.push_message(chat_id=42, text="after")
    await ad.start(emit)
    try:
        await _until(lambda: got)
    finally:
        await ad.stop()
    assert [m.text for m in got] == ["after"]
    assert offsets.rows[("telegram", "default")][1] > uid


async def test_managed_bot_token_asks_for_the_new_bots_user_id(api: FakeBotApi) -> None:
    api.handlers["getManagedBotToken"] = lambda params: f"{params['user_id']}:NEWSECRET"
    ad = _adapter(api)
    assert await ad.managed_bot_token(999) == "999:NEWSECRET"
    assert api.calls_of("getManagedBotToken") == [{"user_id": 999}]
    api.fail("getManagedBotToken", 400, "Bad Request: bot not found")
    with pytest.raises(Exception, match="bot not found"):
        await ad.managed_bot_token(1000)


async def test_menu_sends_and_edits_several_button_rows(api: FakeBotApi) -> None:
    ad = _adapter(api)
    loc = Location("telegram", "default", "42", "50")
    rows = [[("💬 A", "nv2:p:aaaaaaaa"), ("💬 B", "nv2:p:bbbbbbbb")], [("Next ▶", "nv2:g:cccccccc")]]
    message_id = await ad.send_menu(loc, "menu", rows)
    sent = api.calls_of("sendMessage")[0]
    assert sent["message_thread_id"] == 50 and message_id.isdigit()
    assert sent["reply_markup"]["inline_keyboard"] == [
        [{"text": "💬 A", "callback_data": "nv2:p:aaaaaaaa"}, {"text": "💬 B", "callback_data": "nv2:p:bbbbbbbb"}],
        [{"text": "Next ▶", "callback_data": "nv2:g:cccccccc"}],
    ]
    await ad.edit_menu(loc, "9", "page 2", rows[1:])
    edit = api.calls_of("editMessageText")[0]
    assert edit["message_id"] == 9
    assert edit["reply_markup"]["inline_keyboard"] == [[{"text": "Next ▶", "callback_data": "nv2:g:cccccccc"}]]


async def _one_session(api: FakeBotApi) -> None:
    ad = _adapter(api)

    async def emit(msg: InboundMessage) -> None:
        pass

    await ad.start(emit)
    try:
        await _until(lambda: api.calls_of("getUpdates"))
    finally:
        await ad.stop()


async def test_the_command_menu_is_added_to_an_empty_list(api: FakeBotApi) -> None:
    api.handlers["getMyCommands"] = lambda params: []
    await _one_session(api)
    calls = api.calls_of("setMyCommands")
    assert len(calls) == 1
    assert [c["command"] for c in calls[0]["commands"]] == ["pending", "sync", "prompts", "skills", "mcp", "status", "stop", "cancel", "resume", "model", "account", "cli", "verbosity", "diff", "shipped", "update", "restart_tools", "reconnect"]


async def test_existing_commands_are_preserved(api: FakeBotApi) -> None:
    mine = [{"command": "deploy", "description": "my own"}, {"command": "status", "description": "my status"}]
    api.handlers["getMyCommands"] = lambda params: [dict(c) for c in mine]
    await _one_session(api)
    commands = api.calls_of("setMyCommands")[0]["commands"]
    # The user's commands first, unchanged and in order; "status" was theirs already.
    assert commands[:2] == mine
    assert [c["command"] for c in commands[2:]] == ["pending", "sync", "prompts", "skills", "mcp", "stop", "cancel", "resume", "model", "account", "cli", "verbosity", "diff", "shipped", "update", "restart_tools", "reconnect"]


async def test_a_complete_command_list_is_not_written(api: FakeBotApi) -> None:
    from agent_team_backend.channels.telegram import BOT_COMMANDS

    api.handlers["getMyCommands"] = lambda params: [dict(c) for c in BOT_COMMANDS]
    await _one_session(api)
    assert api.calls_of("setMyCommands") == []


async def test_an_unreadable_command_list_is_not_written(api: FakeBotApi) -> None:
    api.fail("getMyCommands", 400, "Bad Request: something")
    await _one_session(api)
    assert api.calls_of("setMyCommands") == []


async def test_our_command_with_an_old_description_is_updated_in_place(api: FakeBotApi) -> None:
    from agent_team_backend.channels.telegram import BOT_COMMANDS

    # A bot registered in another language: /pending still says it in English.
    old = [{"command": "deploy", "description": "my own"},
           *[dict(c, description="List panes waiting for confirmation") if c["command"] == "pending" else dict(c)
             for c in BOT_COMMANDS]]
    api.handlers["getMyCommands"] = lambda params: [dict(c) for c in old]
    await _one_session(api)
    commands = api.calls_of("setMyCommands")[0]["commands"]
    assert [c["command"] for c in commands] == [c["command"] for c in old]
    assert commands[0] == {"command": "deploy", "description": "my own"}
    assert next(c for c in commands if c["command"] == "pending")["description"] == "列出等待確認的分格"


@pytest.mark.parametrize("description", ["快速選單", "Prompt 與技能選單", "Prompts and skills menu", "プロンプトとスキルのメニュー"])
async def test_our_retired_menu_command_is_removed(api: FakeBotApi, description: str) -> None:
    from agent_team_backend.channels.telegram import BOT_COMMANDS

    # A bot registered by an earlier build still lists /menu, worded by Navide.
    mine = [{"command": "deploy", "description": "my own"}, {"command": "menu", "description": description}]
    api.handlers["getMyCommands"] = lambda params: [dict(c) for c in mine]
    await _one_session(api)
    commands = api.calls_of("setMyCommands")[0]["commands"]
    assert commands == [mine[0], *BOT_COMMANDS]


async def test_a_list_missing_nothing_but_holding_our_menu_is_rewritten_without_it(api: FakeBotApi) -> None:
    from agent_team_backend.channels.telegram import BOT_COMMANDS

    old = [*[dict(c) for c in BOT_COMMANDS[:1]], {"command": "menu", "description": "Prompt 與技能選單"},
           *[dict(c) for c in BOT_COMMANDS[1:]]]
    api.handlers["getMyCommands"] = lambda params: [dict(c) for c in old]
    await _one_session(api)
    assert api.calls_of("setMyCommands")[0]["commands"] == BOT_COMMANDS


async def test_a_users_own_command_sharing_our_name_is_left_alone(api: FakeBotApi) -> None:
    mine = [{"command": "menu", "description": "today's lunch"}]
    api.handlers["getMyCommands"] = lambda params: [dict(c) for c in mine]
    await _one_session(api)
    commands = api.calls_of("setMyCommands")[0]["commands"]
    assert commands[0] == mine[0]
    assert [c["command"] for c in commands].count("menu") == 1


async def test_commands_are_described_in_the_navide_language(api: FakeBotApi) -> None:
    api.handlers["getMyCommands"] = lambda params: []
    ad = _adapter(api)
    ad.command_language = lambda: "en-US"

    async def emit(msg: InboundMessage) -> None:
        pass

    await ad.start(emit)
    try:
        await _until(lambda: api.calls_of("getUpdates"))
    finally:
        await ad.stop()
    commands = api.calls_of("setMyCommands")[0]["commands"]
    assert next(c for c in commands if c["command"] == "prompts")["description"] == "Prompt list"


async def test_a_language_change_rewrites_our_descriptions_only(api: FakeBotApi) -> None:
    from agent_team_backend.channels.telegram import bot_commands

    current = [{"command": "deploy", "description": "my own"}, *bot_commands("zh-TW")]
    api.handlers["getMyCommands"] = lambda params: [dict(c) for c in current]
    ad = _adapter(api)
    ad.command_language = lambda: "ja-JP"

    async def emit(msg: InboundMessage) -> None:
        pass

    await ad.start(emit)
    try:
        await _until(lambda: api.calls_of("getUpdates"))
    finally:
        await ad.stop()
    commands = api.calls_of("setMyCommands")[0]["commands"]
    assert commands == [{"command": "deploy", "description": "my own"}, *bot_commands("ja-JP")]


async def test_an_unreadable_language_still_writes_the_default_wording(api: FakeBotApi) -> None:
    from agent_team_backend.channels.telegram import BOT_COMMANDS

    def broken() -> str:
        raise OSError("settings unreadable")

    api.handlers["getMyCommands"] = lambda params: []
    ad = _adapter(api)
    ad.command_language = broken

    async def emit(msg: InboundMessage) -> None:
        pass

    await ad.start(emit)
    try:
        await _until(lambda: api.calls_of("getUpdates"))
    finally:
        await ad.stop()
    assert api.calls_of("setMyCommands")[0]["commands"] == BOT_COMMANDS


async def test_refreshing_the_commands_rewrites_them_in_the_new_language(api: FakeBotApi) -> None:
    from agent_team_backend.channels.telegram import bot_commands

    menu: list[dict] = []

    def set_commands(params: dict) -> bool:
        menu[:] = [dict(c) for c in params["commands"]]
        return True

    api.handlers["getMyCommands"] = lambda params: [dict(c) for c in menu]
    api.handlers["setMyCommands"] = set_commands
    lang = ["zh-TW"]
    ad = _adapter(api)
    ad.command_language = lambda: lang[0]

    async def emit(msg: InboundMessage) -> None:
        pass

    await ad.start(emit)
    try:
        await _until(lambda: api.calls_of("getUpdates"))
        assert menu == bot_commands("zh-TW")
        lang[0] = "en-US"
        await ad.refresh_commands()
        assert menu == bot_commands("en-US")
    finally:
        await ad.stop()


async def test_refreshing_the_commands_before_connecting_writes_nothing(api: FakeBotApi) -> None:
    ad = _adapter(api)
    ad.command_language = lambda: "en-US"
    await ad.refresh_commands()
    assert api.calls_of("getMyCommands") == [] and api.calls_of("setMyCommands") == []


async def test_every_language_describes_every_command() -> None:
    from agent_team_backend.channels.telegram import BOT_COMMANDS, bot_commands
    from agent_team_backend.prompt_skills import LANGUAGES

    names = [c["command"] for c in BOT_COMMANDS]
    for lang in LANGUAGES:
        commands = bot_commands(lang)
        assert [c["command"] for c in commands] == names
        assert all(0 < len(c["description"]) <= 256 for c in commands)
    assert bot_commands("xx") == bot_commands("zh-TW")


async def test_a_failed_command_menu_does_not_stop_the_bot(api: FakeBotApi) -> None:
    api.handlers["getMyCommands"] = lambda params: []
    api.fail("setMyCommands", 400, "Bad Request: something")
    got: list[InboundMessage] = []

    async def emit(msg: InboundMessage) -> None:
        got.append(msg)

    api.push_message(chat_id=42, text="hello")
    ad = _adapter(api)
    await ad.start(emit)
    try:
        await _until(lambda: got)
    finally:
        await ad.stop()
    assert got[0].text == "hello"


async def test_send_text_replies_to_a_message_on_its_first_chunk(api: FakeBotApi) -> None:
    ad = _adapter(api)
    await ad.send_text(Location("telegram", "default", "42"), ("word " * 2000).strip(), reply_to="9")
    sends = api.calls_of("sendMessage")
    assert len(sends) > 1
    assert sends[0]["reply_parameters"] == {"message_id": 9, "allow_sending_without_reply": True}
    assert all("reply_parameters" not in s for s in sends[1:])
    await ad.send_text(Location("telegram", "default", "42"), "plain")
    assert "reply_parameters" not in api.calls_of("sendMessage")[-1]
    assert ad.capabilities.reply_to


async def test_update_id_gap_reports_updates_another_consumer_took(api: FakeBotApi, caplog) -> None:
    offsets = MemOffsets()
    got: list[InboundMessage] = []
    missed: list[int] = []

    async def emit(msg: InboundMessage) -> None:
        got.append(msg)

    async def on_missed(count: int) -> None:
        missed.append(count)

    ad = _adapter(api, offsets)
    ad.on_missed_updates = on_missed
    api.push_message(chat_id=42, text="first")
    caplog.set_level("INFO", logger="agent_team_backend.channels.telegram")
    await ad.start(emit)
    try:
        await _until(lambda: len(got) == 1)
        with api.lock:
            api._next_update_id += 2  # confirmed by someone else holding the same token
        api.push_message(chat_id=42, text="second secret text")
        await _until(lambda: len(got) == 2)
        assert missed == [2]
        assert "2 update(s) never reached Navide" in caplog.text
    finally:
        await ad.stop()
    # Each update is logged by kind, a hash of its chat and its message id: never text or chat id.
    assert "telegram[default]: update 100 message chat=" in caplog.text
    assert "second secret text" not in caplog.text and "chat=42" not in caplog.text


async def test_sequential_updates_report_no_gap(api: FakeBotApi) -> None:
    offsets = MemOffsets()
    got: list[InboundMessage] = []
    missed: list[int] = []

    async def emit(msg: InboundMessage) -> None:
        got.append(msg)

    async def on_missed(count: int) -> None:
        missed.append(count)

    ad = _adapter(api, offsets)
    ad.on_missed_updates = on_missed
    api.push_message(chat_id=42, text="a")
    await ad.start(emit)
    try:
        await _until(lambda: len(got) == 1)
        api.push_message(chat_id=42, text="b")
        api.push_message(chat_id=42, text="c")
        await _until(lambda: len(got) == 3)
    finally:
        await ad.stop()
    assert missed == []


async def _gap(api: FakeBotApi, got: list[InboundMessage], skip: int, text: str) -> None:
    n = len(got)
    with api.lock:
        api._next_update_id += skip
    api.push_message(chat_id=42, text=text)
    await _until(lambda: len(got) == n + 1)


async def test_a_gap_after_a_week_without_updates_is_logged_but_not_told(api: FakeBotApi, caplog) -> None:
    got: list[InboundMessage] = []
    missed: list[int] = []

    async def emit(msg: InboundMessage) -> None:
        got.append(msg)

    async def on_missed(count: int) -> None:
        missed.append(count)

    ad = _adapter(api, MemOffsets())
    ad.on_missed_updates = on_missed
    api.push_message(chat_id=42, text="first")
    await ad.start(emit)
    try:
        await _until(lambda: len(got) == 1)
        ad._last_update_at = time.time() - 8 * 86400  # Telegram picks the next id at random now
        await _gap(api, got, 5, "after a quiet week")
    finally:
        await ad.stop()
    assert missed == []
    assert ad.status.missed_updates == 5 and ad.status.last_missed_at is not None
    assert "5 update(s) never reached Navide" in caplog.text


async def test_a_second_gap_within_an_hour_is_not_told_again(api: FakeBotApi) -> None:
    got: list[InboundMessage] = []
    missed: list[int] = []

    async def emit(msg: InboundMessage) -> None:
        got.append(msg)

    async def on_missed(count: int) -> None:
        missed.append(count)

    ad = _adapter(api, MemOffsets())
    ad.on_missed_updates = on_missed
    api.push_message(chat_id=42, text="first")
    await ad.start(emit)
    try:
        await _until(lambda: len(got) == 1)
        await _gap(api, got, 2, "gap one")
        await _gap(api, got, 3, "gap two")
    finally:
        await ad.stop()
    assert missed == [2]
    assert ad.status.missed_updates == 5


async def test_contact_location_venue_and_sticker_go_in_as_text(api: FakeBotApi) -> None:
    got, emit = _collect()
    phone = "+886" + "900000000"  # built at run time: no real-looking number in the source
    api.push_message(chat_id=42, text="", extra={"contact": {"first_name": "Ada", "last_name": "Lu",
                                                             "phone_number": phone}})
    api.push_message(chat_id=42, text="", extra={"location": {"latitude": 25.03, "longitude": 121.56}})
    api.push_message(chat_id=42, text="", extra={
        "venue": {"title": "Cafe", "address": "1 Road", "location": {"latitude": 1.5, "longitude": 2.5}},
        "location": {"latitude": 1.5, "longitude": 2.5}})
    api.push_message(chat_id=42, text="", extra={"sticker": {"emoji": "👍", "file_id": "s1"}})
    ad = _adapter(api)
    await ad.start(emit)
    try:
        await _until(lambda: len(got) >= 4)
    finally:
        await ad.stop()
    assert [m.text for m in got] == [
        f"[Contact] Ada Lu {phone}", "[Location] 25.03, 121.56", "[Venue] Cafe 1 Road (1.5, 2.5)", "[Sticker] 👍"]
    assert all(m.unsupported_kind == "" and m.attachments == [] for m in got)


def _rich_blocks() -> list[dict]:
    """What a 2026 client sends for a message with a heading, a list and a table: no ``text``."""
    long_line = "長訊息內容" * 400  # 2000 characters, past what a single-line check would notice
    return [
        {"type": "heading", "size": 2, "text": [{"type": "bold", "text": "計畫"}, " A"]},
        {"type": "paragraph", "text": ["see ", {"type": "url", "text": "the docs", "url": "https://example.test"},
                                       " ", {"type": "custom_emoji", "custom_emoji_id": "1",
                                             "alternative_text": "👍"}]},
        {"type": "list", "items": [
            {"label": "1.", "blocks": [{"type": "paragraph", "text": "first"}]},
            {"label": "2.", "blocks": [{"type": "paragraph", "text": "second"},
                                       {"type": "list", "items": [
                                           {"label": "•", "blocks": [{"type": "paragraph", "text": "nested"}]}]}]},
        ]},
        {"type": "divider"},
        {"type": "table", "cells": [
            [{"text": "k", "is_header": True, "align": "left", "valign": "top"},
             {"text": "v", "is_header": True, "align": "left", "valign": "top"}],
            [{"text": "a", "align": "left", "valign": "top"}, {"align": "left", "valign": "top"}],
        ]},
        {"type": "blockquote", "blocks": [{"type": "paragraph", "text": "quoted"}], "credit": "someone"},
        {"type": "expandable_blockquote", "text": "old shape"},
        {"type": "pre", "language": "py", "text": "print(1)\nprint(2)"},
        {"type": "details", "summary": "more", "blocks": [{"type": "paragraph", "text": long_line}]},
        {"type": "photo", "photo": [{"file_id": "p1"}], "caption": {"text": "a photo", "credit": "me"}},
        {"type": "mathematical_expression", "expression": "x^2"},
        {"type": "some_future_block", "text": "future"},
    ]


async def test_a_rich_message_goes_in_as_its_text(api: FakeBotApi) -> None:
    got, emit = _collect()
    api.push_message(chat_id=42, text="", extra={"rich_message": {"blocks": _rich_blocks()}})
    ad = _adapter(api)
    await ad.start(emit)
    try:
        await _until(lambda: len(got) >= 1)
    finally:
        await ad.stop()
    (msg,) = got
    assert msg.unsupported_kind == ""
    assert msg.text == "\n".join([
        "## 計畫 A",
        "see the docs (https://example.test) 👍",
        "1. first",
        "2. second",
        "  • nested",
        "---",
        "k | v",
        "a | ",
        "> quoted",
        "> — someone",
        "> old shape",
        "```py\nprint(1)\nprint(2)\n```",
        "more",
        "長訊息內容" * 400,
        "a photo — me",
        "x^2",
        "future",
    ])


async def test_a_rich_message_with_no_text_is_told_not_dropped(api: FakeBotApi) -> None:
    got, emit = _collect()
    api.push_message(chat_id=42, text="", extra={"rich_message": {"blocks": [
        {"type": "map", "location": {"latitude": 1.5, "longitude": 2.5}, "zoom": 3, "width": 1, "height": 1}]}})
    ad = _adapter(api)
    await ad.start(emit)
    try:
        await _until(lambda: len(got) >= 1)
    finally:
        await ad.stop()
    assert [(m.text, m.unsupported_kind) for m in got] == [("", "rich_message")]


def test_a_reply_to_a_rich_message_quotes_its_text() -> None:
    from agent_team_backend.channels.telegram import _reply_quote

    msg = {"message_id": 9, "reply_to_message": {
        "message_id": 8, "from": {"id": 7, "first_name": "Ada"},
        "rich_message": {"blocks": [{"type": "paragraph", "text": "the plan"}]}}}
    assert _reply_quote(msg, "1") == ("the plan", "Ada", "7", False)


async def test_an_unsupported_kind_is_emitted_to_be_told_and_logged_by_field_name(api: FakeBotApi, caplog) -> None:
    got, emit = _collect()
    api.push_message(chat_id=42, text="", extra={"poll": {"question": "secret question?"}})
    api.push_message(chat_id=42, text="", extra={"pinned_message": {"message_id": 1}})  # service: dropped
    api.push_message(chat_id=42, text="from a bot", is_bot=True)  # dropped
    api.push_message(chat_id=42, text="after")
    ad = _adapter(api)
    caplog.set_level("INFO", logger="agent_team_backend.channels.telegram")
    await ad.start(emit)
    try:
        await _until(lambda: len(got) >= 2)
    finally:
        await ad.stop()
    assert [(m.text, m.unsupported_kind) for m in got] == [("", "poll"), ("after", "")]
    log_text = caplog.text
    assert "dropped: unsupported content (fields: chat,date,from,message_id,poll,text); the chat is told" in log_text
    assert "(fields: chat,date,from,message_id,pinned_message,text)\n" in log_text  # not told
    assert "dropped: sent by a bot" in log_text
    assert "secret question" not in log_text


# --- the first connection: getMe is short, retried once on a network failure, and the ---
# --- outcome says whether Telegram answered at all (quick add's "network" vs "rejected") ---

def test_a_network_error_without_a_message_is_named_by_its_kind() -> None:
    assert telegram_mod._describe_failure(httpx.ConnectTimeout("")) == "ConnectTimeout"
    assert telegram_mod._describe_failure(httpx.ConnectError("refused")) == "ConnectError: refused"


class _FlakyNetwork(httpx.AsyncBaseTransport):
    """The first ``failures`` requests fail like ``exc`` before reaching Telegram (a dead
    IPv6 route, a refused connection); later ones go to the fake Bot API."""

    def __init__(self, exc: type[httpx.TransportError], failures: int = 1) -> None:
        self._inner = httpx.AsyncHTTPTransport()
        self._exc = exc
        self.failures = failures

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if self.failures > 0:
            self.failures -= 1
            raise self._exc("[Errno 65] No route to host", request=request)
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()


async def _noop(msg: InboundMessage) -> None:
    pass


def _slow_start(api: FakeBotApi, network: httpx.AsyncBaseTransport | None = None) -> TelegramAdapter:
    # A long backoff: anything that recovers within the test did so by the immediate retry.
    ad = TelegramAdapter(TOKEN, base_url=api.base_url, backoff=lambda a, r: 60.0, poll_timeout_s=1)
    ad._transport = network
    return ad


async def test_get_me_is_retried_at_once_after_a_network_failure(api: FakeBotApi) -> None:
    ad = _slow_start(api, _FlakyNetwork(httpx.ConnectError))
    await ad.start(_noop)
    try:
        await _until(lambda: ad.status.identity == "@navide_bot", timeout=3.0)
        assert not ad.unreachable
    finally:
        await ad.stop()


async def test_a_get_me_that_hangs_gives_up_on_its_own_timeout_and_retries(api: FakeBotApi, monkeypatch) -> None:
    # The first getMe never answers (a stalled first connection): it must not wait out the
    # long poll's 45 s read timeout, but end on getMe's own and try again at once.
    monkeypatch.setattr(telegram_mod, "GET_ME_TIMEOUT", httpx.Timeout(10.0, read=0.3))
    release = threading.Event()
    answered = {"n": 0}

    def get_me(params):
        answered["n"] += 1
        if answered["n"] == 1:
            release.wait(20)
        return {"id": 12345, "is_bot": True, "first_name": "Navide", "username": "navide_bot"}

    api.handlers["getMe"] = get_me
    ad = _slow_start(api)
    await ad.start(_noop)
    try:
        await _until(lambda: ad.status.identity == "@navide_bot", timeout=3.0)
    finally:
        release.set()
        await ad.stop()


async def test_get_me_failing_twice_marks_telegram_unreachable(api: FakeBotApi) -> None:
    ad = _slow_start(api, _FlakyNetwork(httpx.ConnectTimeout, failures=2))
    await ad.start(_noop)
    try:
        await _until(lambda: ad.status.lifecycle == "recovering", timeout=3.0)
        assert ad.unreachable and ad.status.identity == ""
        assert "ConnectTimeout" in ad.status.last_error and TOKEN not in ad.status.last_error
        assert api.calls_of("getMe") == []
    finally:
        await ad.stop()


async def test_a_rejected_token_is_an_answer_not_a_network_failure(api: FakeBotApi) -> None:
    api.fail("getMe", 401, "Unauthorized")
    ad = _slow_start(api)
    await ad.start(_noop)
    try:
        await _until(lambda: ad.status.lifecycle == "blocked")
        assert not ad.unreachable and "401" in ad.status.last_error
    finally:
        await ad.stop()


async def test_the_first_poll_answers_at_once_and_says_whether_another_program_holds_the_bot(api: FakeBotApi) -> None:
    api.fail("getUpdates", 409, "Conflict: terminated by other getUpdates request")
    ad = TelegramAdapter(TOKEN, base_url=api.base_url, backoff=lambda a, r: 0.3, poll_timeout_s=1)
    await ad.start(_noop)
    try:
        await _until(lambda: ad.conflict)
        assert ad.polled and ad.status.identity == "@navide_bot"
        await _until(lambda: not ad.conflict and len(api.calls_of("getUpdates")) >= 3)
        polls = api.calls_of("getUpdates")
        assert polls[0]["timeout"] == 0 and polls[1]["timeout"] == 0  # each session's first poll
        assert polls[2]["timeout"] == 1
    finally:
        await ad.stop()


async def test_a_free_bot_is_polled_without_a_conflict(api: FakeBotApi) -> None:
    ad = _slow_start(api)
    await ad.start(_noop)
    try:
        await _until(lambda: ad.polled)
        assert not ad.conflict
    finally:
        await ad.stop()


async def test_the_system_proxy_is_used(api: FakeBotApi, monkeypatch) -> None:
    # Telegram reachable only through a proxy (a company network): HTTPS_PROXY / HTTP_PROXY,
    # or the macOS / Windows proxy settings httpx reads through urllib.request.getproxies().
    for name in ("NO_PROXY", "no_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HTTP_PROXY", api.base_url)
    monkeypatch.setenv("http_proxy", api.base_url)
    ad = TelegramAdapter(TOKEN, base_url="http://api.telegram.invalid", backoff=lambda a, r: 60.0, poll_timeout_s=1)
    await ad.start(_noop)
    try:
        await _until(lambda: ad.status.identity == "@navide_bot", timeout=3.0)
    finally:
        await ad.stop()
    assert "api.telegram.invalid" in api.hosts


class _CrashBeforeOffset(ChannelStore):
    """The process dies after an update was handled, before its offset is written."""

    def set_offset(self, platform: str, account: str, bot_id: str, offset: int) -> None:
        raise RuntimeError("crashed before the offset write")


async def test_update_handled_before_a_crash_is_not_delivered_again_after_restart(
        api: FakeBotApi, tmp_path) -> None:
    got, emit = _collect()
    uid = api.push_message(chat_id=42, text="once")
    update = dict(api.updates[0])
    crashing = _CrashBeforeOffset(Database(tmp_path / "n.db"))
    ad = _adapter(api, crashing)
    await ad.start(emit)
    try:
        await _until(lambda: got and crashing.update_seen("telegram", "default", "12345", uid))
    finally:
        await ad.stop()
    # The offset never reached the DB: Telegram hands the same update to the next run.
    with api.lock:
        api.updates = [update]
    store = ChannelStore(Database(tmp_path / "n.db"))
    assert store.get_offset("telegram", "default", "12345") is None
    ad2 = _adapter(api, store)
    await ad2.start(emit)
    try:
        await _until(lambda: store.get_offset("telegram", "default", "12345") == uid + 1)
    finally:
        await ad2.stop()
    assert [m.text for m in got] == ["once"]


async def test_updates_with_other_ids_are_delivered_as_before(api: FakeBotApi, tmp_path) -> None:
    got, emit = _collect()
    store = ChannelStore(Database(tmp_path / "n.db"))
    first = api.push_message(chat_id=42, text="a")
    store.mark_update_seen("telegram", "default", "12345", first - 1)
    store.mark_update_seen("telegram", "default", "99999", first)  # another bot's update with the same id
    api.push_message(chat_id=42, text="b")
    ad = _adapter(api, store)
    await ad.start(emit)
    try:
        await _until(lambda: len(got) == 2)
    finally:
        await ad.stop()
    assert [m.text for m in got] == ["a", "b"]


def test_seen_updates_are_kept_for_a_day_only(tmp_path, monkeypatch) -> None:
    store = ChannelStore(Database(tmp_path / "n.db"))
    now = time.time()
    monkeypatch.setattr(store_mod.time, "time", lambda: now - store_mod.SEEN_UPDATE_TTL_S - 1)
    store.mark_update_seen("telegram", "default", "12345", 1)
    monkeypatch.setattr(store_mod.time, "time", lambda: now)
    store.mark_update_seen("telegram", "default", "12345", 2)
    assert not store.update_seen("telegram", "default", "12345", 1)
    assert store.update_seen("telegram", "default", "12345", 2)
