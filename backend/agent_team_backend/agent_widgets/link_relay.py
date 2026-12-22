"""The widget relay over this machine's Navide-Server link (server_link).

:class:`ServerLinkRelay` sends the computer's ``widget.*`` frames as link
requests and turns the server's refusals into :class:`RelayError`, the same
codes and details :class:`MemoryRelay` raises. server_link sets one with
:func:`relay.set_relay` once a connection is authenticated and takes it away
when the connection ends, and hands the server's ``widget.*`` and
``mobile.widgetKey.request`` pushes to :func:`on_event`.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Protocol

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from agent_team_backend import device_signing, mobile_pairing

from . import crypto, keys, rotation, service
from .relay import RelayError

log = logging.getLogger(__name__)

#: The link's own refusals for a request it could not carry.
_LINK_DOWN = frozenset({"LINK_OFFLINE", "LINK_UNAUTHORIZED"})
#: Refused while the link still uses a token from before per-device tokens:
#: writes wait until the link has rotated it (server_link's token rotation).
LEGACY_TOKEN = "LEGACY_TOKEN"
#: Tries of a keyring update that another computer keeps beating.
_KEYRING_TRIES = 5


class Link(Protocol):
    """What this relay needs of a ServerLink."""

    _device_id: str
    _authenticated: bool
    _legacy_token: bool
    _widget_grant_removed: bool

    async def _carry(self, msg_type: str, payload: dict[str, Any]) -> dict[str, Any]: ...


def _refusal(reply: dict[str, Any]) -> RelayError:
    error = reply.get("error") if isinstance(reply.get("error"), dict) else {}
    code = str(error.get("code") or "BAD_REQUEST").upper()
    if code in _LINK_DOWN:
        code = "UNAVAILABLE"
    details = dict(error.get("details")) if isinstance(error.get("details"), dict) else {}
    if "dataKeyNotice" in details and "notice" not in details:
        details["notice"] = details.pop("dataKeyNotice")
    return RelayError(code, str(error.get("message") or ""), details)


class ServerLinkRelay:
    """The relay's widget store, reached over one ServerLink."""

    def __init__(self, link: Link) -> None:
        self._link = link
        self._quota: dict[str, Any] | None = None

    def device_id(self) -> str:
        """The ``deviceId`` the server knows this connection by (the hello's
        ``deviceId``), read again at every call so a reconnect's is used.
        While the link is not authenticated it may still hold a candidate the
        server is about to refuse, so nothing is given out then."""
        if not self._link._authenticated or not self._link._device_id:
            raise RelayError("UNAVAILABLE", "the Navide-Server link is not signed in")
        return self._link._device_id

    def grant_removed(self) -> bool:
        """Whether this connection's hello reply said ``widgetGrantRemoved: 1``."""
        return bool(getattr(self._link, "_widget_grant_removed", False))

    async def _call(self, msg_type: str, payload: dict[str, Any], *, write: bool = False) -> dict[str, Any]:
        if write and self._link._legacy_token:
            raise RelayError(LEGACY_TOKEN, "this computer's Navide-Server token is being renewed; try again shortly",
                             {"reason": "legacy_token"})
        reply = await self._link._carry(msg_type, payload)
        if not reply.get("ok"):
            raise _refusal(reply)
        body = reply.get("payload")
        return body if isinstance(body, dict) else {}

    async def keys_get(self) -> dict[str, Any]:
        return await self._call("widget.keys.get", {})

    async def keys_put(self, frame: dict[str, Any]) -> dict[str, Any]:
        return await self._call("widget.keys.put", frame, write=True)

    async def keyring_join(self, frame: dict[str, Any]) -> dict[str, Any]:
        return await self._call("widget.keyring.join", frame, write=True)

    async def put(self, envelope: dict[str, Any]) -> int:
        body = await self._call("widget.put", {"envelope": envelope}, write=True)
        return int(body.get("cursor") or 0)

    async def quota(self) -> dict[str, Any] | None:
        return dict(self._quota) if self._quota is not None else None

    def note_quota(self, payload: Any) -> None:
        if isinstance(payload, dict) and isinstance(payload.get("limits"), dict):
            self._quota = {"limits": dict(payload["limits"]), "used": dict(payload.get("used") or {})}

    # -- key rotation (agent_widgets.rotation drives these) -----------------

    async def rotate_status(self) -> dict[str, Any]:
        return await self._call("widget.rotate.status", {})

    async def rotate_begin(self, ke: int) -> dict[str, Any]:
        return await self._call("widget.rotate.begin", {"ke": ke}, write=True)

    async def rotate_renew(self) -> dict[str, Any]:
        return await self._call("widget.rotate.renew", {})

    async def rotate_stage(self, frame: dict[str, Any]) -> dict[str, Any]:
        return await self._call("widget.rotate.stage", frame, write=True)

    async def rotate_commit(self, frame: dict[str, Any]) -> dict[str, Any]:
        return await self._call("widget.rotate.commit", frame, write=True)

    async def sync(self, cursor: int) -> dict[str, Any]:
        return await self._call("widget.sync", {"cursor": cursor})

    # -- phones ---------------------------------------------------------------

    async def grant_key(self, phone_id: str, grant: dict[str, Any]) -> dict[str, Any]:
        """``mobile.widgetKey`` to one phone, through the relay."""
        return await self._call("mobile.widgetKey", {"phoneId": phone_id, **grant})

    async def recovery_pending(self, state: str) -> dict[str, Any]:
        """``widget.recovery.pending {state}``: "set" once this computer's
        recovery put went through, "clear" by any computer."""
        return await self._call("widget.recovery.pending", {"state": state})

    async def removed_ack(self, req_id: str) -> None:
        await self._call("widget.removed.ack", {"reqId": req_id})


# ---- the server's pushes ----------------------------------------------------


async def _hook(module: str, name: str, *args: Any, **kwargs: Any) -> None:
    """A handler another part of the widget code provides; absent until it lands."""
    import importlib

    try:
        target = getattr(importlib.import_module(f"{__package__}.{module}"), name, None)
    except ImportError:
        target = None
    if target is None:
        log.debug("agent widgets: no %s.%s yet; ignoring", module, name)
        return
    result = target(*args, **kwargs)
    if asyncio.iscoroutine(result):
        await result


async def leaving(*, phones: list[str] = (), computers: list[str] = ()) -> None:
    """A phone was unpaired or revoked here, or this computer unpaired another
    one: the widget keys rotate without it. The removal has already happened,
    so a failure here is logged and never undoes it."""
    try:
        await _hook("rotation", "request", leaving_phones=list(phones), leaving_computers=list(computers))
    except Exception:  # noqa: BLE001 - the unpair stands either way
        log.warning("agent widgets: could not ask for a key rotation", exc_info=True)


async def on_link_up(relay: ServerLinkRelay) -> None:
    """A connection was authenticated and the relay set: send what waited,
    and let a rotation that was cut short go on."""
    try:
        await service.flush()
    except Exception:  # noqa: BLE001 - the next connection tries again
        log.exception("agent widgets: sending the waiting widgets failed")
    await _hook("rotation", "on_link_up")


async def on_event(relay: ServerLinkRelay, msg_type: str, payload: Any) -> None:
    """One push from the server for the widget code."""
    data = payload if isinstance(payload, dict) else {}
    if msg_type == "widget.quota":
        relay.note_quota(data)
    elif msg_type == "widget.rotate.needed":
        await _hook("rotation", "on_rotate_needed", data)
    elif msg_type == "widget.rotated":
        await _hook("rotation", "on_rotated", data)
    elif msg_type == "widget.computer.left":
        device_id = str(data.get("deviceId") or "")
        if device_id:
            await _hook("keys", "on_computer_left", device_id, reason=str(data.get("reason") or ""))
    elif msg_type == "widget.recovery.pending.changed":
        await _hook("keys", "on_recovery_pending_changed", data.get("recoveryPending"))
    elif msg_type == "widget.removed":
        await on_phone_removed(relay, data)
    elif msg_type == "mobile.widgetKey.request":
        await answer_key_request(relay, data)
    else:
        # widget.changed and anything newer: nothing on this computer reads it yet.
        log.debug("agent widgets: %s is not wired; ignoring it", msg_type)


# ---- a phone removed a widget ------------------------------------------------


async def on_phone_removed(relay: ServerLinkRelay, data: dict[str, Any]) -> None:
    """``widget.removed {reqId, phoneId, envelope}``: a ``removed`` envelope a
    phone made. Taken only from a phone this computer is paired with, when it
    opens under ``K`` and carries that phone's signature; then the widget is
    marked removed here (nothing is sent back). Acknowledged once handled, or
    the relay sends it again on every reconnect."""
    req_id = data.get("reqId")
    phone_id = str(data.get("phoneId") or "")
    envelope = data.get("envelope")
    if not isinstance(req_id, str) or not req_id:
        return
    try:
        why = await asyncio.to_thread(_check_removal, phone_id, envelope)
        if why:
            log.info("agent widgets: a phone's removal was not taken (%s)", why)
        else:
            inner = _open_removal(envelope)
            await service.removed_on_phone(str(inner["id"]), int(envelope["rev"]), phone_id)
    except Exception:  # noqa: BLE001 - acknowledged all the same: it would never pass
        log.exception("agent widgets: a phone's removal could not be applied")
    try:
        await relay.removed_ack(req_id)
    except RelayError as exc:
        log.info("agent widgets: acknowledging a phone's removal failed (%s)", exc.code)


def _open_removal(envelope: dict[str, Any]) -> dict[str, Any]:
    held = keys.load()
    if held is None:
        raise ValueError("no account keys")
    return crypto.open_envelope(held.k, envelope)


def _check_removal(phone_id: str, envelope: Any) -> str:
    """Why a phone's removal is not taken, or "". Blocking."""
    if not isinstance(envelope, dict) or envelope.get("kind") != "removed":
        return "not_a_removal"
    phone = mobile_pairing.trusted_phone(phone_id)
    if phone is None:
        return "unknown_phone"
    held = keys.load()
    if held is None or envelope.get("ke") != held.ke:
        return "other_epoch"
    try:
        inner = crypto.open_envelope(held.k, envelope)
        public = Ed25519PublicKey.from_public_bytes(crypto.from_b64url(str(phone.get("publicKey") or "")))
    except (KeyError, TypeError, ValueError) as exc:
        return f"unopened:{type(exc).__name__}"
    except Exception:  # noqa: BLE001 - a failed decryption is any of several errors
        return "unopened"
    if inner.get("by") != f"phone:{phone_id}" or not crypto.check_signature(public, envelope, inner):
        return "bad_signature"
    return ""


# ---- a phone asks for K ------------------------------------------------------


def _request_message(req_id: str, phone_id: str, device_id: str, xpub: str, sent_at: Any) -> bytes:
    return f"navide/mobile-widget-key/v1\n{req_id}\n{phone_id}\n{device_id}\n{xpub}\n{sent_at}".encode("utf-8")


async def answer_key_request(relay: ServerLinkRelay, data: dict[str, Any]) -> None:
    """``mobile.widgetKey.request {reqId, deviceId, xpub, sentAt, sig, phoneId}``:
    a paired phone that is not leaving gets ``K`` sealed to its ``xpub``,
    after it is on the keyring's phone list. Anything else gets no answer."""
    req_id, phone_id, xpub = data.get("reqId"), str(data.get("phoneId") or ""), data.get("xpub")
    if not isinstance(req_id, str) or not isinstance(xpub, str):
        return
    try:
        device_id = relay.device_id()
    except RelayError:
        return
    why = await asyncio.to_thread(
        mobile_pairing.check_signed, phone_id, str(data.get("deviceId") or ""), device_id, data.get("sentAt"),
        data.get("sig"), _request_message(req_id, phone_id, device_id, xpub, data.get("sentAt")),
        f"widgetKey:{phone_id}:{req_id}")
    if why:
        log.info("agent widgets: a phone's key request was refused (%s)", why)
        return
    held = await asyncio.to_thread(keys.load)
    if held is None or held.r is None:
        log.info("agent widgets: a phone asked for the widget key, and this computer holds none to give")
        return
    try:
        status = await relay.rotate_status()
        if phone_id in (status.get("leaving") or []):
            log.info("agent widgets: a leaving phone asked for the widget key; not answered")
            return
        phone = await asyncio.to_thread(mobile_pairing.trusted_phone, phone_id)
        signing_key = str((phone or {}).get("publicKey") or "")
        try:
            await _send_grant(relay, held, device_id, phone_id, req_id, signing_key, xpub)
        except RelayError as exc:
            if exc.code != "BAD_REQUEST" or exc.details.get("reason") != "removed_listed":
                raise
            # The relay holds no computer list for these keys yet (made before it kept one, never
            # rotated since): one rotation stores it, then the grant goes once more.
            log.info("agent widgets: a key grant was refused as removed_listed; rotating once, then sending again")
            await rotation.rotate(relay, force=True)
            held = await asyncio.to_thread(keys.load)
            if held is None or held.r is None:
                return
            await _send_grant(relay, held, device_id, phone_id, req_id, signing_key, xpub)
    except (RelayError, ValueError, keys.NeedsRecoveryCode, rotation.RotationAborted) as exc:
        log.info("agent widgets: a phone's key request was not answered (%s)",
                 getattr(exc, "code", type(exc).__name__))


async def _send_grant(relay: ServerLinkRelay, held: keys.AccountKeys, device_id: str, phone_id: str, req_id: str,
                      signing_key: str, xpub: str) -> None:
    """``K`` to the phone, once it is on the keyring's phone list: v2 with the
    keyring's ``removed`` when the relay carries it, v1 otherwise."""
    ke, removed = await _keep_phone(relay, held.r, phone_id, signing_key, xpub)
    if ke != held.ke:
        held = await keys.refresh(relay, held)
    account_pub = crypto.ed25519_public(crypto.account_signing_key(held.r))
    grant = crypto.key_grant(k=held.k, ke=held.ke, device_id=device_id, phone_id=phone_id, req_id=req_id,
                             xpub=xpub, account_sign_pub=account_pub,
                             removed=[d for d in removed if d != device_id] if relay.grant_removed() else None,
                             signer=device_signing.private_key())
    await relay.grant_key(phone_id, grant)


async def _keep_phone(relay: ServerLinkRelay, r: bytes, phone_id: str, signing_key: str,
                      xpub: str) -> tuple[int, list[str]]:
    """The phone on the keyring's ``phones`` as ``{phoneId, signingKey, xpub}``
    (replacing an older entry of that phoneId), by compare-and-set on the
    keyring; the keyring's ``ke`` and its ``removed`` (the grant signs it)."""
    for _ in range(_KEYRING_TRIES):
        keyring = (await relay.keys_get()).get("keyring")
        if not isinstance(keyring, dict):
            raise ValueError("the account has no keyring")
        contents = crypto.open_keyring(r, keyring)
        entry = {"phoneId": phone_id, "signingKey": signing_key, "xpub": xpub}
        # A computer on the keyring's list (one removed and joined again) is never sent as removed.
        listed = {c.get("deviceId") for c in contents.get("computers") or [] if isinstance(c, dict)}
        prior = contents.get("removed") if isinstance(contents.get("removed"), list) else []
        removed = [d for d in prior if isinstance(d, str) and d not in listed]
        phones = [p for p in contents.get("phones") or [] if isinstance(p, dict)]
        if entry in phones:
            return int(keyring["ke"]), removed
        contents["phones"] = [p for p in phones if p.get("phoneId") != phone_id] + [entry]
        try:
            await relay.keys_put({"ke": keyring["ke"], "base": keyring["nonce"],
                                  "keyring": crypto.seal_keyring(r, keyring["ke"], contents)})
            return int(keyring["ke"]), removed
        except RelayError as exc:
            if exc.code != "KEYRING_CHANGED":
                raise
    raise RelayError("KEYRING_CHANGED")
