"""A message that goes out, or comes in, unencrypted is still delivered — and
the person at this machine is told, once per peer, until that peer is sealed to.
"""

from __future__ import annotations

import logging

from agent_team_backend import agent_messaging, app, device_crypto, remote_roster, trust_store

from .test_server_link import (  # noqa: F401 - broadcasts and _clean_registry are fixtures
    ALLOW_ALL_POLICY,
    PEER,
    FakeServer,
    Peer,
    _clean_registry,
    _connected,
    _pending,
    _until,
    broadcasts,
)
from .test_server_link_trust import _already_paired, _keychain_store  # noqa: F401


def _capture(monkeypatch) -> list[dict]:
    seen: list[dict] = []

    async def capture(event: dict, **_kwargs) -> None:
        seen.append(event)

    monkeypatch.setattr(app, "broadcast", capture)
    return seen


def _announced(seen: list[dict]) -> list[dict]:
    return [e for e in seen if e["type"] == "p2p.trust_notices.changed"]


def _of(kind: str, device_id: str) -> list[dict]:
    return [n for n in trust_store.notices() if n["kind"] == kind and n["deviceId"] == device_id]


def _with_key(link, device_id: str) -> None:
    remote_roster.replace(
        [Peer(device_id).session_row(deviceId=device_id, devicePublicKey=device_crypto.public_key())],
        local_device_id=link._device_id,
    )


async def test_a_plaintext_send_is_logged_recorded_once_and_announced(monkeypatch, caplog):
    seen = _capture(monkeypatch)
    caplog.set_level(logging.WARNING, logger="agent_team_backend.server_link")
    link = await _connected(FakeServer())
    try:
        assert await link._sealed_for("dev-old", "hello") == {"text": "hello"}
        assert await link._sealed_for("dev-old", "again") == {"text": "again"}
        assert "dev-old unencrypted" in caplog.text
        assert len(_of(trust_store.NOTICE_PLAINTEXT_SENT, "dev-old")) == 1
        announced = _announced(seen)
        assert len(announced) == 1, "the second send adds nothing to announce"
        kinds = [n["kind"] for n in announced[0]["payload"]["notices"]]
        assert trust_store.NOTICE_PLAINTEXT_SENT in kinds
    finally:
        await link.stop()


async def test_a_sealed_send_records_no_plaintext_notice(monkeypatch):
    seen = _capture(monkeypatch)
    link = await _connected(FakeServer())
    try:
        _with_key(link, "dev-new")
        body = await link._sealed_for("dev-new", "hello")
        assert "cipher" in body
        assert _of(trust_store.NOTICE_PLAINTEXT_SENT, "dev-new") == []
        assert _announced(seen) == []
    finally:
        await link.stop()


async def test_the_notice_goes_once_the_peer_is_sealed_to(monkeypatch):
    seen = _capture(monkeypatch)
    link = await _connected(FakeServer())
    try:
        await link._sealed_for("dev-up", "before the upgrade")
        assert len(_of(trust_store.NOTICE_PLAINTEXT_SENT, "dev-up")) == 1
        _with_key(link, "dev-up")
        assert "cipher" in await link._sealed_for("dev-up", "after the upgrade")
        assert _of(trust_store.NOTICE_PLAINTEXT_SENT, "dev-up") == []
        last = _announced(seen)[-1]["payload"]["notices"]
        assert all(n["kind"] != trust_store.NOTICE_PLAINTEXT_SENT for n in last)
    finally:
        await link.stop()


async def test_plaintext_that_lands_is_recorded_once_and_announced(monkeypatch):
    seen = _capture(monkeypatch)
    agent_messaging.register("p1", "reviewer", "/tmp/proj-a", agent_key="claude")
    _already_paired()
    server = FakeServer(policy=ALLOW_ALL_POLICY)
    link = await _connected(server)
    try:
        conn = server.opened[0]
        await conn.push({"type": "messages.pending", "payload": _pending("k-a")})
        await _until(lambda: any(e["type"] == "agent_msg.deliver" for e in seen) or bool(conn.acks))
        await conn.push({"type": "messages.pending", "payload": _pending("k-b")})
        await _until(lambda: len([e for e in seen if e["type"] == "agent_msg.deliver"]) >= 2 or len(conn.acks) >= 2)
        assert all(a.get("reason") != "plaintext-downgrade" for a in conn.acks)
        assert len(_of(trust_store.NOTICE_PLAINTEXT_RECEIVED, PEER.device_id)) == 1
        assert any(
            n["kind"] == trust_store.NOTICE_PLAINTEXT_RECEIVED
            for e in _announced(seen)
            for n in e["payload"]["notices"]
        )
    finally:
        await link.stop()


def test_each_kind_is_recorded_once_per_peer():
    trust_store.load()
    assert trust_store.note_plaintext_sent("dev-x", device_name="Old Mac") is True
    assert trust_store.note_plaintext_sent("dev-x", device_name="Old Mac") is False
    assert trust_store.note_plaintext_received("dev-x", device_name="Old Mac") is True
    assert trust_store.note_plaintext_received("dev-x") is False
    assert trust_store.note_plaintext_sent("dev-y") is True
    assert _of(trust_store.NOTICE_PLAINTEXT_SENT, "dev-x")[0]["deviceName"] == "Old Mac"
    assert trust_store.NOTICE_PLAINTEXT_SENT not in trust_store.DISMISSIBLE
