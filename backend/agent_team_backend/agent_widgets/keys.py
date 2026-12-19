"""The account's widget keys as this computer holds them.

``R`` (the account root key), the current ``K`` with its epoch ``ke``, and the
data private key are kept in one owner-only file in the app data folder
(``secret_files.write_private``: 0600 on macOS and Linux, DPAPI on Windows),
the same way as this device's signing key. None of them is ever logged,
synced, or sent anywhere except sealed inside the protocol's blobs.

Keys made for creating epoch 1 are written only after the relay stored the
account's blobs: a computer that lost the race (``KEYRING_EXISTS``) never
keeps or sends again what it made (protocol "Publishing from a computer").
"""

from __future__ import annotations

import base64
import json
import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

from agent_team_backend import device_signing
from agent_team_backend.applog import app_data_dir
from agent_team_backend.osplat import secret_files

from . import crypto
from .relay import RelayError, WidgetRelay

log = logging.getLogger(__name__)

KEYS_FILENAME = "agent-widget-keys.json"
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


def pairing_public_key() -> str:
    """This computer's pairing (device signing) key as the keyring lists it."""
    return crypto.b64url(base64.b64decode(device_signing.public_key()))


def load() -> AccountKeys | None:
    with _lock:
        try:
            doc = json.loads(secret_files.read_private(keys_path()).decode("utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:
            log.warning("agent widget keys at %s are unusable (%s)", keys_path(), type(exc).__name__)
            return None
    try:
        return AccountKeys(
            ke=int(doc["ke"]),
            k=crypto.from_b64url(doc["k"]),
            data_private=X25519PrivateKey.from_private_bytes(crypto.from_b64url(doc["dataKey"])),
            r=crypto.from_b64url(doc["r"]) if doc.get("r") else None,
        )
    except (KeyError, TypeError, ValueError):
        log.warning("agent widget keys at %s are incomplete", keys_path())
        return None


def save(keys: AccountKeys) -> None:
    from cryptography.hazmat.primitives import serialization

    raw_data_key = keys.data_private.private_bytes(encoding=serialization.Encoding.Raw,
                                               format=serialization.PrivateFormat.Raw,
                                               encryption_algorithm=serialization.NoEncryption())
    doc: dict[str, Any] = {"ke": keys.ke, "k": crypto.b64url(keys.k), "dataKey": crypto.b64url(raw_data_key)}
    if keys.r is not None:
        doc["r"] = crypto.b64url(keys.r)
    with _lock:
        secret_files.write_private(keys_path(), json.dumps(doc).encode("utf-8"))


def _from_stored(blobs: dict[str, Any], r: bytes) -> AccountKeys:
    """Open the stored keyring with ``R`` and take ``K``, ``ke`` and the data key.

    The notice must verify against the account signing key derived from ``R``,
    so a relay cannot hand this computer a data key of its own.
    """
    keyring = blobs["keyring"]
    contents = crypto.open_keyring(r, keyring)
    k = crypto.from_b64url(contents["K"])
    ke = int(keyring["ke"])
    data_key = crypto.open_data_key(k, blobs["dataKey"])
    notice = blobs.get("dataKeyNotice") or {}
    if notice.get("ke") != ke or notice.get("pub") != crypto.data_key_public(data_key):
        raise ValueError("data key notice does not match the keyring")
    crypto.account_signing_key(r).public_key().verify(
        crypto.from_b64url(str(notice.get("sig") or "")),
        f"navide/widget-datakey-notice/v1\n{ke}\n{notice['pub']}".encode("utf-8"))
    return AccountKeys(ke=ke, k=k, data_private=data_key, r=r)


async def refresh(relay: WidgetRelay, held: AccountKeys) -> AccountKeys:
    """After ``STALE_KEY``: read the account's newer keyring with ``R``.

    The epoch never goes back. Raises :class:`NeedsRecoveryCode` when this
    computer holds no ``R`` or the keyring no longer opens with it (``R`` was
    replaced while it was away).
    """
    blobs = await relay.keys_get()
    if held.r is None or not blobs.get("keyring"):
        raise NeedsRecoveryCode()
    try:
        fresh = _from_stored(blobs, held.r)
    except Exception as exc:  # noqa: BLE001 - any failure to open means R moved on
        raise NeedsRecoveryCode() from exc
    if fresh.ke < held.ke:
        raise ValueError("the relay offered an older key epoch")
    save(fresh)
    return fresh


async def ensure(relay: WidgetRelay) -> AccountKeys:
    """The account's current keys, creating epoch 1 if the account has none.

    Raises :class:`NeedsRecoveryCode` when the account has keys this computer
    cannot open, and :class:`RelayError` for a refusal it cannot settle here.
    """
    held = load()
    if held is not None:
        return held
    blobs = await relay.keys_get()
    if blobs.get("keyring"):
        raise NeedsRecoveryCode()
    r, k, data_key = crypto.random_key(), crypto.random_key(), crypto.new_data_key()
    contents = {"K": crypto.b64url(k),
                "computers": [{"deviceId": relay.device_id(), "signingKey": pairing_public_key()}],
                "phones": []}
    frame = {
        "ke": 1,
        "keyring": crypto.seal_keyring(r, 1, contents),
        "dataKey": crypto.seal_data_key(k, 1, data_key),
        "dataKeyNotice": crypto.data_key_notice(r, 1, crypto.data_key_public(data_key)),
    }
    try:
        await relay.keys_put(frame)
    except RelayError as exc:
        if exc.code != "KEYRING_EXISTS":
            raise
        # Lost the race: what was made for the create is dropped here, and the
        # account's R comes only with the recovery code.
        raise NeedsRecoveryCode() from exc
    keys = AccountKeys(ke=1, k=k, data_private=data_key, r=r)
    save(keys)
    return keys


def _reset_for_test() -> None:
    keys_path().unlink(missing_ok=True)
