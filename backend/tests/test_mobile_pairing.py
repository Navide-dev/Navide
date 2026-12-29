"""Pairing a phone: the six digits, the approval signature, the QR text, the
trusted-phone list, and the ws handlers around them.

The phone computes the same digits and verifies the same signature
(apps/mobile/src/features/pairing/sas.ts in the Expo app, since removed; see git
history), so the test vector here is the one
both sides are held to byte for byte.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import os
import stat
import sys
import time
import uuid
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from agent_team_backend import (
    agent_messaging,
    app,
    confirm_token,
    device_signing,
    mobile_pairing,
    server_link,
)

_CONFIRM_KEY = "test-confirmation-key"


@pytest.fixture(autouse=True)
def _clean():
    mobile_pairing._reset_for_test()
    confirm_token._reset_for_test(_CONFIRM_KEY)
    yield
    mobile_pairing._reset_for_test()
    confirm_token._reset_for_test()


def _phone_key() -> str:
    """A well-formed phone public key, made up at run time."""
    return mobile_pairing.b64url(os.urandom(32))


# ---- the crypto contract ------------------------------------------------------


def test_the_six_digits_match_the_shared_test_vector() -> None:
    code = mobile_pairing.pairing_code(
        bytes(range(32)), bytes(range(32, 64)), "desktop-nonce", "phone-nonce"
    )
    assert code == "888618"


def test_changing_any_input_changes_the_digits() -> None:
    base = (bytes(range(32)), bytes(range(32, 64)), "desktop-nonce", "phone-nonce")
    honest = mobile_pairing.pairing_code(*base)
    assert mobile_pairing.pairing_code(bytes(32), *base[1:]) != honest
    assert mobile_pairing.pairing_code(base[0], bytes(32), *base[2:]) != honest
    assert mobile_pairing.pairing_code(*base[:3], "other-nonce") != honest


def test_the_approval_is_signed_by_this_machines_key() -> None:
    phone_key = _phone_key()
    signature = mobile_pairing.sign_approval("dev-mine", phone_key, "phone-nonce")
    assert "=" not in signature and "+" not in signature and "/" not in signature
    public = Ed25519PublicKey.from_public_bytes(base64.b64decode(device_signing.public_key()))
    expected = f"navide/mobile-approval/v1\ndev-mine\n{phone_key}\nphone-nonce".encode()
    public.verify(mobile_pairing.from_b64url(signature), expected)  # raises on mismatch


def test_the_qr_text_is_what_the_phone_parses() -> None:
    offer = mobile_pairing.create_offer()
    key = mobile_pairing.desktop_key_raw()
    text = mobile_pairing.offer_text("dev-mine", offer, key, protocol=2)
    assert text.startswith("navide://pair?")
    query = {k: v[0] for k, v in parse_qs(urlsplit(text).query).items()}
    assert query["v"] == "1"
    assert query["d"] == "dev-mine"
    assert "=" not in query["k"]
    assert mobile_pairing.from_b64url(query["k"]) == key and len(key) == 32
    assert query["n"] == offer.nonce
    assert query["c"] == offer.code
    assert query["p"] == "2"  # this computer's mobileProtocol
    assert offer.code_hash == hashlib.sha256(offer.code.encode()).hexdigest()
    assert offer.expires_at == pytest.approx(time.time() + 300, abs=5)
    assert "name" not in query  # no name given: the parameter is left out


def _qr_name(name: str) -> str | None:
    offer = mobile_pairing.create_offer()
    text = mobile_pairing.offer_text("dev-mine", offer, mobile_pairing.desktop_key_raw(), name, protocol=2)
    return parse_qs(urlsplit(text).query).get("name", [None])[0]


def test_the_qr_carries_the_computers_name() -> None:
    assert _qr_name("Neil's MacBook Pro & 工作機") == "Neil's MacBook Pro & 工作機"


def test_a_long_computer_name_is_cut() -> None:
    assert _qr_name("x" * 100) == "x" * mobile_pairing.OFFER_NAME_MAX
    # Cut at 64 code points, then trimmed at the end again.
    assert _qr_name("x" * 63 + " y") == "x" * 63


def test_a_newline_in_the_name_becomes_a_space() -> None:
    assert _qr_name("Mac\nmini") == "Mac mini"
    assert _qr_name("Mac\r\n\tmini\n") == "Mac mini"


def test_control_and_bidi_characters_are_dropped_from_the_name() -> None:
    assert _qr_name("Mac\u202e\u0000 \t\n  mini\u200f") == "Mac mini"
    assert _qr_name(" \u202e\u0007 ") is None


# ---- offers and requests ------------------------------------------------------


PROOF_VECTOR = "jGKtwg-i10QOa8Gjvuz2b5wPYccyYdz44ECVwOsuRTM"


def _scan(offer: mobile_pairing.Offer, **overrides: Any) -> dict[str, Any]:
    payload = {
        "requestId": "req-1",
        "codeHash": offer.code_hash,
        "phoneKey": _phone_key(),
        "phoneNonce": "phone-nonce",
        "deviceName": "Pixel",
    }
    payload.update(overrides)
    if "proof" not in overrides:
        payload["proof"] = mobile_pairing.code_proof(offer.code, payload["phoneKey"], payload["phoneNonce"])
    return payload


def test_the_proof_matches_the_shared_test_vector() -> None:
    # Shared with apps/mobile sas.test.ts (the removed Expo app; see git history).
    assert mobile_pairing.code_proof(
        "one-time-code", mobile_pairing.b64url(bytes(range(32, 64))), "phone-nonce"
    ) == PROOF_VECTOR


def test_a_request_without_a_valid_proof_is_dropped() -> None:
    """Holding the code hash, which the relay does, is not proof of a scan."""
    offer = mobile_pairing.create_offer()
    key = mobile_pairing.desktop_key_raw()
    assert mobile_pairing.receive_request(_scan(offer, proof=""), key) is None
    forged = mobile_pairing.code_proof("some-other-code", _phone_key(), "phone-nonce")
    assert mobile_pairing.receive_request(_scan(offer, proof=forged), key) is None
    # A proof for another key does not carry over to this one.
    other = mobile_pairing.code_proof(offer.code, mobile_pairing.b64url(bytes(32)), "phone-nonce")
    assert mobile_pairing.receive_request(_scan(offer, proof=other), key) is None
    assert mobile_pairing.active_offer() is offer
    assert mobile_pairing.receive_request(_scan(offer), key) is not None


def test_a_waiting_request_id_is_never_replaced() -> None:
    key = mobile_pairing.desktop_key_raw()
    first = mobile_pairing.receive_request(_scan(mobile_pairing.create_offer()), key)
    assert first is not None
    second_offer = mobile_pairing.create_offer()
    other_key = mobile_pairing.b64url(bytes(range(64, 96)))
    assert mobile_pairing.receive_request(_scan(second_offer, phoneKey=other_key), key) is None
    assert mobile_pairing.get_request("req-1").phone_key == first.phone_key


def test_a_request_for_the_live_offer_is_kept_with_its_digits() -> None:
    offer = mobile_pairing.create_offer()
    key = mobile_pairing.desktop_key_raw()
    scan = _scan(offer)
    request = mobile_pairing.receive_request(scan, key)
    assert request is not None
    assert request.code == mobile_pairing.pairing_code(
        key, mobile_pairing.from_b64url(scan["phoneKey"]), offer.nonce, "phone-nonce"
    )
    assert [r.request_id for r in mobile_pairing.pending_requests()] == ["req-1"]


def test_the_offer_is_single_use() -> None:
    offer = mobile_pairing.create_offer()
    key = mobile_pairing.desktop_key_raw()
    assert mobile_pairing.receive_request(_scan(offer), key) is not None
    assert mobile_pairing.active_offer() is None
    assert mobile_pairing.receive_request(_scan(offer, requestId="req-2"), key) is None


def test_requests_that_do_not_match_are_ignored() -> None:
    offer = mobile_pairing.create_offer()
    key = mobile_pairing.desktop_key_raw()
    assert mobile_pairing.receive_request(_scan(offer, codeHash="0" * 64), key) is None
    assert mobile_pairing.receive_request(_scan(offer, phoneKey="short", proof="x"), key) is None
    assert mobile_pairing.receive_request(_scan(offer, phoneNonce=""), key) is None
    assert mobile_pairing.receive_request("nope", key) is None
    assert mobile_pairing.active_offer() is offer


def test_an_expired_offer_matches_nothing() -> None:
    offer = mobile_pairing.create_offer()
    offer.expires_at = time.time() - 1
    assert mobile_pairing.receive_request(_scan(offer), mobile_pairing.desktop_key_raw()) is None


# ---- trusted phones -------------------------------------------------------------


def test_trusted_phones_round_trip_in_a_private_file() -> None:
    key = _phone_key()
    mobile_pairing.add_trusted("ph-1", "Pixel", key)
    phones = mobile_pairing.load_trusted()
    assert [(p["phoneId"], p["deviceName"], p["publicKey"]) for p in phones] == [("ph-1", "Pixel", key)]
    if sys.platform != "win32":
        assert stat.S_IMODE(mobile_pairing.trusted_path().stat().st_mode) == 0o600
    assert mobile_pairing.remove_trusted("ph-1") is True
    assert mobile_pairing.remove_trusted("ph-1") is False
    assert mobile_pairing.load_trusted() == []


# ---- the link ---------------------------------------------------------------------


@pytest.fixture
def link(monkeypatch):
    """A connected ServerLink whose requests are answered by a stub."""
    link = server_link.ServerLink(connect=lambda url: None, config_loader=lambda: None)
    link._device_id = "dev-mine"
    link._ws = object()
    link._authenticated = True
    link.sent = []  # type: ignore[attr-defined]
    link.replies = {}  # type: ignore[attr-defined]

    async def fake_carry(msg_type: str, payload: dict) -> dict:
        link.sent.append((msg_type, payload))  # type: ignore[attr-defined]
        return link.replies.get(msg_type, {"ok": True, "payload": {}})  # type: ignore[attr-defined]

    monkeypatch.setattr(link, "_carry", fake_carry)
    events: list[dict] = []

    async def fake_broadcast(event: dict, **_kwargs) -> None:
        events.append(event)

    monkeypatch.setattr(app, "broadcast", fake_broadcast)
    link.events = events  # type: ignore[attr-defined]
    monkeypatch.setattr(server_link, "_link", link)
    return link


async def test_offer_registers_the_code_hash_and_returns_the_qr(link) -> None:
    reply = await link.create_mobile_offer()
    assert reply["ok"] is True
    offer = mobile_pairing.active_offer()
    assert offer is not None
    assert link.sent == [("mobile.offer.create", {"codeHash": offer.code_hash, "expiresAt": int(offer.expires_at)})]
    assert f"c={offer.code}" in reply["payload"]["qr"]
    # The QR says the same mobileProtocol as auth.hello.
    assert f"&p={server_link.MOBILE_PROTOCOL}" in reply["payload"]["qr"]


async def test_a_refused_offer_is_withdrawn(link) -> None:
    link.replies["mobile.offer.create"] = {"ok": False, "error": {"code": "UNKNOWN_TYPE", "message": "no"}}
    reply = await link.create_mobile_offer()
    assert reply["ok"] is False
    assert mobile_pairing.active_offer() is None


async def test_two_offers_at_once_reach_the_server_in_the_order_they_were_minted(link, monkeypatch) -> None:
    # The first offer's request is held up; the second must not overtake it,
    # or the server keeps the first code while this machine shows the second.
    server_hashes: list[str] = []
    first_in = asyncio.Event()
    release_first = asyncio.Event()

    async def slow_first_carry(msg_type: str, payload: dict) -> dict:
        if not first_in.is_set():
            first_in.set()
            await release_first.wait()
        server_hashes.append(payload["codeHash"])
        return {"ok": True, "payload": {}}

    monkeypatch.setattr(link, "_carry", slow_first_carry)
    first = asyncio.ensure_future(link.create_mobile_offer())
    await asyncio.wait_for(first_in.wait(), 1)
    second = asyncio.ensure_future(link.create_mobile_offer())
    for _ in range(5):
        await asyncio.sleep(0)
    release_first.set()
    replies = await asyncio.wait_for(asyncio.gather(first, second), 1)
    assert [r["ok"] for r in replies] == [True, True]
    offer = mobile_pairing.active_offer()
    assert offer is not None
    assert len(server_hashes) == 2
    assert server_hashes[-1] == offer.code_hash
    assert f"c={offer.code}" in replies[1]["payload"]["qr"]


async def test_an_inbound_request_is_stored_and_announced(link) -> None:
    offer = mobile_pairing.create_offer()
    await link._on_mobile_pair_request(_scan(offer))
    assert [r.request_id for r in mobile_pairing.pending_requests()] == ["req-1"]
    assert link.events[-1]["type"] == "p2p.mobile.changed"


async def test_a_request_with_a_wrong_proof_is_declined_at_once(link) -> None:
    offer = mobile_pairing.create_offer()
    await link._on_mobile_pair_request(_scan(offer, proof="x"))
    assert mobile_pairing.pending_requests() == []
    assert link.sent == [("mobile.pair.reject", {"requestId": "req-1", "reason": "bad_proof"})]


async def test_a_second_request_under_a_waiting_id_is_not_declined(link) -> None:
    offer = mobile_pairing.create_offer()
    await link._on_mobile_pair_request(_scan(offer))
    await link._on_mobile_pair_request(_scan(offer, proof="x"))
    assert [r.request_id for r in mobile_pairing.pending_requests()] == ["req-1"]
    assert not [t for t, _ in link.sent if t == "mobile.pair.reject"]


async def test_approving_signs_and_records_the_phone(link) -> None:
    offer = mobile_pairing.create_offer()
    scan = _scan(offer)
    await link._on_mobile_pair_request(scan)
    link.replies["mobile.pair.approve"] = {"ok": True, "payload": {"phoneId": "ph-1"}}
    reply = await link.approve_mobile_pair("req-1")
    assert reply == {"ok": True, "payload": {"phoneId": "ph-1"}}
    msg_type, sent = link.sent[-1]
    assert msg_type == "mobile.pair.approve"
    assert (sent["requestId"], sent["phoneKey"], sent["phoneNonce"]) == ("req-1", scan["phoneKey"], "phone-nonce")
    public = Ed25519PublicKey.from_public_bytes(base64.b64decode(device_signing.public_key()))
    public.verify(
        mobile_pairing.from_b64url(sent["signature"]),
        mobile_pairing.approval_message("dev-mine", scan["phoneKey"], "phone-nonce"),
    )
    assert [p["phoneId"] for p in mobile_pairing.load_trusted()] == ["ph-1"]
    assert mobile_pairing.pending_requests() == []
    # A fresh pairing id (16 random bytes) goes with the approval and is kept with the phone.
    assert len(mobile_pairing.from_b64url(sent["pairingId"])) == 16
    assert mobile_pairing.trusted_phone("ph-1")["pairingId"] == sent["pairingId"]


async def test_removal_keeps_the_phone_until_the_server_agrees(link) -> None:
    mobile_pairing.add_trusted("ph-1", "Pixel", _phone_key())
    link.replies["mobile.devices.revoke"] = {"ok": False, "error": {"code": "LINK_OFFLINE", "message": "down"}}
    assert (await link.revoke_mobile_device("ph-1"))["ok"] is False
    assert [p["phoneId"] for p in mobile_pairing.load_trusted()] == ["ph-1"]
    link.replies.pop("mobile.devices.revoke")
    assert (await link.revoke_mobile_device("ph-1"))["ok"] is True
    assert mobile_pairing.load_trusted() == []


# ---- ws handlers ------------------------------------------------------------------


class _Socket:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send_json(self, payload: dict) -> None:
        self.sent.append(payload)


def _confirmation(action: str, device_id: str, subject: str = "") -> dict[str, str]:
    nonce = uuid.uuid4().hex
    expires = str(time.time() + 30)
    payload = "\x00".join(("navide/trust-confirm/v2", nonce, expires, action, device_id, subject))
    return {
        "nonce": nonce,
        "expires": expires,
        "mac": hmac.new(_CONFIRM_KEY.encode(), payload.encode(), hashlib.sha256).hexdigest(),
    }


async def _call(msg_type: str, payload: dict) -> dict:
    session = app.Session(_Socket())  # type: ignore[arg-type]
    await app.handle_message(session, {"id": "x1", "type": msg_type, "payload": payload})
    return session.websocket.sent[-1]  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    ("action", "field"),
    [("p2p.mobile.trust", "requestId"), ("p2p.mobile.reject", "requestId"), ("p2p.mobile.remove", "phoneId")],
)
async def test_trust_changes_need_a_confirmation_for_that_id(link, action, field) -> None:
    reply = await _call(action, {field: "id-1"})
    assert reply["error"]["code"] == "CONFIRMATION_REQUIRED"
    # Minted for another id, it does not transfer.
    reply = await _call(action, {field: "id-1", "confirm": _confirmation(action, "id-2")})
    assert reply["error"]["code"] == "CONFIRMATION_REQUIRED"
    assert link.sent == []


async def test_trust_through_the_handler(link) -> None:
    scan = _scan(mobile_pairing.create_offer())
    await link._on_mobile_pair_request(scan)
    link.replies["mobile.pair.approve"] = {"ok": True, "payload": {"phoneId": "ph-1"}}
    subject = mobile_pairing.phone_key_hash(scan["phoneKey"])
    reply = await _call(
        "p2p.mobile.trust",
        {"requestId": "req-1", "confirm": _confirmation("p2p.mobile.trust", "req-1", subject)},
    )
    assert reply["ok"] is True and reply["payload"] == {"phoneId": "ph-1"}


async def test_a_trust_confirmation_is_bound_to_the_phone_key(link) -> None:
    await link._on_mobile_pair_request(_scan(mobile_pairing.create_offer()))
    for subject in ("", mobile_pairing.phone_key_hash(mobile_pairing.b64url(bytes(32)))):
        reply = await _call(
            "p2p.mobile.trust",
            {"requestId": "req-1", "confirm": _confirmation("p2p.mobile.trust", "req-1", subject)},
        )
        assert reply["error"]["code"] == "CONFIRMATION_REQUIRED"
    assert link.sent == []


async def test_a_failed_save_can_be_retried_without_asking_the_server_again(link, monkeypatch) -> None:
    await link._on_mobile_pair_request(_scan(mobile_pairing.create_offer()))
    link.replies["mobile.pair.approve"] = {"ok": True, "payload": {"phoneId": "ph-1"}}
    real_add = mobile_pairing.add_trusted

    def broken_add(*_args: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(mobile_pairing, "add_trusted", broken_add)
    reply = await link.approve_mobile_pair("req-1")
    assert reply["error"]["code"] == "MOBILE_SAVE_FAILED"
    [waiting] = mobile_pairing.pending_requests()
    assert waiting.to_dict()["saveFailed"] is True
    # It does not expire while the server trusts the phone.
    waiting.expires_at = 0
    assert mobile_pairing.get_request("req-1") is waiting

    monkeypatch.setattr(mobile_pairing, "add_trusted", real_add)
    approvals = len([m for m, _ in link.sent if m == "mobile.pair.approve"])
    assert (await link.approve_mobile_pair("req-1"))["ok"] is True
    assert len([m for m, _ in link.sent if m == "mobile.pair.approve"]) == approvals
    assert [p["phoneId"] for p in mobile_pairing.load_trusted()] == ["ph-1"]
    # The pairing id stored is the one the phone was sent.
    sent_id = next(p for m, p in link.sent if m == "mobile.pair.approve")["pairingId"]
    assert mobile_pairing.trusted_phone("ph-1")["pairingId"] == sent_id
    assert mobile_pairing.pending_requests() == []


async def test_declining_a_phone_that_failed_to_save_revokes_it(link, monkeypatch) -> None:
    await link._on_mobile_pair_request(_scan(mobile_pairing.create_offer()))
    link.replies["mobile.pair.approve"] = {"ok": True, "payload": {"phoneId": "ph-1"}}

    def broken_add(*_args: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(mobile_pairing, "add_trusted", broken_add)
    await link.approve_mobile_pair("req-1")
    link.replies["mobile.devices.revoke"] = {"ok": False, "error": {"code": "LINK_OFFLINE", "message": "down"}}
    assert (await link.reject_mobile_pair("req-1"))["ok"] is False
    assert mobile_pairing.get_request("req-1") is not None
    link.replies.pop("mobile.devices.revoke")
    assert (await link.reject_mobile_pair("req-1"))["ok"] is True
    assert link.sent[-1] == ("mobile.devices.revoke", {"phoneId": "ph-1"})
    assert mobile_pairing.pending_requests() == []


async def test_state_merges_last_seen_from_the_server(link) -> None:
    mobile_pairing.add_trusted("ph-1", "Pixel", _phone_key())
    link.replies["mobile.devices.list"] = {
        "ok": True,
        "payload": {"devices": [{"phoneId": "ph-1", "deviceName": "Pixel", "lastSeenAt": 1234}]},
    }
    reply = await _call("p2p.mobile.state", {})
    body = reply["payload"]
    assert body["configured"] is True and body["reachable"] is True
    assert body["phones"][0]["phoneId"] == "ph-1" and body["phones"][0]["lastSeenAt"] == 1234
    # Public keys stay on this machine's list; the window does not need them.
    assert "publicKey" not in body["phones"][0]


async def test_state_marks_phones_that_are_not_encrypted(link) -> None:
    mobile_pairing.add_trusted("ph-1", "Pixel", _phone_key())
    link.replies["mobile.devices.list"] = {"ok": True, "payload": {"devices": [{"phoneId": "ph-1"}]}}
    body = (await _call("p2p.mobile.state", {}))["payload"]
    # A server without phones' encryption: no phone is shown as needing an update.
    assert body["e2eAvailable"] is False and body["phones"][0]["encrypted"] is False
    assert body["e2eUnsupported"] is True
    link._server_mobile_e2e, link._mobile_e2e_server = True, True
    body = (await _call("p2p.mobile.state", {}))["payload"]
    assert body["e2eAvailable"] is True and body["phones"][0]["encrypted"] is False
    assert body["e2eUnsupported"] is False
    # Not connected: what the server can do is not known, so nothing is said of it.
    link._server_mobile_e2e, link._ws = False, None
    assert (await _call("p2p.mobile.state", {}))["payload"]["e2eUnsupported"] is False


async def test_state_marks_a_pinned_phone_whose_key_is_not_usable(link) -> None:
    mobile_pairing.add_trusted("ph-1", "Pixel", _phone_key())
    link.replies["mobile.devices.list"] = {"ok": True, "payload": {"devices": [{"phoneId": "ph-1"}]}}
    with mobile_pairing.trusted_lock():
        phones = mobile_pairing.load_trusted()
        phones[0].update(e2ePinned=True, encKey="not-a-key", encKeyAt=1)
        mobile_pairing.save_trusted(phones)
    body = (await _call("p2p.mobile.state", {}))["payload"]
    assert body["phones"][0]["needsRepair"] is True
    # A good key registered again: the line goes away.
    with mobile_pairing.trusted_lock():
        phones = mobile_pairing.load_trusted()
        phones[0]["encKey"] = mobile_pairing.b64url(bytes(range(1, 33)))
        mobile_pairing.save_trusted(phones)
    body = (await _call("p2p.mobile.state", {}))["payload"]
    assert body["phones"][0]["needsRepair"] is False


async def test_state_without_a_server_says_so(monkeypatch) -> None:
    monkeypatch.setattr(server_link, "_link", None)
    reply = await _call("p2p.mobile.state", {})
    assert reply["payload"]["configured"] is False
    offer = await _call("p2p.mobile.offer", {"confirm": _confirmation("p2p.mobile.offer", "")})
    assert offer["error"]["code"] == "P2P_NOT_CONFIGURED"


async def test_a_pairing_code_needs_a_window_confirmation(monkeypatch) -> None:
    monkeypatch.setattr(server_link, "_link", None)
    refused = await _call("p2p.mobile.offer", {})
    assert refused["error"]["code"] == "CONFIRMATION_REQUIRED"
    # A confirmation minted for another action does not open this one.
    wrong = await _call("p2p.mobile.offer", {"confirm": _confirmation("p2p.mobile.trust", "")})
    assert wrong["error"]["code"] == "CONFIRMATION_REQUIRED"


# ---- the roster -----------------------------------------------------------------


@pytest.fixture
def _registry():
    agent_messaging._reset_for_test()
    yield
    agent_messaging._reset_for_test()


def test_the_roster_says_what_an_awaiting_pane_waits_on(_registry) -> None:
    entry = agent_messaging.register("pm1", "worker", "/ws/alpha", agent_key="claude")
    agent_messaging.set_busy("pm1", False, "awaiting", "permission")
    assert server_link._session_payload(entry)["awaitingKind"] == "permission"
    # Not awaiting any more: the word goes, even if the window has not cleared it.
    agent_messaging.set_busy("pm1", False, "running")
    assert "awaitingKind" not in server_link._session_payload(entry)


async def test_state_with_no_phone_and_no_pairing_asks_the_server_nothing(link) -> None:
    # A link that cannot answer: nothing of it may show while no phone is
    # paired and no pairing was started.
    link.replies["mobile.devices.list"] = {"ok": False, "error": {"code": "LINK_OFFLINE", "message": "down"}}
    reply = await _call("p2p.mobile.state", {})
    body = reply["payload"]
    assert not [m for m, _ in link.sent if m == "mobile.devices.list"]
    assert body["configured"] is True and body["reachable"] is True and body["linkError"] == ""
    assert body["phones"] == [] and body["requests"] == [] and body["offer"] is None
    # Once a code is live the server is asked, and its trouble is shown.
    mobile_pairing.create_offer()
    body = (await _call("p2p.mobile.state", {}))["payload"]
    assert [m for m, _ in link.sent if m == "mobile.devices.list"] and body["reachable"] is False


async def test_the_phones_settings_loop_starts_only_once_a_phone_is_trusted(link, monkeypatch) -> None:
    started: list[str] = []

    def spawn(coro: Any) -> None:
        started.append(coro.__qualname__)
        coro.close()

    monkeypatch.setattr(link, "_spawn", spawn)
    await link._start_mobile_settings()
    assert started == [] and link._mobile_settings_running is False
    mobile_pairing.add_trusted("ph-1", "Pixel", _phone_key())
    await link._start_mobile_settings()
    await link._start_mobile_settings()
    assert started == ["MobileSettings.run"]
