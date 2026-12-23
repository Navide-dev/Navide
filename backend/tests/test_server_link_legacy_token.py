"""A machine left on the account-wide (legacy) token: the status flag, the log
line that says why the rotation is stuck, and the two "Use token" paths of
p2p.link.configure (a pasted legacy token is rotated; clearing signs out on
the server first)."""

from __future__ import annotations

import asyncio
import logging
import secrets

import pytest

from agent_team_backend import app, server_link, trust_store
from agent_team_backend.server_link import ServerLinkConfig
from tests.test_server_link import (  # noqa: F401 - module_link is a fixture
    CONFIG,
    CONNECT_TIMEOUT_S,
    CUR,
    FakeServer,
    TokenServer,
    TokenStore,
    _authed,
    _real_token_link,
    _sent,
    _until,
    _ws_session,
    module_link,
    token_link,
)

LOGGER = "agent_team_backend.server_link"


def _legacy_value() -> str:
    # Built at run time: no credential-shaped literal in the repository.
    return "legacy-" + secrets.token_hex(8)


def _stuck_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if "still a legacy token" in r.getMessage()]


async def test_status_reports_legacy_token_while_the_rotation_is_stuck(monkeypatch):
    store, ts = TokenStore(), TokenServer(legacy=True, rotate_code="UNKNOWN_TYPE")
    server = FakeServer(responder=ts.responder)
    link = token_link(server, store)
    assert await link.start() is True
    try:
        await _until(lambda: bool(server.opened and _sent(server.opened[0], "auth.token.rotate")), timeout=CONNECT_TIMEOUT_S)
        monkeypatch.setattr(server_link, "_link", link)
        assert (await server_link.status())["legacyToken"] is True
    finally:
        await link.stop()


async def test_status_reports_no_legacy_token_for_a_device_token(monkeypatch):
    store, ts = TokenStore(), TokenServer(age_s=10)
    server = FakeServer(responder=ts.responder)
    link = token_link(server, store)
    assert await link.start() is True
    try:
        await _until(lambda: _authed(server), timeout=CONNECT_TIMEOUT_S)
        monkeypatch.setattr(server_link, "_link", link)
        assert (await server_link.status())["legacyToken"] is False
    finally:
        await link.stop()


async def test_status_without_a_link_reports_no_legacy_token(monkeypatch):
    monkeypatch.setattr(server_link, "_link", None)
    assert (await server_link.status())["legacyToken"] is False


async def test_stuck_without_a_member_pin_is_logged(monkeypatch, caplog):
    def locked(*_a, **_k):
        raise trust_store.TrustStoreLocked("store locked for the test")

    monkeypatch.setattr(trust_store, "adopt_own_member", locked)
    token = _legacy_value()
    server_link.set_access_token(token)
    ts = TokenServer(live=(token,), legacy=True)
    server = FakeServer(responder=ts.responder)
    caplog.set_level(logging.WARNING, logger=LOGGER)
    link = _real_token_link(server, monkeypatch)
    assert await link.start() is True
    try:
        await _until(lambda: bool(_stuck_records(caplog)), timeout=CONNECT_TIMEOUT_S)
        records = _stuck_records(caplog)
        assert server_link.LEGACY_STUCK_NO_MEMBER_PIN in records[0].getMessage()
        assert all(token not in r.getMessage() for r in caplog.records)
    finally:
        await link.stop()


async def test_stuck_on_a_server_without_rotation_is_logged(caplog):
    token = _legacy_value()
    store, ts = TokenStore(token), TokenServer(live=(token,), legacy=True, rotate_code="UNKNOWN_TYPE")
    server = FakeServer(responder=ts.responder)
    caplog.set_level(logging.WARNING, logger=LOGGER)
    link = token_link(server, store)
    assert await link.start() is True
    try:
        await _until(lambda: bool(_stuck_records(caplog)), timeout=CONNECT_TIMEOUT_S)
        assert server_link.LEGACY_STUCK_SERVER_UNSUPPORTED in _stuck_records(caplog)[0].getMessage()
        assert all(token not in r.getMessage() for r in caplog.records)
    finally:
        await link.stop()


async def test_stuck_on_a_failed_next_write_is_logged(caplog):
    token = _legacy_value()
    store, ts = TokenStore(token), TokenServer(live=(token,), legacy=True)
    store.fail_write = True
    server = FakeServer(responder=ts.responder)
    caplog.set_level(logging.WARNING, logger=LOGGER)
    link = token_link(server, store)
    assert await link.start() is True
    try:
        await _until(lambda: bool(_stuck_records(caplog)), timeout=CONNECT_TIMEOUT_S)
        assert server_link.LEGACY_STUCK_NEXT_WRITE_FAILED in _stuck_records(caplog)[0].getMessage()
        assert all(token not in r.getMessage() for r in caplog.records)
        assert store.slots[CUR] == token
    finally:
        await link.stop()


async def test_a_device_token_failing_rotation_logs_no_legacy_line(caplog):
    store, ts = TokenStore(), TokenServer(age_s=server_link.ROTATE_AFTER_S + 1, rotate_code="UNKNOWN_TYPE")
    server = FakeServer(responder=ts.responder)
    caplog.set_level(logging.WARNING, logger=LOGGER)
    link = token_link(server, store)
    assert await link.start() is True
    try:
        await _until(lambda: bool(server.opened and _sent(server.opened[0], "auth.token.rotate")), timeout=CONNECT_TIMEOUT_S)
        await asyncio.sleep(0.05)
        assert _stuck_records(caplog) == []
    finally:
        await link.stop()


async def test_a_pasted_legacy_token_is_rotated_even_unflagged_by_the_server():
    """The server does not say legacyToken here; the missing device prefix does."""
    token = _legacy_value()
    store, ts = TokenStore(token), TokenServer(live=(token,), age_s=10)
    server = FakeServer(responder=ts.responder)
    link = token_link(server, store)
    link._rotate_pasted_token = True
    assert await link.start() is True
    try:
        await _until(lambda: store.slots[CUR].startswith(server_link.DEVICE_TOKEN_PREFIX), timeout=CONNECT_TIMEOUT_S)
        assert len(_sent(server.opened[0], "auth.token.rotate")) == 1
        assert link.legacy_token is False
    finally:
        await link.stop()


async def test_a_stored_unprefixed_token_not_pasted_is_left_to_the_server():
    token = _legacy_value()
    store, ts = TokenStore(token), TokenServer(live=(token,), age_s=10)
    server = FakeServer(responder=ts.responder)
    link = token_link(server, store)
    assert await link.start() is True
    try:
        await _until(lambda: _authed(server), timeout=CONNECT_TIMEOUT_S)
        await asyncio.sleep(0.05)
        assert _sent(server.opened[0], "auth.token.rotate") == []
    finally:
        await link.stop()


@pytest.fixture
def configure_env(monkeypatch):
    calls: list[tuple] = []

    async def fake_logout() -> bool:
        calls.append(("logout",))
        return True

    def fake_replace(token):
        calls.append(("replace", token))

    async def fake_reconfigure(**kwargs) -> None:
        calls.append(("reconfigure", kwargs))

    async def fake_status() -> dict:
        return {"state": "connected"}

    async def quiet(*_a, **_k) -> None:
        return None

    monkeypatch.setattr(server_link, "logout_on_server", fake_logout)
    monkeypatch.setattr(server_link, "replace_access_token", fake_replace)
    monkeypatch.setattr(server_link, "reconfigure", fake_reconfigure)
    monkeypatch.setattr(server_link, "status", fake_status)
    monkeypatch.setattr(app, "broadcast", quiet)
    return calls


async def _configure(payload: dict) -> dict:
    session = _ws_session()
    await app.handle_message(session, {"id": "c1", "type": "p2p.link.configure", "payload": payload})
    return session.websocket.sent[0]


async def test_clearing_a_pasted_token_signs_out_on_the_server_first(configure_env):
    reply = await _configure({"token": ""})
    assert reply["ok"] is True
    assert [c[0] for c in configure_env] == ["logout", "replace", "reconfigure"]
    assert configure_env[1] == ("replace", "")
    assert configure_env[2] == ("reconfigure", {"rotate_pasted_token": False})


async def test_clearing_while_offline_still_clears_the_local_token(configure_env, monkeypatch):
    async def offline() -> bool:
        configure_env.append(("logout",))
        return False

    monkeypatch.setattr(server_link, "logout_on_server", offline)
    reply = await _configure({"token": ""})
    assert reply["ok"] is True
    assert [c[0] for c in configure_env] == ["logout", "replace", "reconfigure"]


async def test_pasting_a_legacy_token_asks_for_rotation(configure_env):
    reply = await _configure({"token": _legacy_value()})
    assert reply["ok"] is True
    assert ("logout",) not in configure_env
    assert configure_env[-1] == ("reconfigure", {"rotate_pasted_token": True})


async def test_pasting_a_device_token_does_not_force_rotation(configure_env):
    reply = await _configure({"token": server_link.DEVICE_TOKEN_PREFIX + secrets.token_hex(16)})
    assert reply["ok"] is True
    assert configure_env[-1] == ("reconfigure", {"rotate_pasted_token": False})


async def test_reconnecting_without_a_token_neither_signs_out_nor_rotates(configure_env):
    reply = await _configure({})
    assert reply["ok"] is True
    assert configure_env == [("reconfigure", {"rotate_pasted_token": False})]


async def test_reconfigure_hands_the_pasted_flag_to_the_new_link(module_link):
    state, _server = module_link
    state["config"] = ServerLinkConfig(url=CONFIG.url, token=_legacy_value())
    try:
        await server_link.reconfigure(rotate_pasted_token=True)
        assert server_link._link is not None and server_link._link._rotate_pasted_token is True
        await server_link.reconfigure()
        assert server_link._link is not None and server_link._link._rotate_pasted_token is False
    finally:
        await server_link.stop()
