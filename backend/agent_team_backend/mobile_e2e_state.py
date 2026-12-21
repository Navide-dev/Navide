"""This computer's side of the phones' end-to-end encryption: its own E2E key
as published, each phone's registered key and pin, and the answers taken.

The computer's E2E key is device_crypto's X25519 key (plan 0-2-59_56ea32,
1.2); what is added here is when it was first published (``encKeyAt``), kept
in a small file so a rebuilt key is always published with a later time. A
phone's key and its ``e2ePinned`` flag live in that phone's entry of
mobile-phones.json (mobile_pairing). Nothing here is secret: the private key
stays in device-keys.json and is only read through device_crypto.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import serialization

from agent_team_backend import device_crypto, device_signing, mobile_e2e, mobile_pairing
from agent_team_backend.applog import app_data_dir
from agent_team_backend.osplat import secret_files

log = logging.getLogger(__name__)

DESKTOP_FILENAME = "mobile-e2e-desktop.json"

#: How long an answered promptId is remembered: the +-5 minute window plus
#: clock error (2.6).
ANSWERED_KEEP_MS = 10 * 60 * 1000
#: 60 answers a minute per phone x 10 minutes x 10 phones, rounded up.
ANSWERED_MAX = 8192

_lock = threading.Lock()
_answered: OrderedDict[str, int] = OrderedDict()


def _now_ms() -> int:
    return int(time.time() * 1000)


# ---- this computer's key -----------------------------------------------------


def desktop_path() -> Path:
    return app_data_dir() / DESKTOP_FILENAME


def _private_raw() -> bytes:
    return device_crypto.private_key().private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )


def current_enc_key() -> str:
    """device_crypto's current E2E public key, as published."""
    return mobile_e2e.b64url(mobile_e2e.x25519_public(_private_raw()))


def desktop_enc_key() -> tuple[str, int]:
    """(encKey, encKeyAt) for device_crypto's current key. A key not seen
    before is stamped now, and always later than the key it replaced."""
    enc_key = current_enc_key()
    with _lock:
        stored: dict[str, Any] = {}
        try:
            stored = json.loads(secret_files.read_private(desktop_path()).decode("utf-8"))
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as exc:
            log.warning("%s is unreadable (%s); stamping the key afresh", desktop_path(), exc)
        old_at = stored.get("encKeyAt") if isinstance(stored, dict) else None
        if isinstance(stored, dict) and stored.get("encKey") == enc_key and mobile_e2e.is_epoch_ms(old_at):
            return enc_key, old_at
        at = _now_ms()
        if mobile_e2e.is_epoch_ms(old_at) and at <= old_at:
            at = old_at + 1
        payload = {"version": 1, "encKey": enc_key, "encKeyAt": at}
        secret_files.write_private(desktop_path(), json.dumps(payload).encode("utf-8"))
    return enc_key, at


def desktop_publication(device_id: str) -> dict[str, Any]:
    """The ``mobile.desktop.encKey.publish`` payload, signed by device_signing."""
    enc_key, at = desktop_enc_key()
    message = mobile_e2e.desktop_enc_key_message(device_id, enc_key, at)
    try:
        sig = device_signing.private_key().sign(message)
    except Exception as exc:  # noqa: BLE001 - never leak the reason
        raise device_signing.SigningError("could not sign") from exc
    return {"encKey": enc_key, "encKeyAt": at, "sig": mobile_e2e.b64url(sig)}


def desktop_keys() -> dict[str, bytes]:
    """kid -> private key, for every key a phone may have sealed to."""
    raw = _private_raw()
    return {mobile_e2e.kid(mobile_e2e.x25519_public(raw)): raw}


def sign(message: bytes) -> bytes:
    try:
        return device_signing.private_key().sign(message)
    except Exception as exc:  # noqa: BLE001 - never leak the reason
        raise device_signing.SigningError("could not sign") from exc


# ---- a phone's key -----------------------------------------------------------


def phone_enc_key(phone: dict[str, Any] | None) -> bytes | None:
    """The pinned E2E key of a trusted-phone entry, or None (never pinned)."""
    if not phone or phone.get("e2ePinned") is not True:
        return None
    return mobile_e2e.strict_enc_key(phone.get("encKey"))


def is_pinned(phone: dict[str, Any] | None) -> bool:
    return bool(phone) and phone.get("e2ePinned") is True


def record_phone_enc_key(own_device_id: str, phone_id: str, fields: dict[str, Any]) -> str:
    """A phone's {e2e, encKey, encKeyAt, encKeySig} from the relay: "ok" (new
    key stored and pinned), "same", "rejected_key" (the stored key kept) or
    "unknown" (not a trusted phone). Blocking; call it off the event loop."""
    with mobile_pairing.trusted_lock():
        try:
            phones = mobile_pairing.load_trusted(strict=True)
        except mobile_pairing.TrustStoreUnreadable:
            return "unknown"  # nothing written: the pins stay as they are on disk
        phone = next((p for p in phones if p.get("phoneId") == phone_id), None)
        if phone is None:
            return "unknown"
        public = mobile_e2e.strict_b64url(phone.get("publicKey"), mobile_e2e.KEY_LEN)
        if public is None:
            return mobile_e2e.REJECTED_KEY
        current = phone if is_pinned(phone) else None
        verdict = mobile_e2e.check_phone_enc_key(own_device_id, phone_id, public, fields, current)
        if verdict == mobile_e2e.OK:
            phone["encKey"] = fields["encKey"]
            phone["encKeyAt"] = fields["encKeyAt"]
            phone["e2ePinned"] = True
            mobile_pairing.save_trusted(phones)
        elif verdict == mobile_e2e.REJECTED_KEY and current is not None:
            # Never the key itself: only that one was refused and the pin kept.
            log.warning("kept the pinned E2E key of phone %s: a registration did not check out", phone_id)
    return verdict


# ---- answers taken -------------------------------------------------------------


def is_answered(prompt_id: str, now_ms: int | None = None) -> bool:
    now = _now_ms() if now_ms is None else now_ms
    with _lock:
        at = _answered.get(prompt_id)
        return at is not None and (now - at <= ANSWERED_KEEP_MS or len(_answered) >= ANSWERED_MAX)


def take_answer(prompt_id: str, now_ms: int | None = None) -> bool:
    """True for the first valid answer to ``prompt_id``; False once one was
    taken (kept at least ANSWERED_KEEP_MS) or when the list is full of
    answers still inside that window."""
    now = _now_ms() if now_ms is None else now_ms
    with _lock:
        if prompt_id in _answered:
            return False
        while _answered:
            oldest_id, at = next(iter(_answered.items()))
            if now - at <= ANSWERED_KEEP_MS and len(_answered) < ANSWERED_MAX:
                break
            if now - at <= ANSWERED_KEEP_MS:
                return False
            del _answered[oldest_id]
        _answered[prompt_id] = now
    return True


def _reset_for_test() -> None:
    with _lock:
        _answered.clear()
