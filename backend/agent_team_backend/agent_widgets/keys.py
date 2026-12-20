"""The account's widget keys as this computer holds them.

``R`` (the account root key), the current ``K`` with its epoch ``ke``, and the
data private key are kept in one owner-only file in the app data folder
(``secret_files.write_private``: 0600 on macOS and Linux, DPAPI on Windows),
the same way as this device's signing key. None of them is ever logged,
synced, or sent anywhere except sealed inside the protocol's blobs.

Creating epoch 1 never leaves a keyring on the relay that no computer can
open: the keys are written to an owner-only pending file before they are
sent. Once the relay stored them they become this computer's keys; when
another computer won the race (``KEYRING_EXISTS``) the pending file is
erased and nothing it held is sent again (protocol "Publishing from a
computer"); when the answer never came, the next attempt finds out from the
stored keyring which of the two happened.
"""

from __future__ import annotations

import base64
import json
import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

from agent_team_backend import device_signing
from agent_team_backend.applog import app_data_dir
from agent_team_backend.osplat import secret_files

from . import crypto
from .relay import RelayError, WidgetRelay

log = logging.getLogger(__name__)

KEYS_FILENAME = "agent-widget-keys.json"
PENDING_FILENAME = "agent-widget-keys.pending.json"
_lock = threading.Lock()


class NeedsRecoveryCode(Exception):
    """The account already has widget keys and this computer does not hold
    ``R``: it can join only with the recovery code the user keeps."""


@dataclass
class AccountKeys:
    ke: int
    k: bytes
    data_private: X25519PrivateKey
    r: bytes | None = None

    def __repr__(self) -> str:  # never print key material
        return f"AccountKeys(ke={self.ke})"


def keys_path() -> Path:
    return app_data_dir() / KEYS_FILENAME


def pending_path() -> Path:
    return app_data_dir() / PENDING_FILENAME


def pairing_public_key() -> str:
    """This computer's pairing (device signing) key as the keyring lists it."""
    return crypto.b64url(base64.b64decode(device_signing.public_key()))


def _key32(text: Any) -> bytes:
    raw = crypto.from_b64url(text)
    if len(raw) != crypto.KEY_LEN:
        raise ValueError("a key must be 32 bytes")
    return raw


def _read(path: Path) -> AccountKeys | None:
    with _lock:
        try:
            doc = json.loads(secret_files.read_private(path).decode("utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:
            log.warning("agent widget keys at %s are unusable (%s)", path, type(exc).__name__)
            return None
    try:
        ke = doc["ke"]
        if not isinstance(ke, int) or isinstance(ke, bool) or ke < 1:
            raise ValueError("bad epoch")
        return AccountKeys(
            ke=ke,
            k=_key32(doc["k"]),
            data_private=X25519PrivateKey.from_private_bytes(_key32(doc["dataKey"])),
            r=_key32(doc["r"]) if doc.get("r") is not None else None,
        )
    except (KeyError, TypeError, ValueError):
        log.warning("agent widget keys at %s are incomplete", path)
        return None


def _write(path: Path, keys: AccountKeys) -> None:
    raw_data_key = keys.data_private.private_bytes(encoding=serialization.Encoding.Raw,
                                                   format=serialization.PrivateFormat.Raw,
                                                   encryption_algorithm=serialization.NoEncryption())
    doc: dict[str, Any] = {"ke": keys.ke, "k": crypto.b64url(keys.k), "dataKey": crypto.b64url(raw_data_key)}
    if keys.r is not None:
        doc["r"] = crypto.b64url(keys.r)
    with _lock:
        secret_files.write_private(path, json.dumps(doc).encode("utf-8"))


def load() -> AccountKeys | None:
    return _read(keys_path())


def save(keys: AccountKeys) -> None:
    _write(keys_path(), keys)


def _drop_pending() -> None:
    with _lock:
        pending_path().unlink(missing_ok=True)


def _from_stored(blobs: dict[str, Any], r: bytes) -> AccountKeys:
    """Open the stored keyring with ``R`` and take ``K``, ``ke`` and the data key.

    Raises :class:`NeedsRecoveryCode` when the keyring does not open with
    ``R``, and ValueError when it opens but the rest does not check out (a
    data key or notice the relay changed): the notice must verify against the
    account signing key derived from ``R``.
    """
    keyring = blobs["keyring"]
    try:
        contents = crypto.open_keyring(r, keyring)
    except Exception as exc:  # noqa: BLE001 - any failure to open means another R
        raise NeedsRecoveryCode() from exc
    k = _key32(contents.get("K"))
    ke = keyring["ke"]
    if not isinstance(ke, int) or isinstance(ke, bool) or ke < 1:
        raise ValueError("bad keyring epoch")
    data_private = crypto.open_data_key(k, blobs["dataKey"])
    if blobs["dataKey"].get("ke") != ke:
        raise ValueError("data key is for another epoch")
    notice = blobs.get("dataKeyNotice") or {}
    if notice.get("ke") != ke or notice.get("pub") != crypto.data_key_public(data_private):
        raise ValueError("data key notice does not match the keyring")
    try:
        crypto.account_signing_key(r).public_key().verify(
            crypto.from_b64url(str(notice.get("sig") or "")),
            f"navide/widget-datakey-notice/v1\n{ke}\n{notice['pub']}".encode("utf-8"))
    except InvalidSignature as exc:
        raise ValueError("data key notice is not signed by the account") from exc
    return AccountKeys(ke=ke, k=k, data_private=data_private, r=r)


async def refresh(relay: WidgetRelay, held: AccountKeys) -> AccountKeys:
    """After ``STALE_KEY``: read the account's newer keyring with ``R``.

    The epoch never goes back. Raises :class:`NeedsRecoveryCode` when this
    computer holds no ``R`` or the keyring no longer opens with it (``R`` was
    replaced while it was away), and ValueError for blobs that do not check out.
    """
    blobs = await relay.keys_get()
    if held.r is None or not blobs.get("keyring"):
        raise NeedsRecoveryCode()
    fresh = _from_stored(blobs, held.r)
    if fresh.ke < held.ke:
        raise ValueError("the relay offered an older key epoch")
    save(fresh)
    return fresh


def _create_frame(relay: WidgetRelay, keys: AccountKeys) -> dict[str, Any]:
    assert keys.r is not None
    contents = {"K": crypto.b64url(keys.k),
                "computers": [{"deviceId": relay.device_id(), "signingKey": pairing_public_key()}],
                "phones": []}
    pub = crypto.data_key_public(keys.data_private)
    return {
        "ke": 1,
        "keyring": crypto.seal_keyring(keys.r, 1, contents),
        "dataKey": crypto.seal_data_key(keys.k, 1, keys.data_private),
        "dataKeyNotice": crypto.data_key_notice(keys.r, 1, pub),
    }


async def ensure(relay: WidgetRelay) -> AccountKeys:
    """The account's current keys, creating epoch 1 if the account has none.

    Raises :class:`NeedsRecoveryCode` when the account has keys this computer
    cannot open, and :class:`RelayError` for a refusal it cannot settle here.
    """
    held = load()
    if held is not None:
        return held
    pending = _read(pending_path())
    blobs = await relay.keys_get()
    if blobs.get("keyring"):
        if pending is None or pending.r is None:
            raise NeedsRecoveryCode()
        try:
            # A create whose answer never came: the stored keyring is ours
            # exactly when it opens with the pending R.
            stored = _from_stored(blobs, pending.r)
        except NeedsRecoveryCode:
            _drop_pending()
            raise
        save(stored)
        _drop_pending()
        return stored
    if pending is None or pending.r is None:
        pending = AccountKeys(ke=1, k=crypto.random_key(), data_private=crypto.new_data_key(),
                              r=crypto.random_key())
        _write(pending_path(), pending)
    try:
        await relay.keys_put(_create_frame(relay, pending))
    except RelayError as exc:
        if exc.code == "KEYRING_EXISTS":
            # Lost the race: what was made for the create is erased here, and
            # the account's R comes only with the recovery code.
            _drop_pending()
            raise NeedsRecoveryCode() from exc
        raise
    save(pending)
    _drop_pending()
    return pending


def _reset_for_test() -> None:
    keys_path().unlink(missing_ok=True)
    pending_path().unlink(missing_ok=True)
