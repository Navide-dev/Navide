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

    async def sync(self, cursor: int) -> dict[str, Any]:
        """``widget.sync {cursor}`` → ``{cursor, envelopes, values, reset?, more?}``."""

    async def rotate_status(self) -> dict[str, Any]:
        """``widget.rotate.status`` → ``{ke, needed, leaving, leavingComputers, lock}``."""

    async def rotate_begin(self, ke: int) -> dict[str, Any]:
        """``widget.rotate.begin {ke}`` → ``{ke}``."""

    async def rotate_renew(self) -> dict[str, Any]:
        """``widget.rotate.renew {}`` → ``{ke, expiresAt}``."""

    async def rotate_stage(self, frame: dict[str, Any]) -> dict[str, Any]:
        """``widget.rotate.stage {ke, envelopes?, values?}`` → ``{envelopes, values}``."""

    async def rotate_commit(self, frame: dict[str, Any]) -> dict[str, Any]:
        """``widget.rotate.commit`` → ``{ke, cursor}``."""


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
        self._rotating_flag = False
        #: ``recoveryPending``: null, or {deviceId, name, at} of the computer whose new code waits.
        self.recovery_mark: dict[str, Any] | None = None
        self._writes: deque[float] = deque()
        #: Whether this relay says ``widgetGrantRemoved: 1`` (the Navide-Server from Q2 on).
        self.carries_grant_removed = True
        #: The rotation as the Navide-Server keeps it (widget_account rot* and lock columns).
        self.needed = False
        self.leaving: list[str] = []
        self.leaving_computers: list[str] = []
        self.lock: dict[str, Any] | None = None
        self.staged_envelopes: dict[tuple[str, str], dict[str, Any]] = {}
        self.staged_values: dict[str, dict[str, Any]] = {}
        self._begin_snap: dict[str, Any] | None = None
        #: kid → value, as writers put them.
        self.values: dict[str, dict[str, Any]] = {}
        #: phoneId → the grant frame the commit stored for it.
        self.grants: dict[str, dict[str, Any]] = {}
        #: deviceId → that computer's rootGrant from the last commit that replaced R.
        self.root_grants: dict[str, dict[str, Any]] = {}
        #: Relay → computer pushes, in order: (type, payload).
        self.events: list[tuple[str, dict[str, Any]]] = []

    @property
    def rotating(self) -> bool:
        """A rotation is under way: its lock has not lapsed (or a test set it)."""
        return self._rotating_flag or self._lock_live()

    @rotating.setter
    def rotating(self, value: bool) -> None:
        self._rotating_flag = bool(value)

    def _now_ms(self) -> int:
        return int(self._clock() * 1000)

    def _lock_live(self) -> bool:
        return self.lock is not None and self.lock["expiresAt"] > self._now_ms()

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
        out = {name: blob for name, blob in self.blobs.items() if blob is not None}
        if self._device_id in self.root_grants:
            out["rootGrant"] = dict(self.root_grants[self._device_id])
        # recoveryPending comes once the account has a keyring; no keys at all is {}.
        return {**out, "recoveryPending": self.recovery_mark} if "keyring" in out else out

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
        ``widget.computer.left`` event pushed to the account's other computers.
        It starts no rotation and keeps R (Decisions 1): the computer that signed
        out erased its own R and K; only a removal by another computer, or a
        revoked device, replaces R."""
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

    # ---- key rotation (protocol "Key rotation", "Removing"), as the Navide-Server runs it ----

    def _emit(self, kind: str, payload: dict[str, Any]) -> None:
        self.events.append((kind, payload))

    def _needed_payload(self) -> dict[str, Any]:
        return {"leaving": list(self.leaving), "leavingComputers": list(self.leaving_computers)}

    def mark_leaving(self, phone_id: str) -> None:
        """The relay learned that a phone lost access (unpaired, revoked, signed out)."""
        if self.blobs.get("keyring") is None:
            return
        if phone_id not in self.leaving:
            self.leaving.append(phone_id)
        self.needed = True
        self._emit("widget.rotate.needed", self._needed_payload())

    def mark_leaving_computer(self, device_id: str) -> None:
        """Another computer removed ``device_id`` from the account: its cert goes
        at once, its widget frames are REVOKED, and the next commit must replace R."""
        if self.blobs.get("keyring") is None:
            return
        if device_id not in self.leaving_computers:
            self.leaving_computers.append(device_id)
        self.computer_certs = [c for c in self.computer_certs if c.get("deviceId") != device_id]
        self.revoked.add(device_id)
        self.needed = True
        self._emit("widget.rotate.needed", self._needed_payload())

    async def kv_put(self, value: dict[str, Any]) -> int:
        """A writer's value (over HTTPS with a write token): the same epoch rules."""
        keyring = self.blobs.get("keyring")
        if keyring is None:
            raise RelayError("NOT_FOUND")
        if self.rotating:
            raise RelayError("ROTATING")
        if value["ke"] < keyring["ke"]:
            raise self._stale()
        if value["ke"] > keyring["ke"]:
            raise _bad()
        held = self.values.get(value["kid"])
        if held is not None and held["rev"] >= value["rev"]:
            return self.cursor
        self.values[value["kid"]] = dict(value)
        self.cursor += 1
        return self.cursor

    async def sync(self, cursor: int) -> dict[str, Any]:
        """Everything the store holds, in one page (MemoryRelay keeps no per-row
        cursor; a computer reads from 0 for a rotation)."""
        self._live()
        if type(cursor) is not int or cursor < 0:
            raise _bad()
        envelopes = [dict(env) for (_wid, _kind), env in sorted(self.envelopes.items())]
        values = [dict(val) for _kid, val in sorted(self.values.items())]
        return {"cursor": self.cursor, "envelopes": envelopes, "values": values}

    async def rotate_status(self) -> dict[str, Any]:
        self._live()
        keyring = self.blobs.get("keyring")
        return {"ke": keyring["ke"] if keyring else None, "needed": self.needed, "leaving": list(self.leaving),
                "leavingComputers": list(self.leaving_computers),
                "lock": dict(self.lock) if self._lock_live() else None}

    def _stored_ke(self) -> int:
        keyring = self.blobs.get("keyring")
        if keyring is None:
            raise RelayError("NOT_FOUND")
        return int(keyring["ke"])

    def _holder(self, ke: Any) -> None:
        if not self._lock_live() or self.lock["deviceId"] != self._device_id or self.lock["ke"] != ke:
            raise RelayError("LOCK_LOST")

    async def rotate_begin(self, ke: int) -> dict[str, Any]:
        self._live()
        current = self._stored_ke()
        if not _pos_int(ke) or ke != current + 1:
            raise _bad()
        live = self._lock_live()
        if live and self.lock["deviceId"] != self._device_id:
            raise RelayError("BUSY")
        if not live or self.lock["deviceId"] != self._device_id:
            # A new holder (or a lapsed lock taken again) starts from nothing staged.
            self.staged_envelopes, self.staged_values = {}, {}
            used = self._used()
            self._begin_snap = {"leaving": list(self.leaving), "bytes": used["storageBytes"],
                                "widgets": used["widgets"]}
        self.lock = {"deviceId": self._device_id, "ke": ke, "expiresAt": self._now_ms() + ROTATE_LOCK_MS}
        return {"ke": ke}

    async def rotate_renew(self) -> dict[str, Any]:
        self._live()
        self._stored_ke()
        self._holder(self.lock["ke"] if self.lock else None)
        self.lock["expiresAt"] = self._now_ms() + ROTATE_LOCK_MS
        return {"ke": self.lock["ke"], "expiresAt": self.lock["expiresAt"]}

    def _stage_into(self, ke: Any, envelopes: Any, values: Any) -> tuple[dict, dict]:
        if (envelopes is not None and not isinstance(envelopes, list)) or (values is not None and not isinstance(values, list)):
            raise _bad()
        staged_e, staged_v = dict(self.staged_envelopes), dict(self.staged_values)
        for env in envelopes or []:
            if not isinstance(env, dict) or set(env) != {"wid", "ke", "kind", "rev", "nonce", "ct"} \
                    or env["ke"] != ke or env["kind"] not in ("def", "data"):
                raise _bad()
            staged_e[(env["wid"], env["kind"])] = dict(env)
        for val in values or []:
            if not isinstance(val, dict) or set(val) != {"kid", "ke", "rev", "epk", "nonce", "ct"} or val["ke"] != ke:
                raise _bad()
            staged_v[val["kid"]] = dict(val)
        # Staging is bounded: no more rows than the store holds, their bytes by
        # the larger of the store at begin and the quota plus 1 KiB a row.
        stored_e = sum(1 for (_w, kind) in self.envelopes if kind != "removed")
        stored_v = len(self.values)
        if len(staged_e) > stored_e or len(staged_v) > stored_v:
            raise RelayError("BAD_REQUEST", details={"stored": {"envelopes": stored_e, "values": stored_v}})
        snap = self._begin_snap or {"bytes": 0, "widgets": 0}
        size = sum(len(e["ct"]) for e in staged_e.values()) + sum(len(v["ct"]) for v in staged_v.values())
        if size > max(snap["bytes"], self.limits["storageBytes"]) + ROW_SLACK * (stored_e + stored_v):
            raise RelayError("QUOTA_FULL", details={"which": "storage"})
        if len({wid for (wid, _k) in staged_e}) > max(snap["widgets"], self.limits["widgets"]):
            raise RelayError("QUOTA_FULL", details={"which": "widgets"})
        return staged_e, staged_v

    async def rotate_stage(self, frame: dict[str, Any]) -> dict[str, Any]:
        self._live()
        self._stored_ke()
        self._holder(frame.get("ke"))
        self.staged_envelopes, self.staged_values = self._stage_into(frame.get("ke"), frame.get("envelopes"),
                                                                     frame.get("values"))
        return {"envelopes": len(self.staged_envelopes), "values": len(self.staged_values)}

    async def rotate_commit(self, frame: dict[str, Any]) -> dict[str, Any]:
        """The Navide-Server's checks in its order; nothing changes unless all pass.
        ``computers`` is required on every commit (2026-12-20 decision)."""
        self._live()
        ke = frame.get("ke")
        keyring, data_key, notice = (_parse_blob(frame.get(n)) for n in ("keyring", "dataKey", "dataKeyNotice"))
        if not _pos_int(ke) or keyring is None or data_key is None or notice is None \
                or any(b.get("ke") != ke for b in (keyring, data_key, notice)):
            raise _bad()
        computers = _parse_computers(frame.get("computers"))
        root = _parse_root(frame.get("root"))
        listed_removed = [c["deviceId"] for c in computers if root is not None and c["deviceId"] in root["removed"]]
        if listed_removed:
            raise RelayError("BAD_REQUEST", details={"removedComputers": listed_removed})
        grants, tokens, counts = frame.get("grants", []), frame.get("tokens", []), frame.get("counts")
        if not isinstance(grants, list) or not isinstance(tokens, list) or not isinstance(counts, dict) \
                or type(counts.get("envelopes")) is not int or type(counts.get("values")) is not int:
            raise _bad()
        kept = [_parse_grant(g, ke) for g in grants]
        current = self._stored_ke()
        self._holder(ke)
        if ke != current + 1:
            raise _bad()
        staged = {"envelopes": len(self.staged_envelopes), "values": len(self.staged_values)}
        if staged != {"envelopes": counts["envelopes"], "values": counts["values"]}:
            raise RelayError("BAD_REQUEST", details={"staged": staged})
        granted = [phone_id for phone_id, _g in kept if phone_id in self.leaving]
        if granted:
            raise RelayError("BAD_REQUEST", details={"leaving": granted})
        held = self.blobs.get("recovery")
        if root is not None:
            if root["recoveryBase"] != (held.get("nonce") if held else None):
                raise self._changed()
            nonce = root["recovery"]["nonce"]
            if nonce in self.replaced_nonces or (held is not None and nonce == held.get("nonce")):
                raise _bad("recovery_replayed")
        if (self.leaving_computers or root is not None) and (
                root is None or set(root["removed"]) != set(self.leaving_computers)
                or self._device_id in root["removed"]):
            raise RelayError("BAD_REQUEST", details={"leavingComputers": list(self.leaving_computers)})
        # In one step: the store, the blobs, the grants, the certs, the rotation.
        self.envelopes = dict(self.staged_envelopes)
        self.values = dict(self.staged_values)
        self.staged_envelopes, self.staged_values = {}, {}
        self.blobs.update({"keyring": keyring, "dataKey": data_key, "dataKeyNotice": notice})
        self.grants = {phone_id: {"type": "mobile.widgetKey", "deviceId": self._device_id, **g} for phone_id, g in kept}
        self.computer_certs = [_kept_cert(c) for c in computers]
        accounted = (self._begin_snap or {}).get("leaving", [])
        self.leaving = [p for p in self.leaving if p not in accounted]
        self.needed = bool(self.leaving)
        self.lock, self._begin_snap = None, None
        if root is not None:
            if held is not None:
                self.replaced_nonces.add(held.get("nonce"))
            self.blobs["recovery"] = root["recovery"]
            self.recovery_mark = None  # the Navide-Server clears it with the new R
            self.root_grants = {g["deviceId"]: {"deviceId": g["deviceId"], "by": self._device_id, "ke": ke,
                                                "epk": g["epk"], "nonce": g["nonce"], "ct": g["ct"], "sig": g["sig"]}
                                for g in root["rootGrants"]}
            self.leaving_computers = []
        self.cursor += max(1, len(self.envelopes) + len(self.values))
        rotated: dict[str, Any] = {"ke": ke, "cursor": self.cursor}
        if root is not None:
            rotated["rootChanged"] = True
        self._emit("widget.rotated", rotated)
        if self.needed:
            self._emit("widget.rotate.needed", self._needed_payload())
        return {"ke": ke, "cursor": self.cursor}


#: The Navide-Server's rotation lock (NAVIDE_WIDGET_ROTATE_LOCK_MS) and stage slack.
ROTATE_LOCK_MS = 600_000
ROW_SLACK = 1024
_GRANT_FIELDS = ("reqId", "ke", "epk", "nonce", "ct", "sig", "accountSignPub", "removed", "grantBy")


def _parse_computers(value: Any) -> list[dict[str, Any]]:
    """``computers:[cert]``, one per deviceId; required on every commit."""
    if not isinstance(value, list) or len(value) > MAX_COMPUTERS or _bytes_of(value) > MAX_ITEM:
        raise _bad()
    seen: set[str] = set()
    for cert in value:
        if not _is_cert(cert) or cert["deviceId"] in seen:
            raise _bad()
        seen.add(cert["deviceId"])
    return value


def _parse_root(value: Any) -> dict[str, Any] | None:
    """``root:{recovery, recoveryBase, removed, rootGrants}``; ``recoveryBase``
    must be present, null or a nonce."""
    if value is None:
        return None
    if not isinstance(value, dict) or not set(value) <= {"recovery", "recoveryBase", "removed", "rootGrants"} \
            or "recoveryBase" not in value:
        raise _bad()
    base = value["recoveryBase"]
    if base is not None and not _strict_b64u(base, 1, 256):
        raise _bad()
    recovery = _parse_recovery(value.get("recovery"))
    removed, root_grants = value.get("removed"), value.get("rootGrants")
    if recovery is None or not isinstance(removed, list) \
            or not all(isinstance(d, str) and _DEVICE_ID_RE.fullmatch(d) for d in removed) \
            or len(set(removed)) != len(removed) or not isinstance(root_grants, list) or len(root_grants) > 64 \
            or _bytes_of(root_grants) > MAX_ITEM:
        raise _bad()
    seen: set[str] = set()
    for g in root_grants:
        if not isinstance(g, dict) or set(g) != {"deviceId", "epk", "nonce", "ct", "sig"} \
                or not isinstance(g["deviceId"], str) or not _DEVICE_ID_RE.fullmatch(g["deviceId"]) \
                or not _b64u(g["epk"], 43, 43) or not _b64u(g["nonce"], 16, 16) or not _b64u(g["ct"], 1, 1024) \
                or not _b64u(g["sig"], 1, 1024) or g["deviceId"] in removed or g["deviceId"] in seen:
            raise _bad()
        seen.add(g["deviceId"])
    return {"recovery": recovery, "recoveryBase": base, "removed": removed, "rootGrants": root_grants}


def _parse_grant(value: Any, ke: int) -> tuple[str, dict[str, Any]]:
    grant = value.get("grant") if isinstance(value, dict) else None
    phone_id = value.get("phoneId") if isinstance(value, dict) else None
    if not isinstance(phone_id, str) or len(phone_id) > 64 or not isinstance(grant, dict) \
            or grant.get("reqId") != f"rotate:{ke}" or grant.get("ke") != ke or not _b64u(grant.get("epk"), 43, 43) \
            or not _b64u(grant.get("nonce"), 16, 16) or not _b64u(grant.get("ct"), 1, 1024) \
            or not _b64u(grant.get("sig"), 1, 1024) or not _b64u(grant.get("accountSignPub"), 43, 43) \
            or _bytes_of(grant) > 16 * 1024:
        raise _bad()
    return phone_id, {k: grant[k] for k in _GRANT_FIELDS if k in grant}
