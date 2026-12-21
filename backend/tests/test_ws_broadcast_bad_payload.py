"""One event that cannot be sent must not cut a live window off from broadcasts.

Observed 2026-12-21 (backend.log): a message to one pane carried a lone
surrogate ('\\udce3', half of a CJK character cut at a byte boundary). Encoding
it as UTF-8 raised inside every window's send; the broadcast's catch-all then
removed each of those live sessions from _SESSIONS. Their sockets stayed open,
so nothing reconnected them, and every later broadcast (agent_msg.deliver
included) skipped them: chat and cli_send messages sat "queued" until a window
reload or a backend restart. Three times in one evening (18:58, 20:16, 22:54).
"""

from __future__ import annotations

import json

from agent_team_backend import app as app_module

# NOTE: reference app_module attributes at call time (see test_ws_dead_session).


class Utf8Socket:
    """Fake websocket that encodes like the real one: JSON text out as UTF-8,
    so a lone surrogate fails before anything is written."""

    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send_json(self, data: dict) -> None:
        text = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
        text.encode("utf-8")
        self.sent.append(json.loads(text))


class FlakySocket(Utf8Socket):
    """Fails one send with an error that is not a disconnect, then works."""

    def __init__(self) -> None:
        super().__init__()
        self.fail_next = True

    async def send_json(self, data: dict) -> None:
        if self.fail_next:
            self.fail_next = False
            raise ValueError("unexpected")
        await super().send_json(data)


BAD = {"type": "agent_msg.deliver", "payload": {"content": "部署\udce3完成"}}


async def test_lone_surrogate_is_sent_replaced_and_the_session_stays() -> None:
    sock = Utf8Socket()
    session = app_module.Session(sock)  # type: ignore[arg-type]
    app_module._SESSIONS.add(session)
    try:
        await session.send_json(BAD)
        assert sock.sent == [{"type": "agent_msg.deliver", "payload": {"content": "部署�完成"}}]
        assert session.dead is False
        assert session in app_module._SESSIONS
    finally:
        app_module._SESSIONS.discard(session)


async def test_broadcast_after_a_bad_event_still_reaches_the_window() -> None:
    sock = Utf8Socket()
    session = app_module.Session(sock)  # type: ignore[arg-type]
    app_module._SESSIONS.add(session)
    try:
        await app_module.broadcast(BAD)
        await app_module.broadcast({"type": "agent_msg.deliver", "payload": {"content": "next"}})
        assert session in app_module._SESSIONS
        assert sock.sent[-1] == {"type": "agent_msg.deliver", "payload": {"content": "next"}}
    finally:
        app_module._SESSIONS.discard(session)


async def test_an_unexpected_send_error_does_not_drop_a_live_window() -> None:
    sock = FlakySocket()
    session = app_module.Session(sock)  # type: ignore[arg-type]
    app_module._SESSIONS.add(session)
    try:
        await app_module.broadcast({"type": "first"})
        await app_module.broadcast({"type": "second"})
        assert session in app_module._SESSIONS
        assert sock.sent == [{"type": "second"}]
    finally:
        app_module._SESSIONS.discard(session)


async def test_a_live_window_missing_from_the_broadcast_set_is_added_back() -> None:
    """Whatever left a live connection out of _SESSIONS, its next message puts
    it back, so it does not miss broadcasts for the rest of its life."""
    sock = Utf8Socket()
    session = app_module.Session(sock)  # type: ignore[arg-type]
    try:
        await app_module.handle_message(session, {"id": "1", "type": "no.such.type"})
        assert session in app_module._SESSIONS
        await app_module.broadcast({"type": "after"})
        assert sock.sent[-1] == {"type": "after"}
    finally:
        app_module._SESSIONS.discard(session)


async def test_a_dead_session_is_not_added_back() -> None:
    sock = Utf8Socket()
    session = app_module.Session(sock)  # type: ignore[arg-type]
    session.dead = True
    await app_module.handle_message(session, {"id": "1", "type": "no.such.type"})
    assert session not in app_module._SESSIONS


async def test_unicast_any_error_keeps_a_live_window() -> None:
    sock = FlakySocket()
    session = app_module.Session(sock)  # type: ignore[arg-type]
    session.ui_bus_ready = True
    app_module._SESSIONS.add(session)
    try:
        assert await app_module.unicast_any({"type": "first"}) is False
        assert session in app_module._SESSIONS
        assert await app_module.unicast_any({"type": "second"}) is True
        assert sock.sent == [{"type": "second"}]
    finally:
        app_module._SESSIONS.discard(session)


async def test_unicast_host_error_keeps_the_host() -> None:
    sock = FlakySocket()
    session = app_module.Session(sock)  # type: ignore[arg-type]
    session.host_authenticated = True
    app_module._SESSIONS.add(session)
    try:
        assert await app_module.unicast_host({"type": "first"}) is False
        assert session in app_module._SESSIONS
        assert await app_module.unicast_host({"type": "second"}) is True
        assert sock.sent == [{"type": "second"}]
    finally:
        app_module._SESSIONS.discard(session)
