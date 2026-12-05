"""navide_plugin_sdk.HostBridge.network_fetch against a stand-in Host that
answers the way pluginBackendNetwork.ts does: streamBody parts of 32 KiB as
network.fetch.body events tagged with the bridge request id, then the answer."""

from __future__ import annotations

import base64
import hashlib
import threading

import pytest

from navide_plugin_sdk import BridgeError, HostBridge

ORIGIN = {"kind": "call", "requestId": 7}
PART = 32 * 1024
MB = 1024 * 1024


class FakeHost:
    """Answers each navide/host/call on its own thread, feeding the frames
    back through bridge.handle as a backend's read loop would."""

    def __init__(self, bodies: dict[str, bytes], limit: int | None = 16 * MB) -> None:
        self.bodies = bodies
        self.limit = limit
        self.sent: list[dict] = []
        self.bridge = HostBridge(self.write)

    def write(self, frame: dict) -> None:
        self.sent.append(frame)
        if frame.get("method") == "navide/host/call":
            threading.Thread(target=self.answer, args=(frame,), daemon=True).start()

    def answer(self, frame: dict) -> None:
        rid, args = frame["id"], frame["params"]["arguments"]
        if args["url"] not in self.bodies:
            self.bridge.handle({"jsonrpc": "2.0", "id": rid, "error": {"code": 1000, "message": "x", "data": {"code": "CAPABILITY_DENIED"}}})
            return
        whole = self.bodies[args["url"]]
        body = whole if self.limit is None else whole[: self.limit]
        cuts = [body[k:k + PART] for k in range(0, len(body), PART)] or [b""]
        for k, part in enumerate(cuts):
            assert self.bridge.handle({"jsonrpc": "2.0", "method": "navide/host/event", "params": {
                "origin": ORIGIN, "event": "network.fetch.body",
                "payload": {"requestId": rid, "data": base64.b64encode(part).decode(), "encoding": "base64", "more": k < len(cuts) - 1},
            }})
        self.bridge.handle({"jsonrpc": "2.0", "id": rid, "result": {"resultType": "complete", "value": {
            "status": 200, "statusText": "OK", "headers": {"content-type": "application/octet-stream"}, "url": args["url"],
            "body": "", "bodyEncoding": "base64", "bodyBytes": len(body), "bodyStreamed": True, "truncated": len(body) < len(whole),
        }}})


def blob(size: int) -> bytes:
    return hashlib.sha256(str(size).encode()).digest() * (size // 32) + b"z" * (size % 32)


@pytest.mark.parametrize("size", [1 * MB, 10 * MB])
def test_returns_the_whole_body(size: int) -> None:
    host = FakeHost({"https://api.test/big": blob(size)})
    response = host.bridge.network_fetch(ORIGIN, "https://api.test/big", timeout=30)
    assert response.ok and response.status == 200
    assert response.body == blob(size)
    call = host.sent[0]
    assert call["method"] == "navide/host/call" and call["params"]["port"] == "network"
    assert call["params"]["arguments"] == {"url": "https://api.test/big", "method": "GET", "streamBody": True}
    assert call["params"]["origin"] == ORIGIN


def test_a_body_past_the_limit_is_an_error() -> None:
    host = FakeHost({"https://api.test/big": blob(2 * MB)}, limit=1 * MB)
    with pytest.raises(BridgeError) as raised:
        host.bridge.network_fetch(ORIGIN, "https://api.test/big", timeout=30)
    assert raised.value.code == "RESPONSE_TOO_LARGE"


def test_concurrent_fetches_of_one_origin_keep_their_own_parts() -> None:
    bodies = {f"https://api.test/{n}": bytes([n]) * (PART * 3 + n) for n in range(1, 6)}
    host = FakeHost(bodies)
    got: dict[str, bytes] = {}

    def run(url: str) -> None:
        got[url] = host.bridge.network_fetch(ORIGIN, url, timeout=30).body

    threads = [threading.Thread(target=run, args=(url,)) for url in bodies]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert got == bodies


def test_a_host_error_raises_with_its_code() -> None:
    host = FakeHost({})
    with pytest.raises(BridgeError) as raised:
        host.bridge.network_fetch(ORIGIN, "https://other.test/", timeout=30)
    assert raised.value.code == "CAPABILITY_DENIED"


def test_request_options_and_byte_bodies() -> None:
    host = FakeHost({"https://api.test/p": b"{\"a\": 1}"})
    response = host.bridge.network_fetch(
        ORIGIN, "https://api.test/p", method="POST", headers={"x": "1"}, body=b"\x00\x01", timeout_ms=5000, follow_redirects=False, timeout=30,
    )
    assert response.json() == {"a": 1}
    assert host.sent[0]["params"]["arguments"] == {
        "url": "https://api.test/p", "method": "POST", "streamBody": True, "headers": {"x": "1"},
        "body": base64.b64encode(b"\x00\x01").decode(), "bodyEncoding": "base64", "timeoutMs": 5000, "followRedirects": False,
    }


def test_leaves_frames_that_are_not_its_own() -> None:
    bridge = HostBridge(lambda frame: None)
    assert not bridge.handle({"jsonrpc": "2.0", "id": 3, "method": "navide/call", "params": {}})
    assert not bridge.handle({"jsonrpc": "2.0", "id": "bridge:unknown", "result": {"value": 1}})
    assert not bridge.handle({"jsonrpc": "2.0", "method": "navide/host/event", "params": {"event": "filesystem.changed", "payload": {}}})


def test_a_timeout_cancels_the_request() -> None:
    sent: list[dict] = []
    bridge = HostBridge(sent.append)
    with pytest.raises(BridgeError) as raised:
        bridge.network_fetch(ORIGIN, "https://api.test/", timeout=0.05)
    assert raised.value.code == "TIMEOUT"
    assert sent[-1] == {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": sent[0]["id"], "reason": "timeout"}}
