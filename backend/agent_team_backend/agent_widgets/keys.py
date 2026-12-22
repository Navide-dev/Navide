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

The create carries ``recovery`` too: a recovery code made with the keys
waits in the pending file and, once the relay stored them, moves to the
pending code file until the user confirms it (see :mod:`.recovery`). An
account whose relay holds no ``recovery`` gets one from the first computer
that holds ``R``. A computer without ``R`` joins with the code
(:func:`join_with_code`).
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import random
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

from . import crypto, recovery
from .relay import RelayError, WidgetRelay, current_relay

log = logging.getLogger(__name__)

KEYS_FILENAME = "agent-widget-keys.json"
PENDING_FILENAME = "agent-widget-keys.pending.json"
#: This computer's own widget key-exchange key (X25519): ``xpub`` on the keyring.
EXCHANGE_FILENAME = "agent-widget-exchange.json"
_lock = threading.Lock()
#: Tries of a keyring update that another computer keeps beating (KEYRING_CHANGED).
_KEYRING_TRIES = 5
_recovery_checked = False
#: (relay, recoveryPending) as that relay last said it; read again for another relay.
_pending_mark: tuple[WidgetRelay, Any] | None = None
#: The relay that said the account has widget keys; read again for another relay.
_keyed_relay: WidgetRelay | None = None


class NeedsRecoveryCode(Exception):
    """The account already has widget keys and this computer does not hold
    ``R``: it can join only with the recovery code the user keeps."""


@dataclass
class AccountKeys:
    ke: int
    k: bytes
    data_private: X25519PrivateKey
    r: bytes | None = None
    #: Only in the pending file: the recovery code made with these keys.
    recovery_code: str | None = None

    def __repr__(self) -> str:  # never print key material
        return f"AccountKeys(ke={self.ke})"


def keys_path() -> Path:
    return app_data_dir() / KEYS_FILENAME


def pending_path() -> Path:
    return app_data_dir() / PENDING_FILENAME


def pairing_public_key() -> str:
    """This computer's pairing (device signing) key as the keyring lists it."""
    return crypto.b64url(base64.b64decode(device_signing.public_key()))


def exchange_path() -> Path:
    return app_data_dir() / EXCHANGE_FILENAME


def computer_exchange_public() -> str:
    """``xpub``: this computer's widget key-exchange public key, made once."""
    with _lock:
        try:
            doc = json.loads(secret_files.read_private(exchange_path()).decode("utf-8"))
            key = X25519PrivateKey.from_private_bytes(_key32(doc["xKey"]))
        except FileNotFoundError:
            key = None
        except (OSError, ValueError, KeyError, TypeError) as exc:
            log.warning("the agent widget exchange key is unusable (%s); making a new one", type(exc).__name__)
            key = None
        if key is None:
            key = X25519PrivateKey.generate()
            raw = key.private_bytes(encoding=serialization.Encoding.Raw, format=serialization.PrivateFormat.Raw,
                                    encryption_algorithm=serialization.NoEncryption())
            secret_files.write_private(exchange_path(), json.dumps({"xKey": crypto.b64url(raw)}).encode("utf-8"))
    return crypto.data_key_public(key)


def _computer_entry(r: bytes, ke: int, device_id: str) -> dict[str, Any]:
    """This computer on the keyring: ``{deviceId, signingKey, xpub, cert}``."""
    signing, xpub = pairing_public_key(), computer_exchange_public()
    return {"deviceId": device_id, "signingKey": signing, "xpub": xpub,
            "cert": crypto.computer_cert(r, ke, device_id, signing, xpub)}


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
            recovery_code=recovery.normalize_code(doc["recoveryCode"]) if doc.get("recoveryCode") else None,
        )
    except (KeyError, TypeError, ValueError):
        log.warning("agent widget keys at %s are incomplete", path)
        return None


def _write(path: Path, keys: AccountKeys, *, with_code: bool = False) -> None:
    raw_data_key = keys.data_private.private_bytes(encoding=serialization.Encoding.Raw,
                                                   format=serialization.PrivateFormat.Raw,
                                                   encryption_algorithm=serialization.NoEncryption())
    doc: dict[str, Any] = {"ke": keys.ke, "k": crypto.b64url(keys.k), "dataKey": crypto.b64url(raw_data_key)}
    if keys.r is not None:
        doc["r"] = crypto.b64url(keys.r)
    if with_code and keys.recovery_code is not None:
        doc["recoveryCode"] = keys.recovery_code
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
    try:
        return _keys_from(blobs, keyring, contents, r)
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError("malformed key blobs") from exc


def _keys_from(blobs: dict[str, Any], keyring: dict[str, Any], contents: dict[str, Any], r: bytes) -> AccountKeys:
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


def _create_frame(relay: WidgetRelay, keys: AccountKeys, wrapped: dict[str, Any]) -> dict[str, Any]:
    assert keys.r is not None
    contents = {"K": crypto.b64url(keys.k),
                "computers": [_computer_entry(keys.r, 1, relay.device_id())],
                "phones": []}
    pub = crypto.data_key_public(keys.data_private)
    return {
        "ke": 1,
        "cert": contents["computers"][0]["cert"],
        "keyring": crypto.seal_keyring(keys.r, 1, contents),
        "dataKey": crypto.seal_data_key(keys.k, 1, keys.data_private),
        "dataKeyNotice": crypto.data_key_notice(keys.r, 1, pub),
        "recovery": wrapped,
    }


def _settle(keys: AccountKeys) -> None:
    """The relay stored the create: its code waits for the user, the keys
    become this computer's, and the pending file goes."""
    if keys.recovery_code is not None:
        recovery.save_pending_code(keys.recovery_code)
    save(AccountKeys(ke=keys.ke, k=keys.k, data_private=keys.data_private, r=keys.r))
    _drop_pending()


async def ensure(relay: WidgetRelay) -> AccountKeys:
    """The account's current keys, creating epoch 1 if the account has none.

    Raises :class:`NeedsRecoveryCode` when the account has keys this computer
    cannot open, and :class:`RelayError` for a refusal it cannot settle here.
    """
    global _keyed_relay
    held = load()
    if held is not None:
        await _ensure_recovery(relay, held)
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
        stored.recovery_code = pending.recovery_code
        _settle(stored)
        _keyed_relay = relay
        stored.recovery_code = None
        await _mark_recovery_pending(relay, "set")
        return stored
    if pending is None or pending.r is None:
        pending = AccountKeys(ke=1, k=crypto.random_key(), data_private=crypto.new_data_key(),
                              r=crypto.random_key(), recovery_code=recovery.new_recovery_code())
        _write(pending_path(), pending, with_code=True)
    elif pending.recovery_code is None:
        pending.recovery_code = recovery.new_recovery_code()
        _write(pending_path(), pending, with_code=True)
    wrapped = await asyncio.to_thread(recovery.wrap_recovery, pending.r, pending.recovery_code)
    try:
        await relay.keys_put(_create_frame(relay, pending, wrapped))
    except RelayError as exc:
        if exc.code == "KEYRING_EXISTS":
            # Lost the race: what was made for the create is erased here, and
            # the account's R comes only with the recovery code.
            _drop_pending()
            raise NeedsRecoveryCode() from exc
        raise
    _settle(pending)
    _keyed_relay = relay
    pending.recovery_code = None
    await _mark_recovery_pending(relay, "set")
    return pending


async def _ensure_recovery(relay: WidgetRelay, held: AccountKeys) -> None:
    """Once per run, for a computer that holds ``R``: settle a replacement
    whose answer never came, and give an account whose relay holds no
    ``recovery`` one. A relay that cannot answer now is asked again next
    time; publishing goes on either way."""
    global _recovery_checked
    if _recovery_checked or held.r is None:
        return
    try:
        pending = recovery.pending_recovery_code()
        if pending is not None and "blob" in pending:
            await replace_recovery(relay, held, resume=True)
        blobs = await relay.keys_get()
        stored = blobs.get("recovery")
        pending = recovery.pending_recovery_code()
        if pending is not None and "blob" not in pending and stored \
                and not await _opens(stored, pending["code"], held.r):
            # A code from a create that this relay does not hold: it opens nothing.
            log.warning("agent widgets: dropped a pending recovery code that no longer applies")
            recovery.drop_pending_code()
        if blobs.get("keyring") and not stored:
            await replace_recovery(relay, held, only_if_missing=True)
    except recovery.RecoveryChanged:
        pass  # another computer issued or replaced it: nothing is left to do here
    except Exception as exc:  # noqa: BLE001 - an unknown outcome is settled next time
        log.warning("agent widgets: recovery check failed (%s)", type(exc).__name__)
        return
    _recovery_checked = True


async def _opens(blob: Any, code: str, r: bytes) -> bool:
    try:
        return await asyncio.to_thread(recovery.open_recovery, blob, code) == r
    except (recovery.WrongRecoveryCode, ValueError):
        return False


async def _retry_pause() -> None:
    """A short random wait before trying a keyring or recovery write again,
    so two computers that collided do not collide again in step."""
    await asyncio.sleep(random.uniform(0.05, 0.25))


def _nonce_of(blob: Any) -> str | None:
    if blob is None:
        return None
    if not isinstance(blob, dict) or not isinstance(blob.get("nonce"), str):
        raise ValueError("malformed recovery")
    return blob["nonce"]


async def replace_recovery(relay: WidgetRelay, held: AccountKeys | None = None, *,
                           only_if_missing: bool = False, resume: bool = False) -> str | None:
    """:func:`_replace_recovery`, then the relay told that a new code waits
    to be written down on this computer (``recoveryPending``)."""
    code = await _replace_recovery(relay, held, only_if_missing=only_if_missing, resume=resume)
    if code is not None:
        await _mark_recovery_pending(relay, "set")
    return code


async def _replace_recovery(relay: WidgetRelay, held: AccountKeys | None = None, *,
                            only_if_missing: bool = False, resume: bool = False) -> str | None:
    """A new recovery code for the account: ``recovery`` is replaced and the
    old code stops working. The new code waits for the user to confirm it.

    The new ``recovery`` is wrapped once and written, with the code and the
    ``nonce`` of the ``recovery`` it replaces, to the pending file before it
    is sent; every retry sends that same blob. The put carries ``ke``,
    ``base`` (the keyring's ``nonce``) and ``recoveryBase`` (the replaced
    one's ``nonce``, null when there is none). Before each send the relay is
    read: holding this blob means it landed (an answer that was lost);
    holding another ``recovery`` than the one replaced means another
    computer replaced it first, and this code is dropped
    (:class:`recovery.RecoveryChanged`); only the keyring having moved means
    send again, once ``R`` still opens it. A refusal puts the pending file
    back as it was; a put whose outcome is unknown keeps it for
    :func:`ensure` to settle (``resume``). ``only_if_missing`` (the automatic
    issue) returns None when the account already has a ``recovery``. A put
    refused because the relay holds no cert for this computer (``no_cert``)
    adds it once with ``widget.keyring.join``, with the ``R`` that just
    opened the keyring, and sends the same blob again; a second ``no_cert``
    is raised.

    Raises :class:`NeedsRecoveryCode` when this computer holds no ``R`` or
    the account's keyring no longer opens with it (its ``R`` was replaced):
    an old ``R`` must never become the account's recovery.
    """
    held = held or load()
    if held is None or held.r is None:
        raise NeedsRecoveryCode()
    before = recovery.pending_recovery_code()
    mine: dict[str, Any] | None = before if resume else None
    if resume and (before is None or "blob" not in before):
        return None
    cert_added = False
    for attempt in range(_KEYRING_TRIES):
        if attempt:
            await _retry_pause()
        blobs = await relay.keys_get()
        keyring = blobs.get("keyring")
        if not keyring:
            raise NeedsRecoveryCode()
        try:
            crypto.open_keyring(held.r, keyring)
        except Exception as exc:  # noqa: BLE001 - any failure to open means another R
            if mine is not None:
                recovery.drop_pending_code()  # made with an R the account no longer has
            raise NeedsRecoveryCode() from exc
        current = _nonce_of(blobs.get("recovery"))
        if mine is None:
            if only_if_missing and current is not None:
                return None
            code = recovery.new_recovery_code()
            blob = await asyncio.to_thread(recovery.wrap_recovery, held.r, code)
            recovery.save_pending_code(code, replaces=current, blob=blob)
            mine = recovery.pending_recovery_code()
            assert mine is not None
        if current == mine["blob"]["nonce"]:
            return mine["code"]  # it landed: the answer was lost
        if current != mine["replaces"]:
            recovery.drop_pending_code()
            raise recovery.RecoveryChanged()
        try:
            frame = {"ke": keyring["ke"], "base": keyring["nonce"], "recoveryBase": mine["replaces"],
                     "recovery": mine["blob"]}
        except (KeyError, TypeError) as exc:
            raise ValueError("malformed keyring") from exc
        crypto.check_recovery_frame(frame)  # ValueError: nothing malformed is signed or sent
        # Signed afresh for every send: the same blob goes with this read's ke and base.
        frame["sig"] = crypto.sign_recovery_put(device_signing.private_key(), relay.device_id(), frame)
        try:
            await relay.keys_put(frame)
        except RelayError as exc:
            if exc.code == "STALE_KEY":
                # K moved to a newer epoch. Read again: R still opening the new
                # keyring means the same blob goes with the new ke and base; R
                # no longer opening it drops the code (above). Not refresh():
                # that one is for publishing.
                continue
            if exc.code == "ROTATING":
                raise  # the code and its blob stay pending; ensure sends them again later
            if exc.code == "BAD_REQUEST" and exc.details.get("reason") == "recovery_replayed":
                # A fresh nonce the relay calls replayed is a bug on one side (a
                # resend of the same blob is a success, a replacement elsewhere
                # KEYRING_CHANGED): logged, never sent again.
                log.error("agent widgets: the relay refused a new recovery as replayed")
                _put_back(before if not resume else None)
                raise
            if exc.code == "BAD_REQUEST" and exc.details.get("reason") == "no_cert" and not cert_added:
                try:
                    await _add_cert(relay, held.r, keyring)
                except RelayError as join_exc:
                    if join_exc.code not in ("KEYRING_CHANGED", "STALE_KEY"):
                        _put_back(before if not resume else None)
                        raise
                    continue  # the keyring moved: read it again; the next no_cert tries the join again
                cert_added = True
                continue
            if exc.code == "KEYRING_CHANGED":
                moved = exc.details.get("recoveryNonce", mine["replaces"])
                if moved == mine["blob"]["nonce"]:
                    return mine["code"]
                if moved != mine["replaces"]:
                    recovery.drop_pending_code()
                    raise recovery.RecoveryChanged() from exc
                continue  # only the keyring moved: read it again, check R, send the same blob
            _put_back(before if not resume else None)
            raise
        return mine["code"]
    _put_back(before if not resume else None)
    raise RelayError("KEYRING_CHANGED")


async def _add_cert(relay: WidgetRelay, r: bytes, keyring: dict[str, Any]) -> None:
    """This computer on the keyring again, with its cert, for a relay that
    has none for it: ``widget.keyring.join`` over the keyring just read
    (``ke`` and ``K`` unchanged)."""
    contents = crypto.open_keyring(r, keyring)
    device_id = relay.device_id()
    me = _computer_entry(r, keyring["ke"], device_id)
    contents["computers"] = [c for c in contents.get("computers") or []
                             if isinstance(c, dict) and c.get("deviceId") != device_id] + [me]
    await relay.keyring_join({"ke": keyring["ke"], "base": keyring["nonce"],
                              "keyring": crypto.seal_keyring(r, keyring["ke"], contents), "cert": me["cert"]})


def _put_back(before: dict[str, Any] | None) -> None:
    """After a refusal: the pending file as it was before this replacement."""
    if before is None:
        recovery.drop_pending_code()
        return
    extra = {"replaces": before["replaces"], "blob": before["blob"]} if "blob" in before else {}
    recovery.save_pending_code(before["code"], created_at=before["createdAt"], **extra)


async def join_with_code(relay: WidgetRelay, code: Any) -> AccountKeys:
    """Join the account with the recovery code (protocol "Joining"): read
    ``R`` from ``recovery``, take the keys, and add this computer to the
    keyring with a ``cert`` signed by the account signing key, sent as
    ``widget.keyring.join``. ``ke`` and ``K`` stay as they are.

    Raises :class:`recovery.BadRecoveryCode` for text that is not a code,
    :class:`recovery.WrongRecoveryCode` when it does not open ``recovery``,
    :class:`recovery.NoAccountRecovery` when the account has no keys or no
    ``recovery`` yet, ValueError for blobs that do not check out, and
    :class:`RelayError` for a refusal (``KEYRING_CHANGED`` or ``STALE_KEY``
    only after :data:`_KEYRING_TRIES` tries, each on a fresh read).
    """
    typed = recovery.normalize_code(code)
    opened: tuple[str, bytes] | None = None  # (the recovery blob it came from, R)
    for attempt in range(_KEYRING_TRIES):
        if attempt:
            await _retry_pause()
        blobs = await relay.keys_get()
        keyring = blobs.get("keyring")
        if not keyring or not blobs.get("recovery"):
            raise recovery.NoAccountRecovery()
        seen = json.dumps(blobs["recovery"], sort_keys=True)
        if opened is None or opened[0] != seen:
            # Argon2id only when the recovery blob changed since the last try.
            opened = (seen, await asyncio.to_thread(recovery.open_recovery, blobs["recovery"], typed))
        r = opened[1]
        try:
            stored = _from_stored(blobs, r)
        except NeedsRecoveryCode as exc:
            raise ValueError("recovery does not open the keyring") from exc
        held = load()
        if held is not None and stored.ke < held.ke:
            raise ValueError("the relay offered an older key epoch")
        contents = crypto.open_keyring(r, keyring)
        device_id = relay.device_id()
        me = _computer_entry(r, stored.ke, device_id)
        computers = [c for c in contents.get("computers") or [] if isinstance(c, dict)]
        account_pub = crypto.account_signing_key(r).public_key()
        listed = any(c.get("deviceId") == device_id and c.get("signingKey") == me["signingKey"]
                     and c.get("xpub") == me["xpub"]
                     and crypto.check_computer_cert(account_pub, stored.ke, c.get("cert"), c.get("xpub")) for c in computers)
        if not listed:
            contents["computers"] = [c for c in computers if c.get("deviceId") != device_id] + [me]
            try:
                base = keyring["nonce"]
            except (KeyError, TypeError) as exc:
                raise ValueError("malformed keyring") from exc
            try:
                await relay.keyring_join({"ke": stored.ke, "base": base,
                                          "keyring": crypto.seal_keyring(r, stored.ke, contents),
                                          "cert": me["cert"]})
            except RelayError as exc:
                if exc.code in ("KEYRING_CHANGED", "STALE_KEY"):
                    continue
                raise
        save(stored)
        _drop_pending()
        return stored
    raise RelayError("KEYRING_CHANGED")


async def on_computer_left(device_id: str, reason: str = "") -> None:
    """The relay's ``widget.computer.left`` {deviceId, reason}: another
    computer left the keyring (``reason`` "signed-out" when it signed out).
    Reads the account's keys again so this computer follows the list the
    relay now holds; never rotates (the computer that removes one does).
    Nothing to do for this computer itself, which left by signing out, or
    without a relay or ``R``. A relay that cannot answer now is read again on
    the next ``STALE_KEY``."""
    relay = current_relay()
    if relay is None or device_id == relay.device_id():
        return
    held = load()
    log.info("agent widgets: computer %s left the keyring (%s)", device_id, reason or "no reason")
    if held is None or held.r is None:
        return
    try:
        await refresh(relay, held)
    except NeedsRecoveryCode:
        log.warning("agent widgets: after a computer left, the keyring no longer opens with this computer's R")
    except (RelayError, ValueError) as exc:
        log.warning("agent widgets: keys not read again after a computer left (%s)", type(exc).__name__)


async def _mark_recovery_pending(relay: WidgetRelay, state: str) -> None:
    """``widget.recovery.pending`` {state}: "set" once a new code is stored
    and waits to be written down here, "clear" once the user confirmed it.
    Best effort: a relay that cannot answer is read again on the next
    ``keys.get``."""
    global _pending_mark, _keyed_relay
    mark = getattr(relay, "recovery_pending", None)
    if mark is None:
        return
    try:
        answer = await mark(state)
    except Exception as exc:  # noqa: BLE001 - the code itself is settled either way
        log.warning("agent widgets: recovery pending not marked %s (%s)", state, type(exc).__name__)
        return
    if isinstance(answer, dict) and "recoveryPending" in answer:
        _pending_mark = (relay, answer["recoveryPending"])
        _keyed_relay = relay


async def recovery_confirmed() -> None:
    """The user wrote the new code down: the relay stops showing it as waiting."""
    relay = current_relay()
    if relay is not None:
        await _mark_recovery_pending(relay, "clear")


def _elsewhere(mark: Any, relay: WidgetRelay) -> dict[str, Any] | None:
    if not isinstance(mark, dict) or mark.get("deviceId") == relay.device_id():
        return None
    return {name: mark.get(name) for name in ("deviceId", "name", "at")}


async def recovery_elsewhere() -> dict[str, Any] | None:
    """``{deviceId, name, at}`` of another computer whose new recovery code
    waits to be written down, or None (none, this computer's own, or no
    relay). Read from the relay once per relay, then kept up to date by
    :func:`on_recovery_pending_changed`."""
    global _pending_mark, _keyed_relay
    relay = current_relay()
    if relay is None:
        return None
    if _pending_mark is None or _pending_mark[0] is not relay:
        try:
            blobs = await relay.keys_get()
        except Exception as exc:  # noqa: BLE001 - shown as none until it can be read
            log.warning("agent widgets: recovery pending not read (%s)", type(exc).__name__)
            return None
        _pending_mark = (relay, blobs.get("recoveryPending"))
        if blobs.get("keyring"):
            _keyed_relay = relay
    return _elsewhere(_pending_mark[1], relay)


def recovery_available() -> bool | None:
    """Whether a recovery code can be entered or replaced: the linked relay
    said the account has widget keys. This computer need not hold them (a new
    one joins with the code). None when that is not known now: no relay, or
    one that did not answer. Known once :func:`recovery_elsewhere` read this
    relay."""
    relay = current_relay()
    if relay is None:
        return None
    if _keyed_relay is relay:
        return True
    return False if _pending_mark is not None and _pending_mark[0] is relay else None


async def on_recovery_pending_changed(recovery_pending: Any) -> None:
    """The relay's ``widget.recovery.pending.changed`` {recoveryPending}: kept,
    and the windows told (``agent_widgets.recovery.changed`` {elsewhere})."""
    global _pending_mark, _keyed_relay
    relay = current_relay()
    if relay is None:
        return
    _pending_mark = (relay, recovery_pending)
    _keyed_relay = relay  # only an account with keys has a recovery to wait for
    from agent_team_backend import app
    from agent_team_backend.ipc import make_event

    await app.broadcast_main_windows(make_event("agent_widgets.recovery.changed",
                                                {"elsewhere": _elsewhere(recovery_pending, relay)}))


def _reset_for_test() -> None:
    global _recovery_checked, _pending_mark, _keyed_relay
    _recovery_checked = False
    _pending_mark = None
    _keyed_relay = None
    keys_path().unlink(missing_ok=True)
    pending_path().unlink(missing_ok=True)
    exchange_path().unlink(missing_ok=True)
    recovery.drop_pending_code()
