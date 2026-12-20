"""The widget envelope and the account's key blobs (protocol "Envelope",
"The account's keys"), byte for byte as the phones open them.

Pure functions: no file, no network, no logging of anything they handle.
Every base64 here is base64url without padding; AES-256-GCM's ``ct`` is the
ciphertext followed by the 16-byte tag; "salt empty" HKDF is HKDF-SHA256 with
no salt.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
from typing import Any

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

KEY_LEN = 32
NONCE_LEN = 12
KINDS = ("def", "data", "removed")
MAX_AGENT = 80


def b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


_B64URL_RE = re.compile(r"^[A-Za-z0-9_-]*$")


def from_b64url(text: str) -> bytes:
    """Strict: base64url without padding, canonical (no stray bits), nothing
    else; raises ValueError otherwise."""
    if not isinstance(text, str) or not _B64URL_RE.match(text) or len(text) % 4 == 1:
        raise ValueError("not base64url")
    raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    if b64url(raw) != text:
        raise ValueError("not canonical base64url")
    return raw


def sha256hex(data: bytes | str) -> str:
    return hashlib.sha256(data.encode("utf-8") if isinstance(data, str) else data).hexdigest()


def hkdf32(ikm: bytes, info: str) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=KEY_LEN, salt=None, info=info.encode("utf-8")).derive(ikm)


def random_key() -> bytes:
    return os.urandom(KEY_LEN)


def _seal(key: bytes, plain: bytes, aad: str) -> tuple[str, str]:
    nonce = os.urandom(NONCE_LEN)
    return b64url(nonce), b64url(AESGCM(key).encrypt(nonce, plain, aad.encode("utf-8")))


def _open(key: bytes, nonce: str, ct: str, aad: str) -> bytes:
    """Raises ``cryptography.exceptions.InvalidTag`` (or ValueError) when it does not open."""
    raw_nonce = from_b64url(nonce)
    if len(raw_nonce) != NONCE_LEN:
        raise ValueError("bad nonce")
    return AESGCM(key).decrypt(raw_nonce, from_b64url(ct), aad.encode("utf-8"))


def _raw_public(key: Ed25519PublicKey | X25519PublicKey) -> bytes:
    return key.public_bytes(encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw)


def _raw_private(key: X25519PrivateKey) -> bytes:
    return key.private_bytes(encoding=serialization.Encoding.Raw, format=serialization.PrivateFormat.Raw,
                             encryption_algorithm=serialization.NoEncryption())


def ed25519_public(key: Ed25519PrivateKey) -> str:
    """A signing key's public half as the protocol writes it (43 base64url characters)."""
    return b64url(_raw_public(key.public_key()))


# ---- hashed ids ---------------------------------------------------------------


def hid(k: bytes, name: str) -> str:
    """``hid(name)``: what the relay sees instead of ``widget:<id>`` or ``kv:<key>``."""
    kid_key = hkdf32(k, "navide/widget-id/v1")
    return b64url(hmac.new(kid_key, name.encode("utf-8"), hashlib.sha256).digest())


def widget_hid(k: bytes, widget_id: str) -> str:
    return hid(k, f"widget:{widget_id}")


# ---- envelopes ---------------------------------------------------------------


def envelope_aad(wid: str, ke: int, kind: str, rev: int) -> str:
    return f"navide/widget/v1\n{wid}\n{ke}\n{kind}\n{rev}"


def signed_message(by: str, wid: str, ke: int, kind: str, rev: int, body: str, agent: str) -> bytes:
    # agent is free text in the last field. A field added after it needs agent's "\n" refused first,
    # or the signature to cover sha256hex(agent) instead, so agent cannot shift that field.
    return f"navide/widget-sig/v1\n{by}\n{wid}\n{ke}\n{kind}\n{rev}\n{sha256hex(body)}\n{agent}".encode("utf-8")


def seal_envelope(*, k: bytes, ke: int, kind: str, rev: int, widget_id: str, body: str, by: str, agent: str,
                  signer: Ed25519PrivateKey) -> dict[str, Any]:
    """``{wid, ke, kind, rev, nonce, ct}``, ``ct`` holding ``{id, body, by, agent, sig}``.

    ``body`` is already JSON text: the definition, ``{"data": …}`` or ``{}``.
    ``signer`` is this computer's pairing key.
    """
    if kind not in KINDS:
        raise ValueError(f"unknown envelope kind {kind!r}")
    agent = agent[:MAX_AGENT]
    wid = widget_hid(k, widget_id)
    sig = b64url(signer.sign(signed_message(by, wid, ke, kind, rev, body, agent)))
    inner = json.dumps({"id": widget_id, "body": body, "by": by, "agent": agent, "sig": sig},
                       ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    nonce, ct = _seal(k, inner, envelope_aad(wid, ke, kind, rev))
    return {"wid": wid, "ke": ke, "kind": kind, "rev": rev, "nonce": nonce, "ct": ct}


def open_envelope(k: bytes, envelope: dict[str, Any]) -> dict[str, Any]:
    """The inner ``{id, body, by, agent, sig}`` of an envelope that opens under
    ``k`` and whose ``wid`` matches its ``id``. The signature is NOT checked
    here: :func:`check_signature` with the key of ``by``."""
    wid, ke, kind, rev = envelope["wid"], envelope["ke"], envelope["kind"], envelope["rev"]
    plain = _open(k, envelope["nonce"], envelope["ct"], envelope_aad(wid, ke, kind, rev))
    inner = json.loads(plain.decode("utf-8"))
    if not isinstance(inner, dict) or widget_hid(k, str(inner.get("id") or "")) != wid:
        raise ValueError("envelope id does not match its wid")
    return inner


def check_signature(public_key: Ed25519PublicKey, envelope: dict[str, Any], inner: dict[str, Any]) -> bool:
    try:
        public_key.verify(
            from_b64url(str(inner["sig"])),
            signed_message(str(inner["by"]), envelope["wid"], envelope["ke"], envelope["kind"], envelope["rev"],
                           str(inner["body"]), str(inner.get("agent") or "")),
        )
        return True
    except Exception:  # noqa: BLE001 - any failure is "does not verify"
        return False


# ---- the account's keys ------------------------------------------------------


def account_signing_key(r: bytes) -> Ed25519PrivateKey:
    """The account signing key, derived from the root key ``R``."""
    return Ed25519PrivateKey.from_private_bytes(hkdf32(r, "navide/widget-account-sign/v1"))


def seal_keyring(r: bytes, ke: int, contents: dict[str, Any]) -> dict[str, Any]:
    """``keyring`` ``{ke, nonce, ct}``: ``contents`` (K, the computer list, the
    phone list) under ``R``. Every call has a new nonce, so every write changes it."""
    plain = json.dumps(contents, separators=(",", ":")).encode("utf-8")
    nonce, ct = _seal(r, plain, f"navide/widget-keyring/v1\n{ke}")
    return {"ke": ke, "nonce": nonce, "ct": ct}


def open_keyring(r: bytes, blob: dict[str, Any]) -> dict[str, Any]:
    plain = _open(r, blob["nonce"], blob["ct"], f"navide/widget-keyring/v1\n{blob['ke']}")
    contents = json.loads(plain.decode("utf-8"))
    if not isinstance(contents, dict):
        raise ValueError("keyring is not an object")
    return contents


def new_data_key() -> X25519PrivateKey:
    return X25519PrivateKey.generate()


def data_key_public(key: X25519PrivateKey) -> str:
    return b64url(_raw_public(key.public_key()))


def seal_data_key(k: bytes, ke: int, key: X25519PrivateKey) -> dict[str, Any]:
    """``dataKey`` ``{ke, pub, nonce, ct}``: the data private key under ``K``."""
    pub = data_key_public(key)
    nonce, ct = _seal(k, _raw_private(key), f"navide/widget-datakey/v1\n{ke}\n{pub}")
    return {"ke": ke, "pub": pub, "nonce": nonce, "ct": ct}


def open_data_key(k: bytes, blob: dict[str, Any]) -> X25519PrivateKey:
    raw = _open(k, blob["nonce"], blob["ct"], f"navide/widget-datakey/v1\n{blob['ke']}\n{blob['pub']}")
    key = X25519PrivateKey.from_private_bytes(raw)
    if data_key_public(key) != blob["pub"]:
        raise ValueError("data key does not match its pub")
    return key


def data_key_notice(r: bytes, ke: int, pub: str) -> dict[str, Any]:
    """``dataKeyNotice`` ``{ke, pub, sig}``, signed with the account signing key."""
    sig = account_signing_key(r).sign(f"navide/widget-datakey-notice/v1\n{ke}\n{pub}".encode("utf-8"))
    return {"ke": ke, "pub": pub, "sig": b64url(sig)}


def cert_message(ke: int, device_id: str, signing_key: str, xpub: str) -> bytes:
    """What a computer's ``cert`` signs (v2): ``navide/widget-grant-by/v2``,
    ``ke``, ``deviceId``, ``signingKey`` and ``xpub``, joined by newlines,
    UTF-8, no newline at the end."""
    return f"navide/widget-grant-by/v2\n{_decimal(ke)}\n{device_id}\n{signing_key}\n{xpub}".encode("utf-8")


def computer_cert(r: bytes, ke: int, device_id: str, signing_key: str, xpub: str) -> dict[str, Any]:
    """A computer's ``cert`` (the ``grantBy`` form) ``{deviceId, signingKey,
    xpub, sig}`` for epoch ``ke``, signed with the account signing key."""
    sig = account_signing_key(r).sign(cert_message(ke, device_id, signing_key, xpub))
    return {"deviceId": device_id, "signingKey": signing_key, "xpub": xpub, "sig": b64url(sig)}


def check_computer_cert(account_sign_pub: Ed25519PublicKey, ke: int, cert: Any, xpub: Any) -> bool:
    """Whether ``cert`` is a v2 cert for epoch ``ke`` whose ``xpub`` is the
    keyring entry's ``xpub``. A v1 cert (no ``xpub``) never is."""
    try:
        if not isinstance(cert, dict) or set(cert) != {"deviceId", "signingKey", "xpub", "sig"}:
            return False
        if not isinstance(xpub, str) or cert["xpub"] != xpub or len(from_b64url(xpub)) != KEY_LEN:
            return False
        account_sign_pub.verify(from_b64url(cert["sig"]),
                                cert_message(ke, str(cert["deviceId"]), str(cert["signingKey"]), xpub))
        return True
    except Exception:  # noqa: BLE001 - any failure is "does not verify"
        return False


# The recovery put's signature format (relay's provisional format, to be
# settled): both lines below are the only place it is written down.


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _decimal(value: Any) -> str:
    """An integer field as the signed text has it: decimal digits, never
    ``65536.0`` (the relay hashes the parsed integer)."""
    if not _is_int(value):
        raise ValueError("an integer field is not an integer")
    return str(value)


def check_recovery_frame(frame: Any) -> None:
    """A recovery put as it may be signed and sent: strict base64url (no
    padding) for every byte field, a 16-character ``nonce``, integers that
    are integers (never ``65536.0``), ``alg`` ``argon2id``,
    ``recoveryBase`` present, either null or a nonce (never ``""``), the
    relay's limits (``ke`` at least 1, ``base`` and ``recoveryBase`` 1-256
    characters, ``salt`` 11-256, the blob at most 64 KiB) and the Argon2id
    parameters a computer opens (``v`` 19, ``m``/``t``/``p`` in range).
    Raises ValueError otherwise."""
    if not isinstance(frame, dict) or not {"ke", "base", "recoveryBase", "recovery"} <= set(frame):
        raise ValueError("malformed recovery put")
    blob, params = frame["recovery"], (frame["recovery"] or {}).get("params") if isinstance(frame["recovery"], dict) \
        else None
    if not isinstance(blob, dict) or set(blob) != {"salt", "params", "nonce", "ct"} \
            or not isinstance(params, dict) or set(params) != {"alg", "v", "m", "t", "p"}:
        raise ValueError("malformed recovery blob")
    for value in (blob["salt"], blob["nonce"], blob["ct"], frame["base"]):
        from_b64url(value)
    if not 1 <= len(frame["base"]) <= 256 or not 11 <= len(blob["salt"]) <= 256 \
            or not blob["ct"] or len(json.dumps(blob, separators=(",", ":")).encode("utf-8")) > 64 * 1024:
        raise ValueError("a recovery put field is out of range")
    if len(blob["nonce"]) != 16:
        raise ValueError("a recovery nonce is 16 characters")
    if frame["recoveryBase"] is not None:
        if frame["recoveryBase"] == "":
            raise ValueError("recoveryBase is null when there is no recovery, never empty")
        from_b64url(frame["recoveryBase"])
        if len(frame["recoveryBase"]) > 256:
            raise ValueError("a recovery put field is out of range")
    if not all(_is_int(value) for value in (frame["ke"], params["v"], params["m"], params["t"], params["p"])):
        raise ValueError("an integer field is not an integer")
    if params["alg"] != "argon2id":
        raise ValueError("unsupported recovery parameters")
    if frame["ke"] < 1:
        raise ValueError("ke is at least 1")
    from . import recovery  # its limits: a blob no computer would open is never sent

    recovery._checked_params(params)


def recovery_digest(blob: dict[str, Any]) -> str:
    """sha256 (hex) of a ``recovery`` blob: ``salt``, ``nonce``, ``ct``, then
    ``params`` ``alg``, ``v``, ``m``, ``t``, ``p``, each as stored, joined by
    newlines, UTF-8. Not of any JSON text, so every end computes the same."""
    params = blob["params"]
    return sha256hex("\n".join([str(blob["salt"]), str(blob["nonce"]), str(blob["ct"]), str(params["alg"]),
                                _decimal(params["v"]), _decimal(params["m"]), _decimal(params["t"]),
                                _decimal(params["p"])]))


def recovery_put_message(device_id: str, ke: int, base: str, recovery_base: str | None,
                         blob: dict[str, Any]) -> bytes:
    """What a recovery put's ``sig`` (Ed25519, the sender's cert
    ``signingKey``) signs: ``navide/widget-recovery-put/v1``, the sender's
    ``deviceId``, ``ke``, ``base``, ``recoveryBase`` (empty when null) and
    :func:`recovery_digest` of the blob, joined by newlines, UTF-8."""
    return "\n".join(["navide/widget-recovery-put/v1", device_id, _decimal(ke), base, recovery_base or "",
                      recovery_digest(blob)]).encode("utf-8")


def sign_recovery_put(signer: Ed25519PrivateKey, device_id: str, frame: dict[str, Any]) -> str:
    return b64url(signer.sign(recovery_put_message(device_id, frame["ke"], frame["base"], frame["recoveryBase"],
                                                   frame["recovery"])))


def check_recovery_put(signing_key: str, device_id: str, frame: dict[str, Any]) -> bool:
    """``frame["sig"]`` against a computer's pairing key (its cert's
    ``signingKey``); ``device_id`` is the one its connection proved."""
    try:
        Ed25519PublicKey.from_public_bytes(from_b64url(signing_key)).verify(
            from_b64url(frame["sig"]),
            recovery_put_message(device_id, frame["ke"], frame["base"], frame["recoveryBase"], frame["recovery"]))
        return True
    except Exception:  # noqa: BLE001 - any failure is "does not verify"
        return False


# ---- handing K to a phone (mobile.widgetKey) ---------------------------------


_GRANT_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")


def _check_grant_key(name: str, value: Any) -> None:
    """A 32-byte public key: strict base64url, exactly 43 characters."""
    if not isinstance(value, str) or len(value) != 43:
        raise ValueError(f"{name} is not a 32-byte base64url key")
    from_b64url(value)


#: Removed computers a keyring and a grant name at most (the oldest go first).
MAX_REMOVED = 64
#: A wire deviceId, as a ``removed`` entry must be: no ``,`` and no line break.
_WIRE_DEVICE_ID_RE = re.compile(r"[A-Za-z0-9._:-]{8,128}")


def check_removed(removed: Any) -> None:
    """Raises ValueError unless ``removed`` is a list of at most
    :data:`MAX_REMOVED` distinct wire deviceIds, each ``[A-Za-z0-9._:-]{8,128}``
    (so none can carry the comma that joins them)."""
    if not isinstance(removed, list) or len(removed) > MAX_REMOVED:
        raise ValueError("removed is not a list of at most 64 deviceIds")
    for device_id in removed:
        if not isinstance(device_id, str) or not _WIRE_DEVICE_ID_RE.fullmatch(device_id):
            raise ValueError("removed holds something that is not a deviceId")
    if len(set(removed)) != len(removed):
        raise ValueError("removed names a computer twice")


def add_removed(removed: list[str], leaving: Any) -> list[str]:
    """The keyring's ``removed`` with ``leaving`` added at its end (oldest
    first, each once), the oldest dropped past :data:`MAX_REMOVED`."""
    kept = [d for d in removed if d not in set(leaving)]
    return (kept + sorted(set(leaving)))[-MAX_REMOVED:]


def check_key_grant_fields(*, ke: Any, device_id: Any, phone_id: Any, req_id: Any, xpub: Any,
                           account_sign_pub: Any, removed: Any) -> None:
    """Raises ValueError unless every field joined into the grant's info and
    signed message is one that cannot carry a separator: the ids are
    ``[A-Za-z0-9_-]{1,64}`` (``req_id`` may also be ``rotate:<ke>``, the
    computer's own grant made ahead of a rotation), the keys strict base64url,
    ``ke`` an int of at least 1, ``removed`` as :func:`check_removed` and
    without the granting computer (a phone drops such a grant), or None for a
    v1 grant, which has no ``removed``."""
    if type(ke) is not int or ke < 1:
        raise ValueError("ke is not a positive integer")
    for name, value in (("device_id", device_id), ("phone_id", phone_id)):
        if not isinstance(value, str) or not _GRANT_ID_RE.fullmatch(value):
            raise ValueError(f"{name} is not an id")
    if not isinstance(req_id, str) or not (_GRANT_ID_RE.fullmatch(req_id) or req_id == f"rotate:{ke}"):
        raise ValueError("req_id is not an id")
    _check_grant_key("xpub", xpub)
    _check_grant_key("account_sign_pub", account_sign_pub)
    if removed is None:
        return
    check_removed(removed)
    if device_id in removed:
        raise ValueError("removed names the granting computer")


def key_grant_message(device_id: str, phone_id: str, req_id: str, xpub: str, epk: str, ke: int, digest: str,
                      account_sign_pub: str, removed: list[str] | None) -> bytes:
    """``digest`` is ``sha256hex(nonce + ct)``; ``removed`` is signed sorted by
    its bytes (ASCII: upper case first), joined by commas (empty when none).
    ``removed`` None is the v1 text, for a relay that does not carry it."""
    if removed is None:
        return (f"navide/mobile-widget-key-grant/v1\n{device_id}\n{phone_id}\n{req_id}\n{xpub}\n{epk}\n{ke}\n"
                f"{digest}\n{account_sign_pub}").encode("utf-8")
    return (f"navide/mobile-widget-key-grant/v2\n{device_id}\n{phone_id}\n{req_id}\n{xpub}\n{epk}\n{ke}\n"
            f"{digest}\n{account_sign_pub}\n{','.join(sorted(removed))}").encode("utf-8")


def key_grant(*, k: bytes, ke: int, device_id: str, phone_id: str, req_id: str, xpub: str,
              account_sign_pub: str, removed: list[str] | None, signer: Ed25519PrivateKey) -> dict[str, Any]:
    """``{reqId, ke, epk, nonce, ct, sig, accountSignPub, removed}``: ``K``
    sealed to the phone's widget key-exchange key ``xpub``, signed with this
    computer's pairing key. ``removed`` is the keyring's list of removed
    computers, signed with the rest so a phone can refuse them without
    trusting the relay (v2). None makes a v1 grant, without ``removed``, for a
    relay that does not say it carries it (:meth:`WidgetRelay.grant_removed`)."""
    check_key_grant_fields(ke=ke, device_id=device_id, phone_id=phone_id, req_id=req_id, xpub=xpub,
                           account_sign_pub=account_sign_pub, removed=removed)
    info = f"navide/widget-key/v1\n{phone_id}\n{req_id}\n{ke}"
    ephemeral = X25519PrivateKey.generate()
    shared = ephemeral.exchange(X25519PublicKey.from_public_bytes(from_b64url(xpub)))
    nonce, ct = _seal(hkdf32(shared, info), k, info)
    epk = b64url(_raw_public(ephemeral.public_key()))
    _check_grant_key("epk", epk)
    digest = sha256hex(from_b64url(nonce) + from_b64url(ct))
    message = key_grant_message(device_id, phone_id, req_id, xpub, epk, ke, digest, account_sign_pub, removed)
    grant = {"reqId": req_id, "ke": ke, "epk": epk, "nonce": nonce, "ct": ct,
             "sig": b64url(signer.sign(message)), "accountSignPub": account_sign_pub}
    if removed is not None:
        grant["removed"] = sorted(removed)
    return grant


# ---- key-value values (sealed to the data public key) ------------------------


def _kv_info(kid: str, rev: int) -> str:
    return f"navide/widget-kv/v1\n{kid}\n{rev}"


def seal_value(*, pub: str, kid: str, ke: int, rev: int, plain: bytes) -> dict[str, Any]:
    """``{kid, ke, rev, epk, nonce, ct}``: ``plain`` (the value's JSON text)
    sealed to the data public key ``pub``, as a writer seals it."""
    ephemeral = X25519PrivateKey.generate()
    info = _kv_info(kid, rev)
    shared = ephemeral.exchange(X25519PublicKey.from_public_bytes(from_b64url(pub)))
    nonce, ct = _seal(hkdf32(shared, info), plain, info)
    return {"kid": kid, "ke": ke, "rev": rev, "epk": b64url(_raw_public(ephemeral.public_key())),
            "nonce": nonce, "ct": ct}


def open_value(data_private: X25519PrivateKey, value: dict[str, Any]) -> bytes:
    """The JSON text of a value sealed to ``data_private``'s public half."""
    info = _kv_info(str(value["kid"]), value["rev"])
    shared = data_private.exchange(X25519PublicKey.from_public_bytes(from_b64url(value["epk"])))
    return _open(hkdf32(shared, info), value["nonce"], value["ct"], info)


# ---- handing R' to the other computers (rootGrant) ---------------------------


def root_grant_message(device_id: str, ke: int, epk: str, digest: str, account_sign_pub: str) -> bytes:
    """``digest`` is ``sha256hex(nonce + ct)``."""
    return f"navide/widget-root-grant/v1\n{device_id}\n{ke}\n{epk}\n{digest}\n{account_sign_pub}".encode("utf-8")


def seal_root_grant(*, r: bytes, ke: int, device_id: str, xpub: str, signer: Ed25519PrivateKey) -> dict[str, Any]:
    """``{deviceId, epk, nonce, ct, sig}``: the new root key ``r`` sealed to a
    computer's widget key-exchange key, signed with the committing
    computer's pairing key over the new ``accountSignPub``."""
    _check_grant_key("xpub", xpub)
    info = f"navide/widget-root/v1\n{device_id}\n{ke}"
    ephemeral = X25519PrivateKey.generate()
    shared = ephemeral.exchange(X25519PublicKey.from_public_bytes(from_b64url(xpub)))
    nonce, ct = _seal(hkdf32(shared, info), r, info)
    epk = b64url(_raw_public(ephemeral.public_key()))
    digest = sha256hex(from_b64url(nonce) + from_b64url(ct))
    account_sign_pub = ed25519_public(account_signing_key(r))
    sig = b64url(signer.sign(root_grant_message(device_id, ke, epk, digest, account_sign_pub)))
    return {"deviceId": device_id, "epk": epk, "nonce": nonce, "ct": ct, "sig": sig}


def open_root_grant(grant: dict[str, Any], exchange_private: X25519PrivateKey, by_signing_key: str) -> bytes:
    """``R'`` from this computer's ``rootGrant``, once ``sig`` checks out
    against ``by_signing_key`` (the committing computer's pairing key on the
    list this computer already holds) for the ``accountSignPub`` that ``R'``
    derives. Raises ValueError (or InvalidTag) otherwise."""
    device_id, ke = str(grant["deviceId"]), grant["ke"]
    if not _is_int(ke) or ke < 1:
        raise ValueError("bad root grant epoch")
    info = f"navide/widget-root/v1\n{device_id}\n{ke}"
    shared = exchange_private.exchange(X25519PublicKey.from_public_bytes(from_b64url(grant["epk"])))
    r = _open(hkdf32(shared, info), grant["nonce"], grant["ct"], info)
    if len(r) != KEY_LEN:
        raise ValueError("a root key is 32 bytes")
    digest = sha256hex(from_b64url(grant["nonce"]) + from_b64url(grant["ct"]))
    message = root_grant_message(device_id, ke, str(grant["epk"]), digest, ed25519_public(account_signing_key(r)))
    try:
        Ed25519PublicKey.from_public_bytes(from_b64url(by_signing_key)).verify(from_b64url(grant["sig"]), message)
    except Exception as exc:  # noqa: BLE001 - any failure is "does not verify"
        raise ValueError("root grant signature does not verify") from exc
    return r
