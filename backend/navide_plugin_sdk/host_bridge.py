"""Host bridge requests from a plugin backend, and ``network_fetch``.

A backend owns its Backend Wire v1 loop (reading stdin, writing stdout); this
module only adds the bridge side of it::

    bridge = HostBridge(write_frame)          # write_frame(dict) writes one line

    for frame in frames():                    # the backend's own read loop
        if bridge.handle(frame):
            continue                          # an answer or event for the bridge
        ...                                   # dispatch the request on a worker thread

    # inside a request handler, with that request's origin:
    response = bridge.network_fetch(origin, "https://api.example.com/items")
    items = response.json()

``network_fetch`` asks for the body in parts (``streamBody``) and joins them,
so it gets the whole body up to the user's response limit (16 MB unless the
user changed it) instead of the 128 KiB a plain ``fetch`` answer holds. Calls
block until answered, so make them from a worker thread, never from the loop
that calls ``handle``.
"""

from __future__ import annotations

import base64
import json
import queue
import threading
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

Frame = dict[str, Any]


class BridgeError(Exception):
    """A bridge request that failed; ``code`` is the Host's error code
    (``CAPABILITY_DENIED``, ``BACKEND_UNAVAILABLE``, ...), or
    ``RESPONSE_TOO_LARGE`` when a body passed the user's response limit."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code
        self.message = message


@dataclass
class FetchResponse:
    status: int
    status_text: str
    headers: dict[str, str]
    url: str
    body: bytes = field(repr=False)

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    def text(self, encoding: str = "utf-8") -> str:
        return self.body.decode(encoding, errors="replace")

    def json(self) -> Any:
        return json.loads(self.body)


class _Pending:
    def __init__(self) -> None:
        self.answer: queue.Queue[tuple[str, Any]] = queue.Queue(maxsize=1)
        self.parts: list[bytes] = []


class HostBridge:
    def __init__(self, write: Callable[[Frame], None]) -> None:
        self._write = write
        self._lock = threading.Lock()
        self._pending: dict[str, _Pending] = {}

    def handle(self, frame: Any) -> bool:
        """Take ``frame`` if it answers, or streams for, a request made here."""
        if not isinstance(frame, dict):
            return False
        if frame.get("method") == "navide/host/event":
            params = frame.get("params")
            if not isinstance(params, dict) or params.get("event") != "network.fetch.body":
                return False
            payload = params.get("payload")
            request_id = payload.get("requestId") if isinstance(payload, dict) else None
            with self._lock:
                pending = self._pending.get(request_id) if isinstance(request_id, str) else None
            if pending is None:
                return False
            try:
                pending.parts.append(base64.b64decode(payload.get("data", ""), validate=True))
            except (ValueError, TypeError):
                pending.parts.append(b"")
            return True
        request_id = frame.get("id")
        if "method" in frame or not isinstance(request_id, str):
            return False
        with self._lock:
            pending = self._pending.get(request_id)
        if pending is None:
            return False
        if isinstance(frame.get("result"), dict):
            pending.answer.put(("result", frame["result"].get("value")))
        else:
            error = frame.get("error")
            data = error.get("data") if isinstance(error, dict) else None
            code = data.get("code") if isinstance(data, dict) else None
            message = data.get("message") if isinstance(data, dict) else None
            pending.answer.put(("error", (
                code if isinstance(code, str) else "BACKEND_UNAVAILABLE",
                message if isinstance(message, str) else "",
            )))
        return True

    def call(self, origin: Frame, port: str, operation: str, arguments: Any, timeout: float | None = None) -> Any:
        """Send one ``navide/host/call`` for the request ``origin`` names and
        return its answer's value; raise ``BridgeError`` when it fails."""
        value, _ = self._request(origin, port, operation, arguments, timeout)
        return value

    def network_fetch(
        self,
        origin: Frame,
        url: str,
        *,
        method: str = "GET",
        headers: dict[str, str] | None = None,
        body: str | bytes | None = None,
        timeout_ms: int | None = None,
        follow_redirects: bool | None = None,
        timeout: float | None = None,
    ) -> FetchResponse:
        """Fetch ``url`` through the Host's ``network`` port and return the
        whole response. A body past the user's response limit raises
        ``BridgeError("RESPONSE_TOO_LARGE")``; a non-2xx status does not raise."""
        arguments: Frame = {"url": url, "method": method, "streamBody": True}
        if headers:
            arguments["headers"] = headers
        if isinstance(body, bytes):
            arguments["body"] = base64.b64encode(body).decode("ascii")
            arguments["bodyEncoding"] = "base64"
        elif body is not None:
            arguments["body"] = body
        if timeout_ms is not None:
            arguments["timeoutMs"] = timeout_ms
        if follow_redirects is not None:
            arguments["followRedirects"] = follow_redirects
        value, parts = self._request(origin, "network", "fetch", arguments, timeout)
        if not isinstance(value, dict):
            raise BridgeError("PROTOCOL_ERROR")
        if value.get("truncated"):
            raise BridgeError("RESPONSE_TOO_LARGE", f"the body passed the response limit ({value.get('bodyBytes')} bytes read)")
        data = b"".join(parts) if value.get("bodyStreamed") else _answer_body(value)
        return FetchResponse(
            status=int(value.get("status", 0)),
            status_text=str(value.get("statusText", "")),
            headers=dict(value.get("headers") or {}),
            url=str(value.get("url", url)),
            body=data,
        )

    def _request(self, origin: Frame, port: str, operation: str, arguments: Any, timeout: float | None) -> tuple[Any, list[bytes]]:
        request_id = f"bridge:{uuid.uuid4().hex}"
        pending = _Pending()
        with self._lock:
            self._pending[request_id] = pending
        try:
            self._write({
                "jsonrpc": "2.0",
                "id": request_id,
                "method": "navide/host/call",
                "params": {
                    "origin": {"kind": origin["kind"], "requestId": origin["requestId"]},
                    "port": port,
                    "operation": operation,
                    "arguments": arguments,
                },
            })
            try:
                kind, value = pending.answer.get(timeout=timeout)
            except queue.Empty:
                self._write({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": request_id, "reason": "timeout"}})
                raise BridgeError("TIMEOUT") from None
            if kind == "error":
                raise BridgeError(*value)
            return value, pending.parts
        finally:
            with self._lock:
                self._pending.pop(request_id, None)


def _answer_body(value: Frame) -> bytes:
    body = value.get("body") or ""
    if value.get("bodyEncoding") == "base64":
        return base64.b64decode(body)
    return str(body).encode("utf-8")
