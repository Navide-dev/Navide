"""The relay as the widget service sees it: the computer → relay ``widget.*``
frames of the protocol ("Publishing from a computer", "The account's keys").

The computer link that carries these frames to the Navide-Server is not part
of this release line yet, so nothing registers a relay by default: widgets are
checked, kept on this machine and marked waiting until one is set with
:func:`set_relay`. :class:`MemoryRelay` keeps the protocol's rules in memory,
for tests and for working on the computer's side alone.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections import deque
from typing import Any, Protocol

from . import crypto

#: The free quota at launch (protocol "Quota"). The relay owns the real
#: numbers; these are only MemoryRelay's.
DEFAULT_LIMITS = {"storageBytes": 5_000_000, "widgets": 10, "writesPerMinute": 30}


class RelayError(Exception):
    """A refusal in the computer link's error envelope: ``code`` in capitals
    (``QUOTA_FULL``, ``ROTATING``, ``STALE_KEY``, ``KEYRING_EXISTS``,
    ``KEYRING_CHANGED``, ``BUSY``, ``LOCK_LOST``, ``BAD_REQUEST``,
    ``UNAVAILABLE``, ``REVOKED`` — this computer was removed or its token
    revoked, refused before anything else; ``NOT_FOUND`` — the account has no
    keys yet) and its ``details``."""

    def __init__(self, code: str, message: str = "", details: dict[str, Any] | None = None) -> None:
        super().__init__(message or code)
        self.code = code
        self.details = details or {}


class WidgetRelay(Protocol):
    def device_id(self) -> str:
        """This computer's ``deviceId`` as the relay knows it (the envelope's ``by``)."""

    def grant_removed(self) -> bool:
        """Whether the relay carries a key grant's ``removed`` to the phone
        (``widgetGrantRemoved: 1`` in its hello reply): a grant is v2 then,
        and v1 otherwise."""

    async def keys_get(self) -> dict[str, Any]:
        """``widget.keys.get`` → ``{keyring?, dataKey?, dataKeyNotice?, recovery?}``."""

    async def keys_put(self, frame: dict[str, Any]) -> dict[str, Any]:
        """``widget.keys.put`` (the frame without ``type``/``reqId``) → ``{ke}``;
        a recovery put → ``{ke, recoveryNonce}``, the stored recovery's nonce
        (also when the same blob was already stored)."""

    async def keyring_join(self, frame: dict[str, Any]) -> dict[str, Any]:
        """``widget.keyring.join`` ``{ke, base, keyring, cert}`` → ``{ke}``."""

    async def put(self, envelope: dict[str, Any]) -> int:
        """``widget.put`` → the account ``cursor``."""

    async def quota(self) -> dict[str, Any] | None:
        """The last ``widget.quota`` ``{limits, used}``, or None before one arrived."""

    async def recovery_pending(self, state: str) -> dict[str, Any]:
        """``widget.recovery.pending`` ``{state: "set"|"clear"}`` →
        ``{recoveryPending}``: whether a new recovery code waits to be written
        down on some computer (``keys_get`` carries it too)."""


_relay: WidgetRelay | None = None
_relay_lock = threading.Lock()


def set_relay(relay: WidgetRelay | None) -> None:
    global _relay
    with _relay_lock:
        _relay = relay


def current_relay() -> WidgetRelay | None:
    with _relay_lock:
        return _relay


#: The relay's limits, as the Navide-Server checks them.
MAX_ITEM = 64 * 1024
MAX_COMPUTERS = 64
_PARAM_FIELDS = ("alg", "v", "m", "t", "p")
_B64U_RE = re.compile(r"[A-Za-z0-9_-]+")
_DEVICE_ID_RE = re.compile(r"[A-Za-z0-9._:-]{8,128}")


def _bad(reason: str | None = None) -> RelayError:
    return RelayError("BAD_REQUEST", details={"reason": reason} if reason else None)


def _b64u(value: Any, low: int, high: int) -> bool:
    return isinstance(value, str) and low <= len(value) <= high and bool(_B64U_RE.fullmatch(value))


def _strict_b64u(value: Any, low: int, high: int) -> bool:
    return _b64u(value, low, high) and len(value) % 4 != 1


def _pos_int(value: Any) -> bool:
    return type(value) is int and value > 0


def _bytes_of(value: Any) -> int:
    return len(json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))


def _parse_blob(value: Any) -> dict[str, Any] | None:
    """A key blob or notice: an object of at most :data:`MAX_ITEM` bytes."""
    if value is None:
        return None
    if not isinstance(value, dict) or _bytes_of(value) > MAX_ITEM:
        raise _bad()
    return value


def _parse_recovery(value: Any) -> dict[str, Any] | None:
    """``{salt, params:{alg, v, m, t, p}, nonce, ct}`` and nothing else, in
    shape only: the relay never opens it."""
    if value is None:
        return None
    params = value.get("params") if isinstance(value, dict) else None
    if (not isinstance(value, dict) or _bytes_of(value) > MAX_ITEM
            or not set(value) <= {"salt", "params", "nonce", "ct"}
            or not _strict_b64u(value.get("salt"), 11, 256) or not _strict_b64u(value.get("nonce"), 16, 16)
            or not _strict_b64u(value.get("ct"), 1, MAX_ITEM)
            or not isinstance(params, dict) or not set(params) <= set(_PARAM_FIELDS)
            or params.get("alg") != "argon2id"
            or not all(type(params.get(k)) is int and 0 <= params[k] <= 2**53 - 1 for k in ("v", "m", "t", "p"))):
        raise _bad()
    return value


def _is_cert(cert: Any) -> bool:
    """``{deviceId, signingKey, xpub, sig}`` (v2), checked in shape only."""
    return (isinstance(cert, dict) and set(cert) <= {"deviceId", "signingKey", "xpub", "sig"}
            and isinstance(cert.get("deviceId"), str) and bool(_DEVICE_ID_RE.fullmatch(cert["deviceId"]))
            and _strict_b64u(cert.get("signingKey"), 43, 43) and _strict_b64u(cert.get("xpub"), 43, 43)
            and _strict_b64u(cert.get("sig"), 86, 86))


def _kept_cert(cert: dict[str, Any]) -> dict[str, Any]:
    return {"deviceId": cert["deviceId"], "signingKey": cert["signingKey"], "xpub": cert["xpub"],
            "sig": cert["sig"]}


def _same_recovery(sent: dict[str, Any], held: dict[str, Any]) -> bool:
    """The idempotence check: field by field, the whole blob."""
    return (all(sent.get(name) == held.get(name) for name in ("salt", "nonce", "ct"))
            and isinstance(held.get("params"), dict)
            and all(sent["params"].get(name) == held["params"].get(name) for name in _PARAM_FIELDS))


class MemoryRelay:
    """The relay's widget store in memory, with its refusals."""

    def __init__(self, device_id: str = "memory-computer", limits: dict[str, int] | None = None,
                 clock: Any = time.monotonic) -> None:
        self._device_id = device_id
        self.limits = dict(limits or DEFAULT_LIMITS)
        self._clock = clock
        self.blobs: dict[str, Any] = {}
        #: The computers' certs the relay keeps in the clear (``computers:[cert]``).
        self.computer_certs: list[dict[str, Any]] = []
        #: Computers removed from the account (or whose token was revoked):
        #: every widget frame from them is REVOKED.
        self.revoked: set[str] = set()
        #: Every recovery ``nonce`` that was replaced (never the current one):
        #: one sent again is refused as replayed.
        self.replaced_nonces: set[str] = set()
        #: (wid, kind) → envelope; a ``removed`` replaces both of its wid.
        self.envelopes: dict[tuple[str, str], dict[str, Any]] = {}
        self.cursor = 0
        self.rotating = False
        #: ``recoveryPending``: null, or {deviceId, name, at} of the computer whose new code waits.
        self.recovery_mark: dict[str, Any] | None = None
        self._writes: deque[float] = deque()
        #: Whether this relay says ``widgetGrantRemoved: 1`` (the Navide-Server from Q2 on).
        self.carries_grant_removed = True

    def device_id(self) -> str:
        return self._device_id

    def grant_removed(self) -> bool:
        return self.carries_grant_removed

    def _live(self) -> None:
        """Before every widget frame: a removed computer is refused, signed or not."""
        if self._device_id in self.revoked:
            raise RelayError("REVOKED")

    def _changed(self) -> RelayError:
        keyring, held = self.blobs["keyring"], self.blobs.get("recovery")
        return RelayError("KEYRING_CHANGED", details={
            "ke": keyring["ke"], "keyringNonce": keyring.get("nonce"),
            "recoveryNonce": held.get("nonce") if held else None})

    def _stale(self) -> RelayError:
        return RelayError("STALE_KEY", details={"ke": self.blobs["keyring"]["ke"],
                                                "notice": self.blobs.get("dataKeyNotice")})

    async def keys_get(self) -> dict[str, Any]:
        self._live()
        blobs = {name: blob for name, blob in self.blobs.items() if blob is not None}
        # recoveryPending comes once the account has a keyring; no keys at all is {}.
        return {**blobs, "recoveryPending": self.recovery_mark} if "keyring" in blobs else blobs

    async def keys_put(self, frame: dict[str, Any]) -> dict[str, Any]:
        """In the Navide-Server's order: the first keys (a cert and all three
        blobs), a keyring change over ``base``, or a recovery on its own, a
        compare-and-set over ``base`` and ``recoveryBase``. Nothing is stored
        unless every check passes."""
        self._live()
        keyring = _parse_blob(frame.get("keyring"))
        data_key = _parse_blob(frame.get("dataKey"))
        notice = _parse_blob(frame.get("dataKeyNotice"))
        sent = _parse_recovery(frame.get("recovery"))
        if keyring is None and data_key is None and notice is None and sent is None:
            raise _bad()
        ke = frame.get("ke")
        stored = self.blobs.get("keyring")
        creating = data_key is not None or notice is not None or (keyring is not None and stored is None)
        if creating and stored is not None:
            raise RelayError("KEYRING_EXISTS", details={"ke": stored["ke"]})
        if keyring is not None and not creating and self.rotating:
            raise RelayError("ROTATING")
        if sent is not None and keyring is not None and not creating:
            raise _bad()  # outside the first keys, recovery is replaced on its own
        if "ke" in frame and not _pos_int(ke):
            raise _bad()
        if any(b is not None and b.get("ke") != ke for b in (keyring, data_key, notice)):
            raise _bad()
        if creating:
            cert = frame.get("cert")
            if ke != 1 or keyring is None or data_key is None or notice is None or not _is_cert(cert) \
                    or cert["deviceId"] != self._device_id:
                raise _bad()
            self.blobs.update({"keyring": keyring, "dataKey": data_key, "dataKeyNotice": notice})
            if sent is not None:
                self.blobs["recovery"] = sent
                self.recovery_mark = None
            self.computer_certs = [_kept_cert(cert)]
            return {"ke": 1}
        if keyring is not None:
            if ke != stored["ke"]:
                raise _bad()
            if not isinstance(frame.get("base"), str) or frame["base"] != stored.get("nonce"):
                raise self._changed()
            self.blobs["keyring"] = keyring
            return {"ke": stored["ke"]}
        base, recovery_base = frame.get("base"), frame.get("recoveryBase", "")
        if not _pos_int(ke) or not _strict_b64u(base, 1, 256) \
                or (recovery_base is not None and not _strict_b64u(recovery_base, 1, 256)):
            raise _bad()
        if stored is None:
            raise RelayError("NOT_FOUND")
        if "sig" not in frame:
            raise _bad("unsigned")
        self._check_signature(frame)
        if self.rotating:
            raise RelayError("ROTATING")
        held = self.blobs.get("recovery")
        if held is not None and _same_recovery(sent, held):
            return {"ke": stored["ke"], "recoveryNonce": held["nonce"]}
        nonce = sent["nonce"]
        if nonce in self.replaced_nonces or (held is not None and nonce == held.get("nonce")):
            # A replaced nonce again, or the current one with other contents.
            raise _bad("recovery_replayed")
        if ke != stored["ke"]:
            raise self._stale()
        if base != stored.get("nonce") or recovery_base != (held.get("nonce") if held else None):
            raise self._changed()
        if held is not None:
            self.replaced_nonces.add(held.get("nonce"))
        self.blobs["recovery"] = sent
        self.recovery_mark = None  # any recovery put that lands clears it
        return {"ke": stored["ke"], "recoveryNonce": nonce}

    def _check_signature(self, frame: dict[str, Any]) -> None:
        """A recovery put's ``sig`` by the sending computer's pairing key, as
        its cert on the list names it."""
        if not _strict_b64u(frame.get("sig"), 86, 86):
            raise _bad()
        cert = next((c for c in self.computer_certs if c.get("deviceId") == self._device_id), None)
        if cert is None:
            raise _bad("no_cert")
        if not crypto.check_recovery_put(str(cert.get("signingKey")), self._device_id, frame):
            raise _bad("bad_signature")

    async def keyring_join(self, frame: dict[str, Any]) -> dict[str, Any]:
        self._live()
        blob = _parse_blob(frame.get("keyring"))
        cert = frame.get("cert")
        if blob is None or not _is_cert(cert):
            raise _bad()
        stored = self.blobs.get("keyring")
        if stored is None:
            raise RelayError("NOT_FOUND")
        if self.rotating:
            raise RelayError("ROTATING")
        if frame.get("ke") != stored["ke"] or blob.get("ke") != stored["ke"]:
            raise self._stale()
        if not isinstance(frame.get("base"), str) or frame["base"] != stored.get("nonce"):
            raise self._changed()
        if cert["deviceId"] != self._device_id:
            raise _bad()
        computers = [c for c in self.computer_certs if c.get("deviceId") != self._device_id] + [_kept_cert(cert)]
        if len(computers) > MAX_COMPUTERS or _bytes_of(computers) > MAX_ITEM:
            raise _bad()
        self.blobs["keyring"] = blob
        self.computer_certs = computers
        return {"ke": stored["ke"]}

    def _used(self) -> dict[str, int]:
        wids = {wid for (wid, kind), env in self.envelopes.items() if kind != "removed"}
        size = sum(len(env.get("ct", "")) for (wid, kind), env in self.envelopes.items())
        return {"storageBytes": size, "widgets": len(wids)}

    async def put(self, envelope: dict[str, Any]) -> int:
        self._live()
        if self.rotating:
            raise RelayError("ROTATING")
        keyring = self.blobs.get("keyring")
        if keyring is not None and envelope["ke"] != keyring["ke"]:
            raise RelayError("STALE_KEY", details={"ke": keyring["ke"], "notice": self.blobs.get("dataKeyNotice")})
        wid, kind = envelope["wid"], envelope["kind"]
        held = [env for (w, k), env in self.envelopes.items() if w == wid and (k == kind or k == "removed")]
        if any(env["rev"] >= envelope["rev"] for env in held):
            return self.cursor
        if kind != "removed":
            now = self._clock()
            while self._writes and now - self._writes[0] >= 60:
                self._writes.popleft()
            if len(self._writes) >= self.limits["writesPerMinute"]:
                raise RelayError("QUOTA_FULL", details={"which": "writes"})
            used = self._used()
            known = any(w == wid and k != "removed" for (w, k) in self.envelopes)
            if not known and used["widgets"] >= self.limits["widgets"]:
                raise RelayError("QUOTA_FULL", details={"which": "widgets"})
            replaced = len(self.envelopes.get((wid, kind), {}).get("ct", ""))
            if used["storageBytes"] - replaced + len(envelope.get("ct", "")) > self.limits["storageBytes"]:
                raise RelayError("QUOTA_FULL", details={"which": "storage"})
            self._writes.append(now)
            self.envelopes.pop((wid, "removed"), None)
        else:
            self.envelopes.pop((wid, "def"), None)
            self.envelopes.pop((wid, "data"), None)
        self.envelopes[(wid, kind)] = dict(envelope)
        self.cursor += 1
        return self.cursor

    async def quota(self) -> dict[str, Any] | None:
        return {"limits": dict(self.limits), "used": self._used()}

    def computer_left(self, device_id: str, reason: str = "signed-out") -> dict[str, Any]:
        """What the relay does when ``device_id`` signs out leaving the keyring:
        its cert leaves the list and it is refused from then on. Returns the
        ``widget.computer.left`` event pushed to the account's other computers."""
        self.computer_certs = [c for c in self.computer_certs if c.get("deviceId") != device_id]
        self.revoked.add(device_id)
        if self.recovery_mark is not None and self.recovery_mark.get("deviceId") == device_id:
            self.recovery_mark = None
        return {"type": "widget.computer.left", "deviceId": device_id, "reason": reason}

    async def recovery_pending(self, state: str) -> dict[str, Any]:
        self._live()
        if state == "set":
            if self.blobs.get("recovery") is None:
                raise RelayError("NOT_FOUND")
            # The same computer again keeps its first `at` (and the relay pushes nothing new).
            if self.recovery_mark is None or self.recovery_mark.get("deviceId") != self._device_id:
                at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                self.recovery_mark = {"deviceId": self._device_id, "name": self._device_id, "at": at}
        elif state == "clear":
            self.recovery_mark = None
        else:
            raise _bad()
        return {"recoveryPending": self.recovery_mark}
