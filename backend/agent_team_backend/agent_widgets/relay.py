"""The relay as the widget service sees it: the computer → relay ``widget.*``
frames of the protocol ("Publishing from a computer", "The account's keys").

The computer link that carries these frames to the Navide-Server is not part
of this release line yet, so nothing registers a relay by default: widgets are
checked, kept on this machine and marked waiting until one is set with
:func:`set_relay`. :class:`MemoryRelay` keeps the protocol's rules in memory,
for tests and for working on the computer's side alone.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any, Protocol

#: The free quota at launch (protocol "Quota"). The relay owns the real
#: numbers; these are only MemoryRelay's.
DEFAULT_LIMITS = {"storageBytes": 5_000_000, "widgets": 10, "writesPerMinute": 30}


class RelayError(Exception):
    """A refusal in the computer link's error envelope: ``code`` in capitals
    (``QUOTA_FULL``, ``ROTATING``, ``STALE_KEY``, ``KEYRING_EXISTS``,
    ``KEYRING_CHANGED``, ``BUSY``, ``LOCK_LOST``, ``BAD_REQUEST``,
    ``UNAVAILABLE``) and its ``details``."""

    def __init__(self, code: str, message: str = "", details: dict[str, Any] | None = None) -> None:
        super().__init__(message or code)
        self.code = code
        self.details = details or {}


class WidgetRelay(Protocol):
    def device_id(self) -> str:
        """This computer's ``deviceId`` as the relay knows it (the envelope's ``by``)."""

    async def keys_get(self) -> dict[str, Any]:
        """``widget.keys.get`` → ``{keyring?, dataKey?, dataKeyNotice?, recovery?}``."""

    async def keys_put(self, frame: dict[str, Any]) -> dict[str, Any]:
        """``widget.keys.put`` (the frame without ``type``/``reqId``) → ``{ke}``."""

    async def keyring_join(self, frame: dict[str, Any]) -> dict[str, Any]:
        """``widget.keyring.join`` ``{ke, base, keyring, cert}`` → ``{ke}``."""

    async def put(self, envelope: dict[str, Any]) -> int:
        """``widget.put`` → the account ``cursor``."""

    async def quota(self) -> dict[str, Any] | None:
        """The last ``widget.quota`` ``{limits, used}``, or None before one arrived."""


_relay: WidgetRelay | None = None
_relay_lock = threading.Lock()


def set_relay(relay: WidgetRelay | None) -> None:
    global _relay
    with _relay_lock:
        _relay = relay


def current_relay() -> WidgetRelay | None:
    with _relay_lock:
        return _relay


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
        #: (wid, kind) → envelope; a ``removed`` replaces both of its wid.
        self.envelopes: dict[tuple[str, str], dict[str, Any]] = {}
        self.cursor = 0
        self.rotating = False
        self._writes: deque[float] = deque()

    def device_id(self) -> str:
        return self._device_id

    async def keys_get(self) -> dict[str, Any]:
        return {name: blob for name, blob in self.blobs.items() if blob is not None}

    async def keys_put(self, frame: dict[str, Any]) -> dict[str, Any]:
        keyring = self.blobs.get("keyring")
        if keyring is None:
            if frame.get("ke") != 1 or any(
                    isinstance(frame.get(name), dict) and frame[name].get("ke") != 1
                    for name in ("keyring", "dataKey", "dataKeyNotice")):
                raise RelayError("BAD_REQUEST")
            for name in ("keyring", "dataKey", "dataKeyNotice", "recovery"):
                if name in frame:
                    self.blobs[name] = frame[name]
            return {"ke": 1}
        if "dataKey" in frame or "dataKeyNotice" in frame:
            raise RelayError("KEYRING_EXISTS", details={"ke": keyring["ke"]})
        if set(frame) == {"recovery"}:
            self.blobs["recovery"] = frame["recovery"]
            return {"ke": keyring["ke"]}
        if self.rotating:
            raise RelayError("ROTATING")
        if frame.get("ke") != keyring["ke"]:
            raise RelayError("BAD_REQUEST")
        if frame.get("base") != keyring["nonce"]:
            raise RelayError("KEYRING_CHANGED", details={"ke": keyring["ke"]})
        self.blobs["keyring"] = frame["keyring"]
        return {"ke": keyring["ke"]}

    async def keyring_join(self, frame: dict[str, Any]) -> dict[str, Any]:
        keyring = self.blobs.get("keyring")
        if keyring is None:
            raise RelayError("BAD_REQUEST")
        if self.rotating:
            raise RelayError("ROTATING")
        blob = frame.get("keyring")
        if frame.get("ke") != keyring["ke"] or not isinstance(blob, dict) or blob.get("ke") != keyring["ke"]:
            raise RelayError("STALE_KEY", details={"ke": keyring["ke"]})
        if frame.get("base") != keyring["nonce"]:
            raise RelayError("KEYRING_CHANGED", details={"ke": keyring["ke"]})
        cert = frame.get("cert")
        if not isinstance(cert, dict) or cert.get("deviceId") != self._device_id:
            raise RelayError("BAD_REQUEST")
        self.blobs["keyring"] = blob
        self.computer_certs = [c for c in self.computer_certs if c.get("deviceId") != self._device_id] + [dict(cert)]
        return {"ke": keyring["ke"]}

    def _used(self) -> dict[str, int]:
        wids = {wid for (wid, kind), env in self.envelopes.items() if kind != "removed"}
        size = sum(len(env.get("ct", "")) for (wid, kind), env in self.envelopes.items())
        return {"storageBytes": size, "widgets": len(wids)}

    async def put(self, envelope: dict[str, Any]) -> int:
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
