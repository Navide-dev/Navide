"""A pairing card answers the exchange it showed, not whichever one is live.

Review of T9: the card filed for a pairing kept taking answers after that
exchange ended. A relay could deliver a real pairing request (the card shows
the real device's digits and fingerprint), revoke it, start again for the same
device id with a key of its own, and wait for the person to press Allow on the
old card: Allow confirmed the relay's exchange.
"""

from __future__ import annotations

import pytest

from agent_team_backend import change_gate, device_pairing, remote_consent, server_link, trust_store
from agent_team_backend.db import Database

from .test_pairing_refusal_feedback import _pair_frame, _sent_pair_frames
from .test_server_link import (  # noqa: F401 - broadcasts is a fixture
    ALLOW_ALL_POLICY,
    FakeServer,
    Peer,
    _connected,
    _until,
    broadcasts,
)


@pytest.fixture(autouse=True)
def _keychain_store(monkeypatch):
    monkeypatch.setattr(trust_store, "FILE_STORE", False)


@pytest.fixture
def gate(tmp_path, monkeypatch):
    db = Database(tmp_path / "navide.db")
    device_pairing._reset_for_test()
    change_gate._reset_for_test()
    remote_consent._reset_for_test()
    change_gate._set_audit_for_test(change_gate.ChangeAudit(db))

    async def announce(req: dict) -> None:
        pass

    monkeypatch.setattr(change_gate, "announce_request", announce)
    yield
    remote_consent._reset_for_test()
    change_gate._reset_for_test()
    change_gate._set_audit_for_test(None)
    device_pairing._reset_for_test()
    db.close()


def _request(peer: Peer, msg_key: str) -> dict:
    return {"type": "messages.pending", "payload": _pair_frame(
        peer, device_pairing.PAIR_REQUEST, msg_key=msg_key,
        nonce="bm9uY2U=", signKey=peer.sign_key, encKey=peer.enc_key)}


def _cards() -> list[change_gate._Request]:
    return [r for r in change_gate.requests.pending() if r.kind == remote_consent.PAIRING_KIND]


async def test_allow_on_a_card_whose_exchange_was_replaced_pairs_nothing(gate, monkeypatch):
    real, relay = Peer("dev-x", name="Studio Mac"), Peer("dev-x", name="Studio Mac")
    server = FakeServer(policy=ALLOW_ALL_POLICY)
    link = await _connected(server)
    monkeypatch.setattr(server_link, "_link", link)
    try:
        conn = server.opened[0]
        await conn.push(_request(real, "pair-k1"))
        await _until(lambda: len(_cards()) == 1)
        [old] = _cards()
        shown = old.items[0]["detail"]["fingerprint"]

        await conn.push({"type": "messages.pending",
                         "payload": _pair_frame(real, device_pairing.PAIR_REVOKED, msg_key="pair-k2")})
        await _until(lambda: device_pairing.get("dev-x") is None)
        await conn.push(_request(relay, "pair-k3"))
        await _until(lambda: device_pairing.get("dev-x") is not None)
        # Its card comes later, from remote_consent.on_pairing via change_gate.authorize.
        await _until(lambda: any(r.request_id != old.request_id for r in _cards()), timeout=10.0)

        before = len(conn.sent)
        await change_gate.decide(old.request_id, True)
        sent = [(device_pairing.parse(f["text"]) or {}).get("kind") for f in _sent_pair_frames(conn, before)]
        assert device_pairing.PAIR_CONFIRM not in sent
        assert change_gate.requests.get(old.request_id).status != "completed"
        # The exchange that is live now has a card of its own, with its own key.
        [new] = _cards()
        assert new.request_id != old.request_id
        assert new.items[0]["detail"]["fingerprint"] != shown
    finally:
        await link.stop()


async def test_an_exchange_ended_here_takes_its_card_with_it(gate, monkeypatch):
    real = Peer("dev-y", name="Laptop")
    server = FakeServer(policy=ALLOW_ALL_POLICY)
    link = await _connected(server)
    monkeypatch.setattr(server_link, "_link", link)
    try:
        conn = server.opened[0]
        await conn.push(_request(real, "pair-k1"))
        await _until(lambda: len(_cards()) == 1)
        [card] = _cards()
        link._cancel_exchange("dev-y")
        await _until(lambda: change_gate.requests.get(card.request_id).status == "expired")
    finally:
        await link.stop()


async def test_the_pairing_card_names_the_device_by_its_id(gate, monkeypatch):
    real = Peer("dev-z-0123456789abcdef", name="Studio Mac")
    server = FakeServer(policy=ALLOW_ALL_POLICY)
    link = await _connected(server)
    monkeypatch.setattr(server_link, "_link", link)
    try:
        conn = server.opened[0]
        await conn.push(_request(real, "pair-k1"))
        await _until(lambda: len(_cards()) == 1)
        [card] = _cards()
        assert card.items[0]["detail"]["device_ref"] == "dev-z-0123456789abcdef"
    finally:
        await link.stop()
