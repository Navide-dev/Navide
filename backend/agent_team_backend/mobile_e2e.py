"""End-to-end encryption between this computer and its paired phones.

Prompts (``mobile.prompt``) and replies (``mobile.reply``) go desktop to phone
("d2p"); dispatches (``mobile.dispatch``) and prompt answers
(``mobile.prompt.answer``) go phone to desktop ("p2d"). So do confirmation
cards and the settings frames, both ways (``SETTINGS_KINDS``). Each message is sealed
to the recipient's long-term X25519 "E2E key" with a one-time X25519 key:
HKDF-SHA256 then AES-256-GCM, and signed with Ed25519 (the desktop's
``device_signing`` key for d2p, the pairing's ``phoneKey`` for p2d). The relay
sees routing fields and the ciphertext length only.

Spec: plan 0-2-59_56ea32, sections 1.4, 1.5 and 2. Every check here is
mirrored by the shared vectors in apps/docs/mobile/vectors/mobile-e2e-v1.json,
which the phones and the server run byte for byte, so a change to anything
below is a protocol change: regenerate the vectors and have them reviewed.
The cards' and settings' kinds have a file of their own,
mobile-e2e-settings-v1.json.

Nothing in this module logs or stores key material or plaintext. Private keys
are passed in by the caller and never kept.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

VERSION = 1

D2P = "d2p"
P2D = "p2d"

#: The direction each kind travels in; a kind on the wrong side is refused.
DIRECTION = {"prompt": D2P, "reply": D2P, "dispatch": P2D, "answer": P2D}

#: Confirmation cards and settings (protocol.md "Sealed cards and settings"):
#: each kind is its frame's type without "mobile.".
SETTINGS_KINDS = {
    "confirm": D2P,
    "confirm.answer.result": D2P,
    "settings.catalog": D2P,
    "settings.values": D2P,
    "settings.changed": D2P,
    "settings.set.result": D2P,
    "settings.action.result": D2P,
    "confirm.answer": P2D,
    "settings.get": P2D,
    "settings.set": P2D,
    "settings.action": P2D,
}
DIRECTION.update(SETTINGS_KINDS)

#: The largest inner JSON, in UTF-8 bytes, a sender seals (5.1).
INNER_MAX = {"prompt": 24 * 1024, "reply": 64 * 1024 + 256, "dispatch": 64 * 1024 + 256, "answer": 9 * 1024}
#: The relay counts the whole sealed frame: 256 KiB for the catalog, 16 KiB
#: for the rest. Sealed text is a third longer, and the fields beside it count.
INNER_MAX.update({kind: 190 * 1024 if kind == "settings.catalog" else 11 * 1024 for kind in SETTINGS_KINDS})

KEY_LEN = 32
NONCE_LEN = 12
KID_LEN = 8
SIG_LEN = 64
TAG_LEN = 16
#: The shortest ciphertext: the inner "{}" (2 bytes) plus the tag.
CT_MIN = 2 + TAG_LEN

#: Ed25519's group order: a signature whose S is not below it is not canonical.
_ED25519_L = 2**252 + 27742317777372353535851937790883648493
_SAFE_INT_MAX = 2**53 - 1

#: libsodium's X25519 small-order blocklist (crypto_scalarmult_curve25519's
#: has_small_order): the top bit of the last byte is ignored when comparing.
_SMALL_ORDER = tuple(
    bytes.fromhex(h)
    for h in (
        "0000000000000000000000000000000000000000000000000000000000000000",
        "0100000000000000000000000000000000000000000000000000000000000000",
        "e0eb7a7c3b41b8ae1656e3faf19fc46ada098deb9c32b1fd866205165f49b800",
        "5f9c95bca3508c24b1d0b1559c83ef5b04445cc4581c8e86d8224eddd09f1157",
        "ecffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff7f",
        "edffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff7f",
        "eeffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff7f",
    )
)

_ENC_KEY_PHONE_DOMAIN = "navide/mobile-e2e/v1/enc-key/phone"
_ENC_KEY_DESKTOP_DOMAIN = "navide/mobile-e2e/v1/enc-key/desktop"

# Reasons, as the result frames carry them (2.7).
OK = "ok"
BAD_SIGNATURE = "bad_signature"
STALE_KEY = "e2e_stale_key"
OPEN_FAILED = "e2e_open_failed"
TOO_LARGE = "too_large"
PLAINTEXT_DOWNGRADE = "plaintext_downgrade"
REJECTED_KEY = "rejected_key"
#: It came unsealed, or there is no key to seal the answer with.
E2E_REQUIRED = "e2e_required"


class TooLarge(ValueError):
    """The inner JSON is over the kind's limit: the sender refuses to send it."""


# ---- encoding --------------------------------------------------------------------


def b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def strict_b64url(text: Any, size: int | None = None) -> bytes | None:
    """The bytes of a canonical unpadded base64url string, or None.

    No padding, no other alphabet, no stray bits: decoding and encoding again
    must give the same string. ``size`` is the exact decoded length wanted.
    """
    if not isinstance(text, str) or not text or len(text) % 4 == 1:
        return None
    try:
        raw = base64.b64decode(text + "=" * (-len(text) % 4), altchars=b"-_", validate=True)
    except (ValueError, TypeError):
        return None
    if b64url(raw) != text or (size is not None and len(raw) != size):
        return None
    return raw


def sha256hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def is_small_order(public: bytes) -> bool:
    if len(public) != KEY_LEN:
        return True
    masked = public[:31] + bytes([public[31] & 0x7F])
    return any(secrets.compare_digest(masked, bad) for bad in _SMALL_ORDER)


def strict_enc_key(text: Any) -> bytes | None:
    """An X25519 public key (43 characters) that is not a small-order point."""
    raw = strict_b64url(text, KEY_LEN)
    return None if raw is None or is_small_order(raw) else raw


def _canonical_signature(text: Any) -> bytes | None:
    raw = strict_b64url(text, SIG_LEN)
    if raw is None or int.from_bytes(raw[32:], "little") >= _ED25519_L:
        return None
    return raw


def verify_strict(public: bytes, signature: Any, message: bytes) -> bool:
    """Ed25519, strict: canonical encoding and S below the group order, as
    mobile_pairing._strict_signature, then the library's own check."""
    raw = _canonical_signature(signature)
    if raw is None or len(public) != KEY_LEN:
        return False
    try:
        Ed25519PublicKey.from_public_bytes(public).verify(raw, message)
    except (InvalidSignature, ValueError, TypeError):
        return False
    return True


def is_epoch_ms(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 < value <= _SAFE_INT_MAX


def kid(enc_key: bytes) -> str:
    """The first 8 bytes of SHA-256 over the raw public key, base64url (11)."""
    return b64url(hashlib.sha256(enc_key).digest()[:KID_LEN])


def x25519_public(private: bytes) -> bytes:
    return (
        X25519PrivateKey.from_private_bytes(private)
        .public_key()
        .public_bytes(Encoding.Raw, PublicFormat.Raw)
    )


# ---- domains, AAD, key ---------------------------------------------------------


def info(direction: str, kind: str) -> bytes:
    return f"navide/mobile-e2e/v1/key/{direction}\n{kind}".encode("utf-8")


def _sig_domain(direction: str) -> str:
    return f"navide/mobile-e2e/v1/sig/{direction}"


@dataclass(frozen=True)
class Header:
    """The plaintext fields the AAD binds, as the recipient knows them (2.3).

    ``msg_id`` is the promptId (prompt, answer), replyId (reply) or msgKey
    (dispatch). ``at`` is the prompt's or reply's ``at`` or the phone's
    ``sentAt``. ``extra`` is the prompt kind, the dispatch mode, the reply's
    inReplyTo ("" when none) or "" for an answer. For cards and settings see
    ``settings_header``.
    """

    kind: str
    device_id: str
    phone_id: str
    msg_id: str
    workspace: str
    pane_name: str
    at: int
    extra: str


def settings_header(kind: str, device_id: str, phone_id: str, msg_id: str, at: int, extra: str = "") -> Header:
    """The header of a card or settings frame: ``msg_id`` is a card's
    confirmId, "" for ``settings.changed`` and the reqId otherwise; ``extra``
    is a card's expiresAt in decimal, else "". No pane is named, so the
    workspace and pane name are ""."""
    return Header(kind, device_id, phone_id, msg_id, "", "", at, extra)


#: A frame stamped more than this far past the recipient's clock is refused as
#: bad_signature (plan 0-2-59_56ea32 note 12-21 16:20 (c)); within it, it is
#: taken and its replay entry is kept from max(now, at).
CLOCK_AHEAD_MAX_MS = 10 * 60_000


def too_far_ahead(at: int, now: int) -> bool:
    """Whether ``at`` is more than CLOCK_AHEAD_MAX_MS past ``now``."""
    return at - now > CLOCK_AHEAD_MAX_MS


def raw_fields_ok(header: Header) -> bool:
    """The AAD lines taken as they are (deviceId, phoneId, the id, extra)
    hold no newline: one would shift the lines that follow."""
    return not any("\n" in v for v in (header.device_id, header.phone_id, header.msg_id, header.extra))


def aad(header: Header, recipient_kid: str, direction: str | None = None) -> str:
    """The ten AAD lines, "\\n"-joined. ValueError when ``at`` is not a
    positive safe integer or a line taken as it is holds a newline."""
    if not is_epoch_ms(header.at):
        raise ValueError("at")
    if not raw_fields_ok(header):
        raise ValueError("newline")
    direction = direction or DIRECTION[header.kind]
    return "\n".join(
        [
            f"navide/mobile-e2e/v1/aad/{direction}",
            header.kind,
            header.device_id,
            header.phone_id,
            header.msg_id,
            sha256hex(header.workspace),
            sha256hex(header.pane_name),
            str(header.at),
            recipient_kid,
            header.extra,
        ]
    )


def sig_message(direction: str, aad_text: str, epk: str, nonce: str, ct: bytes) -> bytes:
    """What the sender signs (2.4): domain, AAD, epk, nonce, sha256hex(ct)."""
    return "\n".join(
        [_sig_domain(direction), aad_text, epk, nonce, hashlib.sha256(ct).hexdigest()]
    ).encode("utf-8")


def derive_key(shared: bytes, epk: bytes, recipient: bytes, key_info: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=epk + recipient, info=key_info).derive(shared)


def _exchange(private: bytes, public: bytes) -> bytes:
    """X25519; ValueError for a small-order peer or an all-zero result."""
    if is_small_order(public):
        raise ValueError("small order")
    shared = X25519PrivateKey.from_private_bytes(private).exchange(X25519PublicKey.from_public_bytes(public))
    if shared == bytes(KEY_LEN):
        raise ValueError("all zero")
    return shared


# ---- sealing ---------------------------------------------------------------------


@dataclass(frozen=True)
class Sealed:
    """The ``e2e`` object, and the frame's top-level ``sig`` for p2d."""

    e2e: dict[str, Any]
    sig: str
    trace: dict[str, Any]


def seal(
    header: Header,
    inner: str,
    recipient: bytes,
    sign: Callable[[bytes], bytes],
    *,
    eph_private: bytes | None = None,
    nonce: bytes | None = None,
) -> Sealed:
    """Seal ``inner`` (the inner JSON text) for ``recipient``'s E2E key.

    ``sign`` signs with the sender's Ed25519 key. For d2p the signature goes in
    ``e2e.sig``; for p2d it is returned as ``Sealed.sig`` for the frame's own
    top-level ``sig``. ``eph_private`` and ``nonce`` are for the vectors only;
    otherwise both are fresh for every message. TooLarge when ``inner`` is
    over the kind's limit, ValueError for a bad recipient key or header.
    """
    raw_inner = inner.encode("utf-8")
    if len(raw_inner) > INNER_MAX[header.kind]:
        raise TooLarge(header.kind)
    if strict_enc_key(b64url(recipient)) is None:
        raise ValueError("recipient key")
    direction = DIRECTION[header.kind]
    recipient_kid = kid(recipient)
    aad_text = aad(header, recipient_kid)
    eph = eph_private if eph_private is not None else X25519PrivateKey.generate().private_bytes_raw()
    epk = x25519_public(eph)
    shared = _exchange(eph, recipient)
    key_info = info(direction, header.kind)
    key = derive_key(shared, epk, recipient, key_info)
    nonce = nonce if nonce is not None else secrets.token_bytes(NONCE_LEN)
    ct = AESGCM(key).encrypt(nonce, raw_inner, aad_text.encode("utf-8"))
    epk_text, nonce_text = b64url(epk), b64url(nonce)
    message = sig_message(direction, aad_text, epk_text, nonce_text, ct)
    signature = b64url(sign(message))
    e2e: dict[str, Any] = {"v": VERSION, "kid": recipient_kid, "epk": epk_text, "nonce": nonce_text, "ct": b64url(ct)}
    if direction == D2P:
        e2e["sig"] = signature
    trace = {
        "aadUtf8": aad_text,
        "info": key_info.decode("utf-8"),
        "saltHex": (epk + recipient).hex(),
        "sharedHex": shared.hex(),
        "keyHex": key.hex(),
        "sigMessageUtf8": message.decode("utf-8"),
    }
    return Sealed(e2e=e2e, sig=signature if direction == P2D else "", trace=trace)


# ---- opening ---------------------------------------------------------------------


def ct_chars_max(kind: str) -> int:
    """The longest ``ct`` string a kind's inner limit allows (5.1)."""
    return -(-(INNER_MAX[kind] + TAG_LEN) * 4 // 3)


@dataclass(frozen=True)
class Opened:
    reason: str
    inner: dict[str, Any] | None = None
    #: SHA-256 hex of the signed bytes (2.4), the answer's replay key.
    signed_digest: str = ""


def open_sealed(
    header: Header,
    e2e: Any,
    keys: Mapping[str, bytes],
    signer: bytes,
    frame_sig: Any = None,
) -> Opened:
    """Check and open one ``e2e`` object, in the order 2.4 fixes: format,
    kid, signature, then the seal.

    ``header`` is built by the recipient from the values it parsed or holds
    itself (2.3); ``keys`` maps each of the recipient's own kids (current and
    still-kept) to its X25519 private key; ``signer`` is the sender's pinned
    Ed25519 public key; ``frame_sig`` is the frame's top-level ``sig`` (p2d).
    ``Opened.inner`` is the inner JSON object when ``reason`` is "ok".
    """
    direction = DIRECTION.get(header.kind)
    if direction is None or not isinstance(e2e, dict):
        return Opened(BAD_SIGNATURE)
    ct_text = e2e.get("ct")
    if isinstance(ct_text, str) and len(ct_text) > ct_chars_max(header.kind):
        return Opened(TOO_LARGE)
    version = e2e.get("v")
    got_kid = e2e.get("kid")
    epk = strict_b64url(e2e.get("epk"), KEY_LEN)
    nonce = strict_b64url(e2e.get("nonce"), NONCE_LEN)
    ct = strict_b64url(ct_text)
    signature = e2e.get("sig") if direction == D2P else frame_sig
    if (
        version != VERSION
        or isinstance(version, bool)
        or strict_b64url(got_kid, KID_LEN) is None
        or epk is None
        or nonce is None
        or ct is None
        or len(ct) < CT_MIN
        or (direction == P2D and "sig" in e2e)
        or _canonical_signature(signature) is None
        or not is_epoch_ms(header.at)
        or not raw_fields_ok(header)
    ):
        return Opened(BAD_SIGNATURE)
    private = keys.get(got_kid)
    if private is None:
        return Opened(STALE_KEY)
    aad_text = aad(header, got_kid)
    signed = sig_message(direction, aad_text, e2e["epk"], e2e["nonce"], ct)
    if not verify_strict(signer, signature, signed):
        return Opened(BAD_SIGNATURE)
    try:
        own = x25519_public(private)
        shared = _exchange(private, epk)
        key = derive_key(shared, epk, own, info(direction, header.kind))
        raw = AESGCM(key).decrypt(nonce, ct, aad_text.encode("utf-8"))
        inner = json.loads(raw.decode("utf-8"))
    except (ValueError, InvalidTag, UnicodeDecodeError):
        return Opened(OPEN_FAILED)
    if not isinstance(inner, dict):
        return Opened(OPEN_FAILED)
    return Opened(OK, inner, hashlib.sha256(signed).hexdigest())


# ---- plaintext downgrade (1.4) -------------------------------------------------

#: Fields only a plaintext (v1/v2) frame carries, by kind.
PLAINTEXT_FIELDS = {
    "prompt": ("title", "body", "options", "allowText", "multiSelect", "allowKeys"),
    "reply": ("text",),
    "dispatch": ("text",),
    "answer": ("text", "optionId", "choice", "optionIds", "keys", "promptDigest"),
    "confirm": ("title", "body", "items", "selectable", "destructive", "noticeOnly", "warning", "approveLabel",
                "rejectLabel", "approveLabelTemplate", "requestedBy", "destination"),
    "confirm.answer.result": ("confirmId", "state", "reason", "sealed"),
    "settings.catalog": ("body", "sig", "rev", "sections", "error"),
    "settings.values": ("body", "sig", "rev", "items", "error"),
    "settings.changed": ("body", "sig", "rev", "items"),
    "settings.set.result": ("state", "value", "confirmId", "reason", "message"),
    "settings.action.result": ("state", "confirmId", "reason", "message", "sealed"),
    "confirm.answer": ("confirmId", "decision", "selected", "confirmDigest"),
    "settings.get": ("ids",),
    "settings.set": ("id", "rowId", "valueJson"),
    "settings.action": ("actionId", "rowId", "argsJson"),
}


def downgrade_reason(kind: str, frame: Mapping[str, Any], pinned: bool) -> str:
    """"plaintext_downgrade" when a pinned peer's frame is plaintext (no
    ``e2e``) or an e2e frame still carries the plaintext fields its v1/v2
    signature covers; "" otherwise. An unpinned peer's plaintext frame is the
    old-phone path and is not this function's to refuse."""
    has_e2e = "e2e" in frame
    if has_e2e and any(k in frame for k in PLAINTEXT_FIELDS[kind]):
        return PLAINTEXT_DOWNGRADE
    if pinned and not has_e2e:
        return PLAINTEXT_DOWNGRADE
    return ""


# ---- E2E key registration and publication (1.1, 1.2, 1.4) ---------------------


def phone_enc_key_message(device_id: str, phone_id: str, enc_key: str, enc_key_at: int) -> bytes:
    return "\n".join([_ENC_KEY_PHONE_DOMAIN, device_id, phone_id, enc_key, str(enc_key_at)]).encode("utf-8")


def desktop_enc_key_message(device_id: str, enc_key: str, enc_key_at: int) -> bytes:
    return "\n".join([_ENC_KEY_DESKTOP_DOMAIN, device_id, enc_key, str(enc_key_at)]).encode("utf-8")


def enc_key_change(current: Mapping[str, Any] | None, enc_key: str, enc_key_at: int) -> str:
    """The 1.4 rule against what is stored: "same" (nothing to do), "ok"
    (take the new key) or "rejected_key"."""
    if not current or not current.get("encKey"):
        return OK
    old_key, old_at = current.get("encKey"), current.get("encKeyAt")
    if not is_epoch_ms(old_at):
        return OK
    if enc_key == old_key:
        return "same" if enc_key_at == old_at else REJECTED_KEY
    return OK if enc_key_at > old_at else REJECTED_KEY


def check_phone_enc_key(
    own_device_id: str,
    phone_id: str,
    phone_key: bytes,
    fields: Mapping[str, Any],
    current: Mapping[str, Any] | None,
) -> str:
    """A phone's {e2e, encKey, encKeyAt, encKeySig}, checked against the
    pairing's pinned ``phone_key`` and the stored key: "ok", "same" or
    "rejected_key" (missing fields included: the caller keeps what it has)."""
    version, enc_key, at = fields.get("e2e"), fields.get("encKey"), fields.get("encKeyAt")
    if (
        not isinstance(version, int)
        or isinstance(version, bool)
        or version < 1
        or strict_enc_key(enc_key) is None
        or not is_epoch_ms(at)
        or not verify_strict(phone_key, fields.get("encKeySig"),
                             phone_enc_key_message(own_device_id, phone_id, enc_key, at))
    ):
        return REJECTED_KEY
    return enc_key_change(current, enc_key, at)


def check_desktop_enc_key(
    device_id: str, desktop_key: bytes, fields: Mapping[str, Any], current: Mapping[str, Any] | None
) -> str:
    """The phone's side, for tests and the reference: a computer's
    {encKey, encKeyAt, sig} checked against its pinned ``desktop_key``."""
    enc_key, at = fields.get("encKey"), fields.get("encKeyAt")
    if (
        strict_enc_key(enc_key) is None
        or not is_epoch_ms(at)
        or not verify_strict(desktop_key, fields.get("sig"), desktop_enc_key_message(device_id, enc_key, at))
    ):
        return REJECTED_KEY
    return enc_key_change(current, enc_key, at)
