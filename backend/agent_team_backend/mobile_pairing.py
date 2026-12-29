"""Pairing a phone with this machine: a QR code, six digits, one button.

The desktop shows a QR code carrying a one-time code, this machine's id, its
public signing key and a nonce. The phone scans it, sends the code with its own
public key and nonce through the server, and both screens derive the same six
digits from both keys and both nonces. A person compares them and presses
"Trust this phone"; this machine then signs the phone's key so the phone can
tell the approval came from the machine whose key it scanned.

The key arrives at the phone through the camera, not through the server, so a
relay that swapped either key on the way would make the two screens disagree.

**What is deliberately not here.** Offers and pending requests live in memory
only: a backend that restarts has forgotten every half-finished exchange, the
same safe direction as ``device_pairing``. The trusted-phone list is a small JSON
file of public keys and names. No phone private key ever exists on this side,
and nothing in that file is a secret.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import threading
import time
import unicodedata
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from agent_team_backend import device_signing, mobile_e2e
from agent_team_backend.applog import app_data_dir
from agent_team_backend.osplat import is_content_error, secret_files

log = logging.getLogger(__name__)

#: How long a QR code can be redeemed. Long enough to find the phone and open
#: the app; short enough that a photo of the screen goes stale quickly.
OFFER_TTL_S = 300.0
#: How long a scanned request waits for somebody to compare the digits.
REQUEST_TTL_S = 300.0

_SAS_DOMAIN = b"navide/mobile-pair/v1"
_PROOF_DOMAIN = b"navide/mobile-proof/v1"
_PROOF_V2_DOMAIN = b"navide/mobile-proof/v2"
_SAS_V2_DOMAIN = b"navide/mobile-pair/v2"
_APPROVAL_V3_DOMAIN = "navide/mobile-approval/v3"
_APPROVAL_DOMAIN = "navide/mobile-approval/v1"
_APPROVAL_V2_DOMAIN = "navide/mobile-approval/v2"
_DISPATCH_DOMAIN = "navide/mobile-dispatch/v1"
_ANSWER_DOMAIN = "navide/mobile-answer/v1"
_ANSWER_V2_DOMAIN = "navide/mobile-answer/v2"
_SETTINGS_SET_DOMAIN = "navide/mobile-settings-set/v1"
_SETTINGS_ACTION_DOMAIN = "navide/mobile-settings-action/v1"
_CONFIRM_DOMAIN = "navide/mobile-confirm/v1"
#: An approval that names the items it carries out (protocol.md "Confirmation cards").
_CONFIRM_PICK_DOMAIN = "navide/mobile-confirm/v2"
_SETTINGS_VIEW_DOMAIN = "navide/mobile-settings-view/v1"
_SHARE_URL_DOMAIN = "navide/mobile-share-url/v1"
_SHARE_SEALED_DOMAIN = "navide/mobile-share-sealed/v1"
_UNPAIR_DOMAIN = "navide/mobile-unpair/v2"
_SIGNATURE_LEN = 64
_KEY_LEN = 32
_MAX_NAME = 80

TRUSTED_FILENAME = "mobile-phones.json"
#: Which "mobile:<name>" sender stands for which phone, and the msgKey each
#: phone last sent each pane, so replies survive a restart. No key, no token.
SENDERS_FILENAME = "mobile-senders.json"
#: Senders kept; the least recently used go first.
SENDERS_MAX = 200
#: Panes remembered per sender.
SENDER_PANES_MAX = 50

#: How far a phone frame's ``sentAt`` may be from this machine's clock.
MAX_SKEW_MS = 5 * 60 * 1000
#: The most text one dispatch may carry, in UTF-8 bytes.
MAX_DISPATCH_TEXT = 64 * 1024
#: How many signed phone frames are remembered for replay checks. Anything
#: older than MAX_SKEW_MS is refused as stale anyway, so this only has to
#: cover one skew window of traffic.
_SEEN_MAX = 4096


class MobilePairingError(Exception):
    """A request that cannot be acted on. Carries no key material."""


@dataclass
class Offer:
    code: str
    nonce: str
    code_hash: str
    expires_at: float


@dataclass
class PairRequest:
    request_id: str
    phone_key: str
    phone_nonce: str
    device_name: str
    code: str
    received_at: float
    expires_at: float
    #: Set once the server accepted the approval but saving the phone here
    #: failed: trusting again only retries the save, declining revokes it.
    phone_id: str = ""
    #: The phone id the server minted and the request's deadline (ms), both
    #: present only on a server that asks for a v2 approval signature.
    offered_phone_id: str = ""
    offered_expires_at: int = 0
    #: What this computer names this pairing (base64url, 16 random bytes),
    #: sent with the approval; the phone names it again when it unpairs.
    pairing_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "requestId": self.request_id,
            "deviceName": self.device_name,
            "code": self.code,
            "phoneKeyHash": phone_key_hash(self.phone_key),
            "saveFailed": bool(self.phone_id),
            "receivedAt": self.received_at,
            "expiresAt": self.expires_at,
        }


_lock = threading.Lock()
_offer: Offer | None = None
_requests: dict[str, PairRequest] = {}
#: Replay keys of accepted phone frames -> when they were accepted (ms).
_seen: OrderedDict[str, int] = OrderedDict()
#: The end-to-end path's replay list (plan 0-2-59_56ea32, 2.6): an entry is
#: kept 10 minutes (the +-5 minute window plus clock error) and never pushed
#: out sooner; 30 a minute x 10 minutes x 10 phones fits in the cap.
E2E_SEEN_KEEP_MS = 10 * 60 * 1000
E2E_SEEN_MAX = 4096
_seen_e2e: OrderedDict[str, int] = OrderedDict()


# ---- encoding and crypto -------------------------------------------------------


def b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def from_b64url(text: str) -> bytes:
    padded = text + "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii"))


def code_hash(code: str) -> str:
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def phone_key_hash(phone_key: str) -> str:
    """What a "Trust" confirmation is bound to, so one minted for this phone
    cannot approve a different key arriving under the same request id."""
    return hashlib.sha256(phone_key.encode("utf-8")).hexdigest()


def code_proof(code: str, phone_key: str, phone_nonce: str) -> str:
    """Proof that the requester read the QR code, without sending the code.

    HMAC keyed by the one-time code over the phone's key and nonce. Only this
    machine (which made the code) and the phone (which scanned it) can compute
    it, so a request made up anywhere in between is dropped.
    """
    digest = hmac.new(
        code.encode("utf-8"),
        _PROOF_DOMAIN + from_b64url(phone_key) + phone_nonce.encode("utf-8"),
        hashlib.sha256,
    ).digest()
    return b64url(digest)


def pairing_code(
    desktop_key: bytes, phone_key: bytes, desktop_nonce: str, phone_nonce: str
) -> str:
    """The six digits both screens show, derived from both keys and both nonces."""
    digest = hashlib.sha256(
        _SAS_DOMAIN
        + desktop_key
        + phone_key
        + desktop_nonce.encode("utf-8")
        + phone_nonce.encode("utf-8")
    ).digest()
    return f"{int.from_bytes(digest[:4], 'big') % 1_000_000:06d}"


def code_proof_v2(code: str, phone_key: str, phone_nonce: str, enc_key: str) -> str:
    """The proof for a redeem carrying e2e fields (plan 0-2-59_56ea32, 1.3):
    v1's, plus the phone's E2E key (raw 32 bytes) and the literal "e2e=1", so
    a relay that strips the fields or swaps the key fails it."""
    digest = hmac.new(
        code.encode("utf-8"),
        _PROOF_V2_DOMAIN + from_b64url(phone_key) + phone_nonce.encode("utf-8") + from_b64url(enc_key) + b"e2e=1",
        hashlib.sha256,
    ).digest()
    return b64url(digest)


def pairing_code_v2(
    desktop_key: bytes, phone_key: bytes, enc_key: bytes, desktop_nonce: str, phone_nonce: str
) -> str:
    """The six digits when both sides do E2E: v1's, with the phone's E2E key
    (raw 32 bytes) after the phone's key, so swapping it changes the digits."""
    digest = hashlib.sha256(
        _SAS_V2_DOMAIN
        + desktop_key
        + phone_key
        + enc_key
        + desktop_nonce.encode("utf-8")
        + phone_nonce.encode("utf-8")
    ).digest()
    return f"{int.from_bytes(digest[:4], 'big') % 1_000_000:06d}"


def approval_message_v3(
    device_id: str, phone_key: str, phone_nonce: str, phone_id: str, expires_at: int,
    enc_key: str, enc_key_at: int, desktop_enc_key: str, desktop_enc_key_at: int,
) -> bytes:
    """The v3 approval (1.3): the keys as base64url text, the times in decimal,
    one per line in the spec's order."""
    return "\n".join([
        _APPROVAL_V3_DOMAIN, device_id, phone_key, phone_nonce, phone_id, str(expires_at),
        enc_key, str(enc_key_at), desktop_enc_key, str(desktop_enc_key_at),
    ]).encode("utf-8")


def approval_message(device_id: str, phone_key: str, phone_nonce: str) -> bytes:
    """The exact bytes this machine signs when somebody presses "Trust"."""
    return f"{_APPROVAL_DOMAIN}\n{device_id}\n{phone_key}\n{phone_nonce}".encode("utf-8")


def approval_message_v2(
    device_id: str, phone_id: str, phone_key: str, phone_nonce: str, expires_at: int
) -> bytes:
    """The v2 approval: also binds the phone id the server minted and the
    request's deadline, so an approval cannot be replayed onto another phone
    id or after it ran out."""
    return (
        f"{_APPROVAL_V2_DOMAIN}\n{device_id}\n{phone_id}\n{phone_key}\n{phone_nonce}\n{expires_at}"
    ).encode("utf-8")


def desktop_key_raw() -> bytes:
    return base64.b64decode(device_signing.public_key())


def sign_approval(device_id: str, phone_key: str, phone_nonce: str) -> str:
    """This machine's Ed25519 signature over the approval, base64url."""
    try:
        signature = device_signing.private_key().sign(
            approval_message(device_id, phone_key, phone_nonce)
        )
    except Exception as exc:  # noqa: BLE001 - never leak the reason
        raise device_signing.SigningError("could not sign") from exc
    return b64url(signature)


def sign_approval_v2(
    device_id: str, phone_id: str, phone_key: str, phone_nonce: str, expires_at: int
) -> str:
    try:
        signature = device_signing.private_key().sign(
            approval_message_v2(device_id, phone_id, phone_key, phone_nonce, expires_at)
        )
    except Exception as exc:  # noqa: BLE001 - never leak the reason
        raise device_signing.SigningError("could not sign") from exc
    return b64url(signature)


def _valid_phone_key(value: Any) -> bool:
    if not isinstance(value, str) or not value:
        return False
    try:
        return len(from_b64url(value)) == _KEY_LEN
    except (ValueError, TypeError):
        return False


# ---- offers ----------------------------------------------------------------------


def _purge(now: float) -> None:
    global _offer
    if _offer is not None and _offer.expires_at <= now:
        _offer = None
    # An approved request whose save failed stays until somebody retries or
    # declines it: expiring it would leave the server trusting a phone this
    # machine no longer lists.
    for request_id in [r for r, req in _requests.items() if req.expires_at <= now and not req.phone_id]:
        _requests.pop(request_id, None)


def create_offer() -> Offer:
    """A fresh offer, replacing any earlier one: one QR code on screen at a time."""
    global _offer
    code = secrets.token_urlsafe(16)
    offer = Offer(
        code=code,
        nonce=secrets.token_urlsafe(16),
        code_hash=code_hash(code),
        expires_at=time.time() + OFFER_TTL_S,
    )
    with _lock:
        _offer = offer
    return offer


def cancel_offer(offer: Offer) -> None:
    global _offer
    with _lock:
        if _offer is offer:
            _offer = None


def active_offer() -> Offer | None:
    with _lock:
        _purge(time.time())
        return _offer


#: The longest computer name a QR code carries.
OFFER_NAME_MAX = 64


def offer_name(name: str) -> str:
    """The computer's name as the QR code carries it (protocol.md, Pairing
    step 1): every whitespace character (newline and tab included) becomes a
    space, other control (Cc) and format (Cf, bidi) characters are dropped,
    whitespace is collapsed and trimmed, and the rest is cut to
    OFFER_NAME_MAX code points and trimmed at the end again."""
    spaced = "".join(" " if ch.isspace() else ch for ch in name)
    kept = "".join(ch for ch in spaced if unicodedata.category(ch) not in ("Cc", "Cf"))
    return " ".join(kept.split())[:OFFER_NAME_MAX].rstrip()


def offer_text(device_id: str, offer: Offer, desktop_key: bytes, name: str = "", *, protocol: int) -> str:
    """What the QR code says. Read by the phone's ``parseOffer``. ``name`` is
    the computer's name, shown on the phone; ``protocol`` is this computer's
    ``mobileProtocol``, so the phone can tell before it pairs whether Navide
    here is new enough. Neither proves anything."""
    fields = [
        ("v", "1"),
        ("d", device_id),
        ("k", b64url(desktop_key)),
        ("n", offer.nonce),
        ("c", offer.code),
        ("p", str(protocol)),
    ]
    shown = offer_name(name)
    if shown:
        fields.append(("name", shown))
    return f"navide://pair?{urlencode(fields)}"


# ---- requests --------------------------------------------------------------------


def receive_request(payload: Any, desktop_key: bytes) -> PairRequest | None:
    """A phone redeemed a code. Kept only when it matches the live offer.

    The offer is single use: the first matching request consumes it, so a
    second phone holding the same photo of the screen gets nothing. The
    request must also carry ``code_proof`` for its own key and nonce: the code
    hash alone is what the relay holds, and is not proof of a scan.
    """
    global _offer
    if not isinstance(payload, dict):
        return None
    request_id = str(payload.get("requestId") or "")
    hashed = str(payload.get("codeHash") or "")
    phone_key = payload.get("phoneKey")
    phone_nonce = payload.get("phoneNonce")
    proof = payload.get("proof")
    if not request_id or not hashed or not _valid_phone_key(phone_key):
        return None
    if not isinstance(phone_nonce, str) or not phone_nonce:
        return None
    if not isinstance(proof, str) or not proof:
        return None
    device_name = str(payload.get("deviceName") or "").strip()[:_MAX_NAME]
    # v2 only when both are there: one without the other is signed as v1.
    offered_phone_id = payload.get("phoneId")
    offered_expires_at = payload.get("expiresAt")
    if not (
        isinstance(offered_phone_id, str)
        and offered_phone_id
        and _is_int(offered_expires_at)
        and offered_expires_at > 0
    ):
        offered_phone_id, offered_expires_at = "", 0
    now = time.time()
    with _lock:
        _purge(now)
        offer = _offer
        if offer is None or not secrets.compare_digest(offer.code_hash, hashed):
            return None
        if not hmac.compare_digest(code_proof(offer.code, phone_key, phone_nonce), proof):
            return None
        # A request id already waiting is never replaced: a second request
        # under the same id would swap the key behind a card already on screen.
        if request_id in _requests:
            return None
        _offer = None
        request = PairRequest(
            request_id=request_id,
            phone_key=phone_key,
            phone_nonce=phone_nonce,
            device_name=device_name,
            code=pairing_code(desktop_key, from_b64url(phone_key), offer.nonce, phone_nonce),
            received_at=now,
            expires_at=now + REQUEST_TTL_S,
            offered_phone_id=offered_phone_id,
            offered_expires_at=offered_expires_at,
        )
        _requests[request_id] = request
    return request


def get_request(request_id: str) -> PairRequest | None:
    with _lock:
        _purge(time.time())
        return _requests.get(request_id)


def take_request(request_id: str) -> PairRequest | None:
    with _lock:
        _purge(time.time())
        return _requests.pop(request_id, None)


def pending_requests() -> list[PairRequest]:
    with _lock:
        _purge(time.time())
        return sorted(_requests.values(), key=lambda r: r.received_at)


# ---- trusted phones --------------------------------------------------------------


def trusted_path() -> Path:
    return app_data_dir() / TRUSTED_FILENAME


class TrustStoreUnreadable(Exception):
    """The trusted-phone list is there but could not be read. ``corrupt`` when
    its content is broken; otherwise the read failed (EMFILE, EACCES, DPAPI)
    and the next read may well succeed."""

    def __init__(self, path: str, corrupt: bool) -> None:
        super().__init__(path)
        self.corrupt = corrupt


def load_trusted(strict: bool = False) -> list[dict[str, Any]]:
    """The trusted phones. A list that is there but unreadable reads as none,
    or with ``strict`` raises TrustStoreUnreadable: the phones' end-to-end
    paths never take it as "no phone, no pin" (plan 0-2-59_56ea32, note g).
    Never cached: the next call reads the file again."""
    path = trusted_path()
    try:
        raw = json.loads(secret_files.read_private(path).decode("utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        log.warning("trusted phone list %s is unreadable (%s)", path, exc)
        if strict:
            raise TrustStoreUnreadable(str(path), corrupt=is_content_error(exc)) from exc
        return []
    phones = raw.get("phones") if isinstance(raw, dict) else None
    if strict and not isinstance(phones, list):
        raise TrustStoreUnreadable(str(path), corrupt=True)
    return [p for p in phones if isinstance(p, dict) and p.get("phoneId")] if isinstance(phones, list) else []


def _save_trusted(phones: list[dict[str, Any]]) -> None:
    payload = json.dumps({"version": 1, "phones": phones}, ensure_ascii=False)
    secret_files.write_private(trusted_path(), payload.encode("utf-8"))


def trusted_lock() -> threading.Lock:
    """The lock add_trusted and remove_trusted hold, for a read-modify-write
    of one phone's entry elsewhere (mobile_e2e_state)."""
    return _lock


def save_trusted(phones: list[dict[str, Any]]) -> None:
    """Write the trusted list; the caller holds trusted_lock()."""
    _save_trusted(phones)


def new_pairing_id() -> str:
    return b64url(secrets.token_bytes(16))


def _load_trusted_for_write() -> list[dict[str, Any]]:
    """The list as load_trusted reads it, for a write that replaces it. A file
    whose content is broken is first kept aside as <name>.unreadable-<ms>,
    never overwritten, and the write goes on as before. A read that merely
    failed raises: nothing is replaced, and the next try reads it again."""
    try:
        return load_trusted(strict=True)
    except TrustStoreUnreadable as exc:
        if not exc.corrupt:
            raise
        path = trusted_path()
        aside = path.with_name(f"{path.name}.unreadable-{int(time.time() * 1000)}")
        try:
            os.replace(path, aside)
        except OSError as exc:
            log.warning("could not keep the unreadable trusted phone list aside (%s)", type(exc).__name__)
            raise
        log.warning("kept the unreadable trusted phone list aside as %s", aside.name)
        secret_files.write_private(rebuilt_path(), b"{}")
        return []


def rebuilt_path() -> Path:
    """Present while the user has not yet been told the list was rebuilt."""
    return trusted_path().with_name(f"{trusted_path().name}.rebuilt")


def trust_rebuilt() -> bool:
    return rebuilt_path().exists()


def dismiss_trust_rebuilt() -> None:
    rebuilt_path().unlink(missing_ok=True)


def add_trusted(phone_id: str, device_name: str, public_key: str, pairing_id: str = "") -> dict[str, Any]:
    with _lock:
        phones = [p for p in _load_trusted_for_write() if p.get("phoneId") != phone_id]
        entry = {
            "phoneId": phone_id,
            "deviceName": device_name,
            "publicKey": public_key,
            "pairedAt": time.time(),
            "pairingId": pairing_id,
        }
        phones.append(entry)
        _save_trusted(phones)
    return entry


def remove_trusted(phone_id: str) -> bool:
    with _lock:
        phones = _load_trusted_for_write()
        kept = [p for p in phones if p.get("phoneId") != phone_id]
        senders = load_senders()
        remaining = {s: e for s, e in senders.items() if e["phoneId"] != phone_id}
        if len(remaining) != len(senders):
            _write_senders(remaining)
        if len(kept) == len(phones):
            return False
        _save_trusted(kept)
    return True


# ---- reply senders ----------------------------------------------------------------


def senders_path() -> Path:
    return trusted_path().parent / SENDERS_FILENAME


def load_senders() -> dict[str, dict[str, Any]]:
    """sender -> {"phoneId", "lastMsgKeys": {pane_id: msgKey}}, oldest first."""
    try:
        raw = json.loads(secret_files.read_private(senders_path()).decode("utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        log.warning("phone sender list %s is unreadable (%s)", senders_path(), exc)
        return {}
    rows = raw.get("senders") if isinstance(raw, dict) else None
    out: dict[str, dict[str, Any]] = {}
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        sender, phone_id, keys = row.get("sender"), row.get("phoneId"), row.get("lastMsgKeys")
        if isinstance(sender, str) and sender and isinstance(phone_id, str) and phone_id:
            last = {str(k): str(v) for k, v in keys.items()} if isinstance(keys, dict) else {}
            out[sender] = {"phoneId": phone_id, "lastMsgKeys": last}
    return out


def _write_senders(senders: dict[str, dict[str, Any]]) -> None:
    rows = [
        {
            "sender": sender,
            "phoneId": entry["phoneId"],
            "lastMsgKeys": dict(list(entry["lastMsgKeys"].items())[-SENDER_PANES_MAX:]),
        }
        for sender, entry in list(senders.items())[-SENDERS_MAX:]
    ]
    payload = json.dumps({"version": 1, "senders": rows}, ensure_ascii=False)
    secret_files.write_private(senders_path(), payload.encode("utf-8"))


def save_senders(senders: dict[str, dict[str, Any]]) -> None:
    """Write the list, capped and without phones no longer trusted (a copy
    read before a removal must not bring them back); ``senders`` is trimmed
    to what was kept."""
    with _lock:
        trusted = {p["phoneId"] for p in load_trusted()}
        for sender in [s for s, e in senders.items() if e["phoneId"] not in trusted]:
            del senders[sender]
        for sender in list(senders)[:-SENDERS_MAX]:
            del senders[sender]
        _write_senders(senders)


# ---- signed phone frames (v2) ----------------------------------------------------


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def sha256hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def dispatch_message(
    msg_key: str, phone_id: str, device_id: str, workspace: str, pane_name: str,
    mode: str, sent_at: int, text: str,
) -> bytes:
    """The exact bytes a phone signs to send text to a pane."""
    return "\n".join(
        [_DISPATCH_DOMAIN, msg_key, phone_id, device_id, workspace, pane_name, mode,
         str(sent_at), sha256hex(text)]
    ).encode("utf-8")


def answer_message(
    prompt_id: str, phone_id: str, device_id: str, option_id: str, sent_at: int, text: str
) -> bytes:
    """The exact bytes a phone signs to answer a pane's prompt."""
    return "\n".join(
        [_ANSWER_DOMAIN, prompt_id, phone_id, device_id, option_id, str(sent_at), sha256hex(text)]
    ).encode("utf-8")


def answer_message_v2(
    prompt_id: str, phone_id: str, device_id: str, choice: str, option_ids: list[str],
    sent_at: int, payload_text: str, digest: str,
) -> bytes:
    """The v2 answer: also binds the kind of answer and the prompt as the
    phone displayed it (``prompt_digest``)."""
    return "\n".join(
        [_ANSWER_V2_DOMAIN, prompt_id, phone_id, device_id, choice, ",".join(option_ids),
         str(sent_at), sha256hex(payload_text), digest]
    ).encode("utf-8")


def enc(value: str | None) -> str:
    """One display field of a digest suffix (protocol.md "card/v1"): its UTF-8
    byte length, ":", then the text; "-" when it was not sent."""
    return "-" if value is None else f"{len(value.encode('utf-8'))}:{value}"


def _bit(value: Any) -> str:
    return "1" if value is True else "0"


def _sent_str(obj: dict[str, Any], key: str) -> str | None:
    value = obj.get(key)
    return value if isinstance(value, str) else None


def _warning_fields(obj: dict[str, Any]) -> str:
    warning = obj.get("warning") if isinstance(obj.get("warning"), dict) else {}
    return enc(_sent_str(warning, "tone")) + enc(_sent_str(warning, "text"))


def card_digest_suffix(payload: dict[str, Any]) -> str:
    """What a prompt's ``card`` and ``moreOptions`` add to its digest input,
    or "" when it has neither (the digest stays what it always was)."""
    if "card" not in payload and "moreOptions" not in payload:
        return ""
    card = payload.get("card") if isinstance(payload.get("card"), dict) else {}
    notes = [n for n in card.get("notes") or [] if isinstance(n, str)]
    more = payload.get("moreOptions") or []
    return (
        "\ncard/v1\n" + enc(_sent_str(card, "title")) + enc(_sent_str(card, "reason"))
        + enc(_sent_str(card, "destination")) + _warning_fields(card)
        + f"{len(notes)}:" + "".join(enc(n) for n in notes)
        + enc(_sent_str(card, "allowLabel")) + enc(_sent_str(card, "rejectLabel")) + _bit(card.get("destructive"))
        + f"{len(more)}:" + "".join(enc(o["id"]) + enc(o["label"]) for o in more)
        + enc(_sent_str(card, "subject"))
    )


#: A confirm card's wording fields: any of them sent puts the wording in the digest.
CONFIRM_WORDING_KEYS = ("warning", "approveLabel", "rejectLabel", "approveLabelTemplate", "requestedBy",
                        "destination")


def confirm_wording_suffix(wording: dict[str, Any], destructive: bool) -> str:
    """What a confirm card's wording adds to its digest input, or "" when it
    has none (``destructive`` alone adds nothing)."""
    if not any(k in wording for k in CONFIRM_WORDING_KEYS):
        return ""
    return (
        "\nconfirm-wording/v1\n" + _warning_fields(wording)
        + "".join(enc(_sent_str(wording, k)) for k in CONFIRM_WORDING_KEYS[1:]) + _bit(destructive)
    )


def prompt_digest(payload: dict[str, Any]) -> str:
    """What a v2 answer binds: the published prompt's title, body, options,
    answer modes and card, exactly as they went to the phone."""
    flags = "".join(
        "1" if payload.get(k) else "0" for k in ("multiSelect", "allowText", "allowKeys")
    )
    options = "\n".join(f"{o['id']}\t{o['label']}" for o in payload.get("options") or [])
    return sha256hex(
        f"{payload.get('title', '')}\n{payload.get('body', '')}\n{options}\n{flags}" + card_digest_suffix(payload)
    )


def settings_set_message(
    req_id: str, phone_id: str, device_id: str, item_id: str, row_id: str, sent_at: int,
    value_json: str,
) -> bytes:
    """The exact bytes a phone signs to change a setting; ``value_json`` is
    hashed as sent, never re-serialized."""
    return "\n".join(
        [_SETTINGS_SET_DOMAIN, req_id, phone_id, device_id, item_id, row_id, str(sent_at),
         sha256hex(value_json)]
    ).encode("utf-8")


def settings_action_message(
    req_id: str, phone_id: str, device_id: str, action_id: str, row_id: str, sent_at: int,
    args_json: str,
) -> bytes:
    """The exact bytes a phone signs to run a settings action."""
    return "\n".join(
        [_SETTINGS_ACTION_DOMAIN, req_id, phone_id, device_id, action_id, row_id, str(sent_at),
         sha256hex(args_json)]
    ).encode("utf-8")


def unpair_message(req_id: str, phone_id: str, device_id: str, pairing_id: str, sent_at: int) -> bytes:
    """The exact bytes a phone signs to end one pairing with this computer."""
    return "\n".join([_UNPAIR_DOMAIN, req_id, phone_id, device_id, pairing_id, str(sent_at)]).encode("utf-8")


def settings_view_message(verb: str, device_id: str, phone_id: str, req_id: str, body: str) -> bytes:
    """The exact bytes this computer signs over a settings view it sends one
    phone; ``req_id`` is "" for ``mobile.settings.changed``. The phone's id is
    in it, so a view for one phone is never taken by another."""
    return "\n".join([_SETTINGS_VIEW_DOMAIN, verb, device_id, phone_id, req_id, sha256hex(body)]).encode("utf-8")


def sign_settings_view(verb: str, device_id: str, phone_id: str, req_id: str, body: str) -> str:
    """This machine's Ed25519 signature over a settings view, base64url: the
    key the phone pinned from the pairing link."""
    try:
        signature = device_signing.private_key().sign(
            settings_view_message(verb, device_id, phone_id, req_id, body))
    except Exception as exc:  # noqa: BLE001 - never leak the reason
        raise device_signing.SigningError("could not sign") from exc
    return b64url(signature)


def share_url_info(req_id: str, phone_id: str, device_id: str) -> bytes:
    return f"{_SHARE_URL_DOMAIN}\n{req_id}\n{phone_id}\n{device_id}".encode("utf-8")


def _share_url_key(shared: bytes, epk: bytes, reply_key: bytes, info: bytes) -> bytes:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    return HKDF(algorithm=hashes.SHA256(), length=32, salt=epk + reply_key, info=info).derive(shared)


def sealed_share_message(device_id: str, phone_id: str, req_id: str, reply_key: str, epk: str, nonce: str,
                         ct: bytes) -> bytes:
    """The exact bytes this computer signs over a sealed link: without the
    signature a relay, which sees the public ``reply_key``, could seal its own."""
    return "\n".join([_SHARE_SEALED_DOMAIN, device_id, phone_id, req_id, reply_key, epk, nonce,
                      hashlib.sha256(ct).hexdigest()]).encode("utf-8")


def seal_share_url(url: str, reply_key: str, req_id: str, phone_id: str, device_id: str) -> dict[str, str]:
    """``url`` sealed to the phone's one-request X25519 key and signed with the
    pairing key (protocol.md "Creating a share link"): {epk, nonce, ct, sig},
    base64url. The one-time private key is dropped on return; ValueError for a
    bad ``reply_key``, device_signing.SigningError when it cannot sign."""
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    try:
        peer_raw = from_b64url(reply_key)
        peer = X25519PublicKey.from_public_bytes(peer_raw)
    except Exception as exc:  # noqa: BLE001 - malformed key
        raise ValueError("bad reply key") from exc
    mine = X25519PrivateKey.generate()
    epk = mine.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    info = share_url_info(req_id, phone_id, device_id)
    key = _share_url_key(mine.exchange(peer), epk, peer_raw, info)
    nonce = secrets.token_bytes(12)
    ct = AESGCM(key).encrypt(nonce, url.encode("utf-8"), info)
    sealed = {"epk": b64url(epk), "nonce": b64url(nonce), "ct": b64url(ct)}
    message = sealed_share_message(device_id, phone_id, req_id, reply_key, sealed["epk"], sealed["nonce"], ct)
    try:
        sealed["sig"] = b64url(device_signing.private_key().sign(message))
    except Exception as exc:  # noqa: BLE001 - never leak the reason
        raise device_signing.SigningError("could not sign") from exc
    return sealed


def is_share_link(url: str) -> bool:
    """https, host exactly the share site's (share_links.SHARE_BASE), path under /s/."""
    from urllib.parse import urlsplit

    from .share_links import SHARE_BASE

    try:
        got, base = urlsplit(url), urlsplit(SHARE_BASE)
        port = got.port
    except ValueError:
        return False
    return (got.scheme == "https" and got.netloc == base.netloc and port is None
            and got.path.startswith("/s/"))


def open_share_url(sealed: dict[str, str], reply_private: bytes, req_id: str, phone_id: str, device_id: str,
                   computer_key: bytes) -> str | None:
    """The phone's side, for tests and the reference: the signature checked
    against the pinned ``computer_key`` first, then opened, then kept only as
    a share-site link. None (dropped) when anything fails."""
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    try:
        mine = X25519PrivateKey.from_private_bytes(reply_private)
        reply_key = mine.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
        ct = from_b64url(sealed["ct"])
        message = sealed_share_message(device_id, phone_id, req_id, b64url(reply_key), sealed["epk"],
                                       sealed["nonce"], ct)
        Ed25519PublicKey.from_public_bytes(computer_key).verify(from_b64url(sealed["sig"]), message)
        epk = from_b64url(sealed["epk"])
        info = share_url_info(req_id, phone_id, device_id)
        key = _share_url_key(mine.exchange(X25519PublicKey.from_public_bytes(epk)), epk, reply_key, info)
        url = AESGCM(key).decrypt(from_b64url(sealed["nonce"]), ct, info).decode("utf-8")
    except Exception:  # noqa: BLE001 - every failure is a drop
        return None
    return url if is_share_link(url) else None


def confirm_digest(title: str, body: str, items: list[dict[str, str]], expires_at: int,
                   wording: dict[str, Any] | None = None, destructive: bool = False) -> str:
    """What a confirmation answer binds: the card exactly as it went to the
    phone, its wording fields (``wording``, wire names) included."""
    joined = "\n".join(f"{i['id']}\t{i['label']}" for i in items)
    return sha256hex(f"{title}\n{body}\n{joined}\n{expires_at}" + confirm_wording_suffix(wording or {}, destructive))


def confirm_message(
    confirm_id: str, phone_id: str, device_id: str, decision: str, sent_at: int, digest: str,
    selected: list[str] | None = None,
) -> bytes:
    """The exact bytes a phone signs to answer a confirmation card; with
    ``selected`` (the ticked item ids, in the order sent) an approval of those
    items alone."""
    if selected is None:
        return "\n".join(
            [_CONFIRM_DOMAIN, confirm_id, phone_id, device_id, decision, str(sent_at), digest]
        ).encode("utf-8")
    return "\n".join(
        [_CONFIRM_PICK_DOMAIN, confirm_id, phone_id, device_id, decision, str(sent_at), digest, ",".join(selected)]
    ).encode("utf-8")


def _strict_signature(sig: Any) -> bytes | None:
    """The 64 signature bytes of a canonical unpadded base64url string, or None.
    Anything else (padding, other alphabets, trailing bits) is not one."""
    if not isinstance(sig, str) or not sig:
        return None
    try:
        raw = base64.b64decode(sig + "=" * (-len(sig) % 4), altchars=b"-_", validate=True)
    except (ValueError, TypeError):
        return None
    if len(raw) != _SIGNATURE_LEN or b64url(raw) != sig:
        return None
    return raw


def trusted_phone(phone_id: str, strict: bool = False) -> dict[str, Any] | None:
    if not phone_id:
        return None
    return next((p for p in load_trusted(strict) if p.get("phoneId") == phone_id), None)


def check_signed(
    phone_id: str, device_id: str, own_device_id: str, sent_at: Any, sig: Any,
    message: bytes, replay_key: str,
) -> str:
    """Why a signed phone frame is refused, or "" when it is accepted.

    The replay key is remembered only once the signature checked out, so
    nobody without the phone's key can use up a key the phone will send.
    Blocking (reads the trusted list); call it off the event loop.
    """
    phone = trusted_phone(phone_id)
    raw_sig = _strict_signature(sig)
    if phone is None or device_id != own_device_id or raw_sig is None:
        return "bad_signature"
    try:
        Ed25519PublicKey.from_public_bytes(from_b64url(str(phone.get("publicKey") or ""))).verify(
            raw_sig, message
        )
    except (InvalidSignature, ValueError, TypeError):
        return "bad_signature"
    now_ms = int(time.time() * 1000)
    if not _is_int(sent_at) or abs(now_ms - sent_at) > MAX_SKEW_MS:
        return "stale"
    with _lock:
        for key in [k for k, at in _seen.items() if now_ms - at > MAX_SKEW_MS]:
            del _seen[key]
        if replay_key in _seen:
            return "replay"
        _seen[replay_key] = now_ms
        while len(_seen) > _SEEN_MAX:
            _seen.popitem(last=False)
    return ""


def check_clock(sent_at: Any) -> str:
    """"bad_signature" (stamped more than 10 minutes ahead), "stale" or ""."""
    now_ms = int(time.time() * 1000)
    if not _is_int(sent_at):
        return "stale"
    if mobile_e2e.too_far_ahead(sent_at, now_ms):
        return "bad_signature"
    return "stale" if abs(now_ms - sent_at) > MAX_SKEW_MS else ""


def check_fresh(sent_at: Any, replay_key: str) -> str:
    """The clock and replay steps for a frame whose signature mobile_e2e
    already checked: check_clock's answers, "replay" or "". An entry is kept
    from max(now, sent_at)."""
    late = check_clock(sent_at)
    if late:
        return late
    now_ms = int(time.time() * 1000)
    with _lock:
        for key in [k for k, at in _seen_e2e.items() if now_ms - at > E2E_SEEN_KEEP_MS]:
            del _seen_e2e[key]
        if replay_key in _seen_e2e:
            return "replay"
        if len(_seen_e2e) >= E2E_SEEN_MAX:
            # Everything left is inside the window (older ones went above):
            # never pushed out early, so the new one is refused instead.
            return "replay"
        _seen_e2e[replay_key] = max(now_ms, sent_at)
    return ""


def check_unpair(
    phone_id: str, device_id: str, own_device_id: str, req_id: str, pairing_id: Any, sent_at: Any, sig: Any,
) -> str:
    """Why a phone's ``mobile.unpair`` is refused, or "" when it is accepted.

    No clock is compared (the relay holds the frame until this computer
    connects): the frame names the pairing it ends, and only the phone's
    current pairing is ended, so one from an earlier pairing never removes a
    later one, even under the same phoneId and key. A phone paired before
    pairing ids existed has none stored and is never matched. Blocking; call
    it off the event loop.
    """
    phone = trusted_phone(phone_id)
    raw_sig = _strict_signature(sig)
    if (phone is None or device_id != own_device_id or raw_sig is None or not _is_int(sent_at)
            or not isinstance(pairing_id, str) or not pairing_id):
        return "bad_signature"
    try:
        Ed25519PublicKey.from_public_bytes(from_b64url(str(phone.get("publicKey") or ""))).verify(
            raw_sig, unpair_message(req_id, phone_id, device_id, pairing_id, sent_at)
        )
    except (InvalidSignature, ValueError, TypeError):
        return "bad_signature"
    stored = phone.get("pairingId")
    if not isinstance(stored, str) or not stored or not hmac.compare_digest(stored, pairing_id):
        return "other_pairing"
    replay_key = f"unpair:{phone_id}:{req_id}"
    with _lock:
        if replay_key in _seen:
            return "replay"
        _seen[replay_key] = int(time.time() * 1000)
        while len(_seen) > _SEEN_MAX:
            _seen.popitem(last=False)
    return ""


def _reset_for_test() -> None:
    global _offer
    with _lock:
        _offer = None
        _requests.clear()
        _seen.clear()
        _seen_e2e.clear()
