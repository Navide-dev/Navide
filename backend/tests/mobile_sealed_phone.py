"""A paired phone with an end-to-end key, as tests need it: it seals what it
sends to this computer and opens what this computer sealed for it.

A phone's end-to-end key is made from its signing key, which each test
generates; nothing here is a real credential.
"""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from agent_team_backend import mobile_e2e, mobile_e2e_state, mobile_pairing

DEVICE = "dev-mine"
_opens: dict[str, bytes] = {}  # phone id -> the key its copies are sealed to


def key_fields(phone_id: str, sign_key: Ed25519PrivateKey, turn: int = 0) -> dict[str, Any]:
    """The end-to-end key a phone registers; a later ``turn`` is a new key."""
    raw = hashlib.sha256(sign_key.private_bytes_raw() + bytes(turn)).digest()
    enc_key, at = mobile_e2e.b64url(mobile_e2e.x25519_public(raw)), 1_766_200_000_000 + turn
    message = mobile_e2e.phone_enc_key_message(DEVICE, phone_id, enc_key, at)
    _opens[phone_id] = raw
    return {"e2e": 1, "encKey": enc_key, "encKeyAt": at, "encKeySig": mobile_e2e.b64url(sign_key.sign(message))}


def pin(phone_id: str, sign_key: Ed25519PrivateKey) -> None:
    """Register the end-to-end key of a phone already trusted."""
    fields = key_fields(phone_id, sign_key)
    assert mobile_e2e_state.record_phone_enc_key(DEVICE, phone_id, fields) == mobile_e2e.OK


def seal(sign_key: Ed25519PrivateKey, frame: dict[str, Any], header: mobile_e2e.Header,
         inner: dict[str, Any]) -> dict[str, Any]:
    desktop = mobile_e2e.strict_b64url(mobile_e2e_state.desktop_publication(DEVICE)["encKey"])
    sealed = mobile_e2e.seal(header, json.dumps(inner), desktop, sign_key.sign)
    return dict(frame, e2e=sealed.e2e, sig=sealed.sig)


def answer(sign_key: Ed25519PrivateKey, phone_id: str, prompt_id: str, workspace: str, pane_name: str,
           inner: dict[str, Any]) -> dict[str, Any]:
    at = int(time.time() * 1000)
    header = mobile_e2e.Header("answer", DEVICE, phone_id, prompt_id, workspace, pane_name, at, "")
    return seal(sign_key, {"promptId": prompt_id, "phoneId": phone_id, "deviceId": DEVICE, "sentAt": at}, header, inner)


def opened(kind: str, frame: dict[str, Any], phone_id: str) -> dict[str, Any]:
    """A prompt or reply frame as its phone reads it; never one that carries anything unsealed."""
    routing = {"prompt": {"promptId", "workspace", "paneName", "kind", "at", "e2e"},
               "reply": {"replyId", "phoneId", "workspace", "paneName", "inReplyTo", "at", "e2e"}}[kind]
    assert set(frame) == routing
    raw = _opens[phone_id]
    header = mobile_e2e.Header(
        kind, DEVICE, phone_id, frame["promptId" if kind == "prompt" else "replyId"], frame["workspace"],
        frame["paneName"], frame["at"], frame["kind" if kind == "prompt" else "inReplyTo"])
    read = mobile_e2e.open_sealed(
        header, frame["e2e"][phone_id] if kind == "prompt" else frame["e2e"],
        {mobile_e2e.kid(mobile_e2e.x25519_public(raw)): raw}, mobile_pairing.desktop_key_raw())
    assert read.reason == mobile_e2e.OK
    return {**{k: v for k, v in frame.items() if k != "e2e"}, **read.inner}


#: What each card or settings frame shows the relay (protocol.md "Sealed cards and settings").
_ROUTING = {"confirm": {"confirmId", "expiresAt", "phoneId"}, "settings.changed": {"deviceId", "phoneId"},
            "settings.catalog": {"deviceId", "phoneId", "reqId"}, "settings.values": {"deviceId", "phoneId", "reqId"}}


def ask(sign_key: Ed25519PrivateKey, kind: str, inner: dict[str, Any], *, phone_id: str, req_id: str,
        device_id: str = DEVICE, sent_at: int | None = None) -> dict[str, Any]:
    """A settings request or a card's answer as the computer receives it."""
    at = int(time.time() * 1000) if sent_at is None else sent_at
    frame = {"reqId": req_id, "phoneId": phone_id, "deviceId": device_id, "sentAt": at}
    return seal(sign_key, frame, mobile_e2e.settings_header(kind, device_id, phone_id, req_id, at), inner)


def opened_settings(kind: str, frame: dict[str, Any], phone_id: str = "") -> dict[str, Any]:
    """A card or settings frame as its phone reads it (``phone_id``: another
    phone trying). Unsealed, it may carry a reason code and nothing else."""
    routing = _ROUTING.get(kind, {"phoneId", "reqId"})
    if "e2e" not in frame:
        assert kind != "confirm" and set(frame) - routing in ({"error"}, {"state", "reason"}), sorted(frame)
        assert frame.get("state", "refused") == "refused"
        assert frame.get("error", frame.get("reason")) in ("e2e_required", "plaintext_downgrade")
        return frame
    assert set(frame) == routing | {"at", "e2e"}
    phone_id = phone_id or frame["phoneId"]
    raw = _opens[phone_id]
    header = mobile_e2e.settings_header(
        kind, DEVICE, phone_id, frame["confirmId"] if kind == "confirm" else frame.get("reqId", ""), frame["at"],
        str(frame["expiresAt"]) if kind == "confirm" else "")
    read = mobile_e2e.open_sealed(header, frame["e2e"], {mobile_e2e.kid(mobile_e2e.x25519_public(raw)): raw},
                                  mobile_pairing.desktop_key_raw())
    assert read.reason == mobile_e2e.OK, read.reason
    return {**{k: v for k, v in frame.items() if k not in ("at", "e2e")}, **read.inner}
