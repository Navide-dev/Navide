"""The agent widgets' relay over the Navide-Server link (agent_widgets.link_relay):
deviceId, refusals, the legacy-token hold, and the server's pushes, end to end
against a fake server that answers widget frames with MemoryRelay."""

from __future__ import annotations

import asyncio
import json
import sys
import time
import types
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from agent_team_backend import device_signing, mobile_pairing, server_link
from agent_team_backend.agent_widgets import crypto, keys, link_relay, recovery, service
from agent_team_backend.agent_widgets.relay import MemoryRelay, RelayError, current_relay, set_relay

from .test_server_link import (  # noqa: F401 - _clean_registry and _fast_timers are fixtures
    FakeServer,
    _clean_registry,
    _connected,
    _fast_timers,
    _ok,
    _until,
    default_responder,
)


@pytest.fixture(autouse=True)
def _clean(monkeypatch: pytest.MonkeyPatch):
    # As in a build whose account window has the recovery code.
    monkeypatch.setattr(recovery, "RECOVERY_CODE_IN_WINDOW", True)
    set_relay(None)
    keys._reset_for_test()
    service._reset_for_test()
    yield
    keys._reset_for_test()
    service._reset_for_test()
    set_relay(None)


def _small(widget_id: str = "build-status") -> dict:
    return {"v": 1, "id": widget_id, "title": "Build",
            "layouts": {"small": {"type": "text", "bind": "$.name"}}, "data": {"name": "Navide"}}


class FakeLink:
    """The parts of a ServerLink the relay uses, answered by a script."""

    def __init__(self, replies: dict[str, dict] | None = None) -> None:
        self._device_id = "dev-1"
        self._authenticated = True
        self._legacy_token = False
        self.replies = replies or {}
        self.sent: list[tuple[str, dict]] = []

    async def _carry(self, msg_type: str, payload: dict[str, Any]) -> dict[str, Any]:
        self.sent.append((msg_type, payload))
        return self.replies.get(msg_type, {"ok": True, "payload": {}})


def _refused(code: str, details: dict | None = None, message: str = "") -> dict:
    return {"ok": False, "error": {"code": code, "message": message or code.lower(), "details": details or {}}}


# ---- deviceId ----------------------------------------------------------------


def test_the_device_id_is_the_authenticated_hellos_and_read_again_each_time() -> None:
    link = FakeLink()
    relay = link_relay.ServerLinkRelay(link)
    assert relay.device_id() == "dev-1"
    link._device_id = "dev-2"  # a reconnect settled on another id
    assert relay.device_id() == "dev-2"


def test_no_candidate_id_is_given_out_before_the_hello_is_accepted() -> None:
    link = FakeLink()
    link._authenticated = False
    link._device_id = "candidate-the-server-may-refuse"
    with pytest.raises(RelayError) as refused:
        link_relay.ServerLinkRelay(link).device_id()
    assert refused.value.code == "UNAVAILABLE"


async def test_while_the_hello_is_unanswered_no_relay_is_set_and_no_candidate_read(monkeypatch) -> None:
    held = asyncio.Event()

    def silent_hello(conn, message):
        if message.get("type") == "auth.hello":
            held.set()
            return None  # the server never answers: the auth loop is still running
        return default_responder(conn, message)

    server = FakeServer(responder=silent_hello)
    link = server_link.ServerLink(connect=server.connect, config_loader=lambda: server_link.ServerLinkConfig(
        url="ws://localhost:8787/ws", token="tok-" + "abc"), device_name="test-box")
    await link.start()
    try:
        await asyncio.wait_for(held.wait(), 5)
        assert link._device_id  # a candidate is in flight
        assert current_relay() is None
        with pytest.raises(RelayError):
            link_relay.ServerLinkRelay(link).device_id()
    finally:
        await link.stop()


# ---- refusals ----------------------------------------------------------------


@pytest.mark.parametrize("code, details, want", [
    ("REVOKED", {}, {}),
    ("NOT_FOUND", {}, {}),
    ("ROTATING", {}, {}),
    ("KEYRING_CHANGED", {"ke": 2, "keyringNonce": "n1", "recoveryNonce": None},
     {"ke": 2, "keyringNonce": "n1", "recoveryNonce": None}),
    ("BAD_REQUEST", {"reason": "recovery_replayed"}, {"reason": "recovery_replayed"}),
    ("STALE_KEY", {"ke": 3, "notice": {"ke": 3}}, {"ke": 3, "notice": {"ke": 3}}),
    # A phone-style field from the server becomes the computer's ``notice``.
    ("STALE_KEY", {"ke": 3, "dataKeyNotice": {"ke": 3}}, {"ke": 3, "notice": {"ke": 3}}),
    ("stale_key", {"ke": 3}, {"ke": 3}),
])
async def test_refusals_come_back_as_memory_relay_raises_them(code, details, want) -> None:
    relay = link_relay.ServerLinkRelay(FakeLink({"widget.keys.put": _refused(code, details)}))
    with pytest.raises(RelayError) as refused:
        await relay.keys_put({"ke": 1})
    assert refused.value.code == code.upper() and refused.value.details == want


async def test_a_link_that_cannot_carry_the_request_is_unavailable() -> None:
    relay = link_relay.ServerLinkRelay(FakeLink({"widget.keys.get": _refused("LINK_OFFLINE")}))
    with pytest.raises(RelayError) as refused:
        await relay.keys_get()
    assert refused.value.code == "UNAVAILABLE"


async def test_replies_come_back_as_sent() -> None:
    link = FakeLink({"widget.keys.get": {"ok": True, "payload": {"keyring": {"ke": 1}, "rootGrant": {"ke": 1}}},
                     "widget.put": {"ok": True, "payload": {"cursor": 7}}})
    relay = link_relay.ServerLinkRelay(link)
    assert await relay.keys_get() == {"keyring": {"ke": 1}, "rootGrant": {"ke": 1}}
    assert await relay.put({"wid": "w"}) == 7
    assert link.sent[-1] == ("widget.put", {"envelope": {"wid": "w"}})


# ---- a legacy token ----------------------------------------------------------


async def test_writes_wait_for_the_legacy_token_to_be_rotated_and_reads_do_not() -> None:
    link = FakeLink()
    link._legacy_token = True
    relay = link_relay.ServerLinkRelay(link)
    for write in (lambda: relay.put({"wid": "w"}), lambda: relay.keys_put({}), lambda: relay.keyring_join({}),
                  lambda: relay.rotate_begin(2), lambda: relay.rotate_stage({}), lambda: relay.rotate_commit({})):
        with pytest.raises(RelayError) as refused:
            await write()
        assert refused.value.code == link_relay.LEGACY_TOKEN
    assert link.sent == []
    await relay.keys_get()
    await relay.rotate_status()
    await relay.rotate_renew()
    await relay.sync(4)
    assert [t for t, _ in link.sent] == ["widget.keys.get", "widget.rotate.status", "widget.rotate.renew",
                                        "widget.sync"]
    assert link.sent[-1][1] == {"cursor": 4}


async def test_a_legacy_token_write_waits_as_a_widget_not_yet_sent() -> None:
    link = FakeLink()
    link._legacy_token = True
    set_relay(link_relay.ServerLinkRelay(link))
    answer = await service.publish(_small(), "a · claude")
    assert answer["delivery"] == "waiting"


# ---- end to end against a fake server ----------------------------------------


class WidgetServer:
    """A FakeServer whose widget frames MemoryRelay answers, recording the
    grants and acknowledgements a computer sends."""

    def __init__(self) -> None:
        self.memory = MemoryRelay(device_id="")
        self.grants: list[dict] = []
        #: widgetGrantRemoved: 1 in the hello reply (the Navide-Server from Q2 on).
        self.grant_removed = True
        #: Grants with a non-empty removed refused as removed_listed, this many times.
        self.refuse_listed = 0
        self.grant_attempts = 0
        self.acks: list[str] = []
        #: Every widget frame computers sent, by type.
        self.frames: list[str] = []
        #: Frame types answered UNKNOWN_TYPE, as a server without them does.
        self.unknown: set[str] = set()
        self.server = FakeServer(responder=self._respond)

    def _respond(self, conn, message):
        kind = str(message.get("type") or "")
        if kind == "auth.hello":
            self.memory._device_id = (message.get("payload") or {}).get("deviceId")
            reply = default_responder(conn, message)
            if self.grant_removed and isinstance(reply, dict):
                reply["payload"]["widgetGrantRemoved"] = 1
            return reply
        if kind == "mobile.devices.revoke":
            return _ok(message, {})
        if kind.startswith("widget.") or kind == "mobile.widgetKey":
            self.frames.append(kind)
            asyncio.get_running_loop().create_task(self._answer(conn, message))
            return None
        return default_responder(conn, message)

    async def _answer(self, conn, message) -> None:
        kind, payload = message["type"], message.get("payload") or {}
        try:
            if kind == "widget.keys.get":
                body = await self.memory.keys_get()
            elif kind == "widget.keys.put":
                body = await self.memory.keys_put(payload)
            elif kind == "widget.keyring.join":
                body = await self.memory.keyring_join(payload)
            elif kind == "widget.put":
                body = {"cursor": await self.memory.put(payload["envelope"])}
            elif kind == "widget.rotate.status":
                body = {"ke": 1, "needed": False, "leaving": [], "leavingComputers": [], "lock": None}
            elif kind == "widget.rotate.begin":
                body = await self.memory.rotate_begin(payload["ke"])
            elif kind == "widget.rotate.renew":
                body = await self.memory.rotate_renew()
            elif kind == "widget.rotate.stage":
                body = await self.memory.rotate_stage(payload)
            elif kind == "widget.rotate.commit":
                body = await self.memory.rotate_commit(payload)
            elif kind == "widget.sync":
                body = await self.memory.sync(payload["cursor"])
            elif kind == "mobile.widgetKey":
                self.grant_attempts += 1
                if self.refuse_listed and payload.get("removed"):
                    self.refuse_listed -= 1
                    raise RelayError("BAD_REQUEST", details={"reason": "removed_listed"})
                self.grants.append(payload)
                body = {"delivered": True}
            elif kind == "widget.removed.ack":
                self.acks.append(payload["reqId"])
                body = {}
            elif kind in self.unknown:
                raise RelayError("UNKNOWN_TYPE")
            else:
                raise RelayError("BAD_REQUEST")
            reply = _ok(message, body)
        except RelayError as exc:
            reply = {"id": message["id"], "type": f"{kind}.result", "ok": False,
                     "error": {"code": exc.code, "message": exc.code.lower(), "details": exc.details}}
        await conn._inbox.put(json.dumps(reply))

    async def push(self, frame: dict) -> None:
        await self.server.opened[-1].push(frame)


async def test_a_signed_in_link_is_the_relay_and_sends_what_waited() -> None:
    waiting = await service.publish(_small(), "a · claude")
    assert waiting["delivery"] == "waiting"
    ws = WidgetServer()
    link = await _connected(ws.server)
    try:
        await _until(lambda: bool(ws.memory.envelopes))
        relay = current_relay()
        assert isinstance(relay, link_relay.ServerLinkRelay)
        hello = ws.server.opened[0].hellos[0]
        assert relay.device_id() == hello["deviceId"] == link._device_id
        (envelope,) = ws.memory.envelopes.values()
        assert crypto.open_envelope(keys.load().k, envelope)["by"] == hello["deviceId"]
        assert (await service.list_widgets())["widgets"][0]["delivery"] == "sent"
        # The quota the server pushes is what the relay reports.
        await ws.push({"type": "widget.quota", "payload": {"limits": {"widgets": 10}, "used": {"widgets": 1}}})
        await _until(lambda: relay._quota is not None)
        assert await relay.quota() == {"limits": {"widgets": 10}, "used": {"widgets": 1}}
    finally:
        await link.stop()
    assert current_relay() is None


def _phone() -> tuple[str, Ed25519PrivateKey]:
    key = Ed25519PrivateKey.generate()
    raw = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    public = mobile_pairing.b64url(raw)
    mobile_pairing.add_trusted("ph-1", "Pixel", public, mobile_pairing.new_pairing_id())
    return public, key


def _key_request(key: Ed25519PrivateKey, device_id: str, xpub: str, req_id: str = "rq-1") -> dict:
    sent_at = int(time.time() * 1000)
    message = link_relay._request_message(req_id, "ph-1", device_id, xpub, sent_at)
    return {"reqId": req_id, "deviceId": device_id, "xpub": xpub, "sentAt": sent_at,
            "sig": crypto.b64url(key.sign(message)), "phoneId": "ph-1"}


async def test_a_paired_phone_gets_k_and_goes_on_the_keyring() -> None:
    ws = WidgetServer()
    link = await _connected(ws.server)
    try:
        await service.publish(_small(), "a · claude")  # makes the account's keys
        held = keys.load()
        public, key = _phone()
        exchange = X25519PrivateKey.generate()
        xpub = crypto.data_key_public(exchange)
        await ws.push({"type": "mobile.widgetKey.request", "payload": _key_request(key, link._device_id, xpub)})
        await _until(lambda: bool(ws.grants))
        (grant,) = ws.grants
        assert grant["phoneId"] == "ph-1" and grant["reqId"] == "rq-1" and grant["ke"] == held.ke
        digest = crypto.sha256hex(crypto.from_b64url(grant["nonce"]) + crypto.from_b64url(grant["ct"]))
        assert grant["removed"] == []
        signed = crypto.key_grant_message(link._device_id, "ph-1", "rq-1", xpub, grant["epk"], grant["ke"], digest,
                                          grant["accountSignPub"], [])
        Ed25519PublicKey.from_public_bytes(
            crypto.from_b64url(link_relay.keys.pairing_public_key())).verify(crypto.from_b64url(grant["sig"]), signed)
        contents = crypto.open_keyring(held.r, ws.memory.blobs["keyring"])
        assert {"phoneId": "ph-1", "signingKey": public, "xpub": xpub} in contents["phones"]
        # The same request again, or one not signed by the phone, gets no second grant.
        await ws.push({"type": "mobile.widgetKey.request", "payload": _key_request(key, link._device_id, xpub)})
        forged = _key_request(Ed25519PrivateKey.generate(), link._device_id, xpub, req_id="rq-2")
        await ws.push({"type": "mobile.widgetKey.request", "payload": forged})
        await asyncio.sleep(0.2)
        assert len(ws.grants) == 1
    finally:
        await link.stop()


async def test_a_key_grant_signs_the_keyrings_removed_computers() -> None:
    ws = WidgetServer()
    link = await _connected(ws.server)
    try:
        await service.publish(_small(), "a · claude")
        held = keys.load()
        keyring = ws.memory.blobs["keyring"]
        contents = crypto.open_keyring(held.r, keyring)
        contents["removed"] = ["computer-old-2", "computer-old-1"]
        await ws.memory.keys_put({"ke": keyring["ke"], "base": keyring["nonce"],
                                  "keyring": crypto.seal_keyring(held.r, keyring["ke"], contents)})
        _public, key = _phone()
        xpub = crypto.data_key_public(X25519PrivateKey.generate())
        await ws.push({"type": "mobile.widgetKey.request", "payload": _key_request(key, link._device_id, xpub, req_id="rq-removed")})
        await _until(lambda: bool(ws.grants))
        (grant,) = ws.grants
        assert grant["removed"] == ["computer-old-1", "computer-old-2"]
        digest = crypto.sha256hex(crypto.from_b64url(grant["nonce"]) + crypto.from_b64url(grant["ct"]))
        signed = crypto.key_grant_message(link._device_id, "ph-1", "rq-removed", xpub, grant["epk"], grant["ke"], digest,
                                          grant["accountSignPub"], ["computer-old-2", "computer-old-1"])
        Ed25519PublicKey.from_public_bytes(
            crypto.from_b64url(link_relay.keys.pairing_public_key())).verify(crypto.from_b64url(grant["sig"]), signed)
        # Joining the phone onto the keyring keeps the list as it was.
        assert crypto.open_keyring(held.r, ws.memory.blobs["keyring"])["removed"] == ["computer-old-2",
                                                                                     "computer-old-1"]
    finally:
        await link.stop()


async def _reconnected(ws: WidgetServer, link) -> None:
    n = len(ws.server.opened)
    await ws.server.opened[-1].close()
    await _until(lambda: len(ws.server.opened) > n and bool(ws.server.opened[-1].syncs) and link._authenticated)


async def test_without_the_servers_flag_widgets_wait_here_and_nothing_is_sent() -> None:
    ws = WidgetServer()
    ws.grant_removed = False
    link = await _connected(ws.server)
    try:
        assert current_relay() is None
        assert (await service.publish(_small(), "a · claude"))["delivery"] == "waiting"
        assert (await service.update_data("build-status", {"name": "x"}, "a · claude"))["delivery"] == "waiting"
        _public, key = _phone()
        xpub = crypto.data_key_public(X25519PrivateKey.generate())
        await ws.push({"type": "mobile.widgetKey.request", "payload": _key_request(key, link._device_id, xpub)})
        await ws.push({"type": "widget.rotate.needed", "payload": {"leaving": ["ph-1"], "leavingComputers": []}})
        await link_relay.leaving(phones=["ph-1"])
        await _reconnected(ws, link)
        await asyncio.sleep(0.2)
        assert ws.frames == [] and keys.load() is None and not keys.pending_path().exists()
    finally:
        await link.stop()


async def test_without_the_recovery_code_in_the_window_the_flag_turns_nothing_on(
        monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(recovery, "RECOVERY_CODE_IN_WINDOW", False)
    ws = WidgetServer()
    link = await _connected(ws.server)
    try:
        assert link._widget_grant_removed is True and current_relay() is None
        assert (await service.publish(_small(), "a · claude"))["delivery"] == "waiting"
        await _reconnected(ws, link)
        await asyncio.sleep(0.2)
        assert ws.frames == [] and keys.load() is None
        assert recovery.pending_recovery_code() is None
    finally:
        await link.stop()


async def test_the_flag_on_a_later_connection_sends_what_waited_without_a_restart() -> None:
    ws = WidgetServer()
    ws.grant_removed = False
    link = await _connected(ws.server)
    try:
        await service.publish(_small(), "a · claude")
        ws.grant_removed = True
        await _reconnected(ws, link)
        await _until(lambda: bool(ws.memory.envelopes))
        assert keys.load() is not None
        assert (await service.list_widgets())["widgets"][0]["delivery"] == "sent"
    finally:
        await link.stop()


async def test_a_server_that_loses_the_flag_pauses_widgets_until_it_is_back() -> None:
    ws = WidgetServer()
    link = await _connected(ws.server)
    try:
        await service.publish(_small(), "a · claude")
        held, sent = keys.load(), dict(ws.memory.envelopes)
        ws.grant_removed = False  # the server went back to an older version
        await _reconnected(ws, link)
        ws.frames.clear()
        paused = await service.publish(_small("second"), "a · claude")
        assert paused["ok"] is True and paused["delivery"] == "waiting"
        await asyncio.sleep(0.2)
        assert ws.frames == [] and ws.memory.envelopes == sent and keys.load().k == held.k
        ws.grant_removed = True
        await _reconnected(ws, link)
        await _until(lambda: len(ws.memory.envelopes) == 2)
        assert keys.load().k == held.k  # the same keys go on
        assert {w["delivery"] for w in (await service.list_widgets())["widgets"]} == {"sent"}
    finally:
        await link.stop()


async def test_a_server_that_does_not_know_recovery_pending_is_asked_once_and_logs_no_warning(caplog) -> None:
    ws = WidgetServer()
    ws.unknown = {"widget.recovery.pending"}
    link = await _connected(ws.server)
    try:
        with caplog.at_level("INFO", logger="agent_team_backend.agent_widgets"):
            assert (await service.publish(_small(), "a · claude"))["delivery"] == "sent"
            await _reconnected(ws, link)
            await asyncio.sleep(0.2)
        assert ws.frames.count("widget.recovery.pending") == 1
        assert [r for r in caplog.records if "recovery pending" in r.getMessage()] == []
    finally:
        await link.stop()


async def _request_with_removed(ws: WidgetServer, link, req_id: str) -> None:
    await service.publish(_small(), "a · claude")
    held = keys.load()
    keyring = ws.memory.blobs["keyring"]
    contents = crypto.open_keyring(held.r, keyring)
    contents["removed"] = ["computer-old-1"]
    await ws.memory.keys_put({"ke": keyring["ke"], "base": keyring["nonce"],
                              "keyring": crypto.seal_keyring(held.r, keyring["ke"], contents)})
    _public, key = _phone()
    xpub = crypto.data_key_public(X25519PrivateKey.generate())
    await ws.push({"type": "mobile.widgetKey.request", "payload": _key_request(key, link._device_id, xpub,
                                                                                req_id=req_id)})


async def test_a_grant_refused_as_removed_listed_rotates_once_and_goes_again() -> None:
    ws = WidgetServer()
    ws.refuse_listed = 1
    link = await _connected(ws.server)
    try:
        await _request_with_removed(ws, link, "rq-listed-1")
        await _until(lambda: bool(ws.grants))
        (grant,) = ws.grants
        assert ws.grant_attempts == 2
        # The rotation in between moved the keys on; the grant that went is for them.
        assert ws.memory.blobs["keyring"]["ke"] == 2 and keys.load().ke == 2 and grant["ke"] == 2
        assert grant["reqId"] == "rq-listed-1" and grant["removed"] == ["computer-old-1"]
    finally:
        await link.stop()


async def test_a_second_removed_listed_is_not_tried_again() -> None:
    ws = WidgetServer()
    ws.refuse_listed = 5
    link = await _connected(ws.server)
    try:
        await _request_with_removed(ws, link, "rq-listed-2")
        await _until(lambda: ws.grant_attempts == 2)
        await asyncio.sleep(0.3)
        assert ws.grant_attempts == 2 and ws.grants == []
        assert ws.memory.blobs["keyring"]["ke"] == 2  # one rotation, not more
    finally:
        await link.stop()


async def test_a_computer_joined_again_is_not_sent_as_removed() -> None:
    ws = WidgetServer()
    link = await _connected(ws.server)
    try:
        await service.publish(_small(), "a · claude")
        held = keys.load()
        keyring = ws.memory.blobs["keyring"]
        contents = crypto.open_keyring(held.r, keyring)
        back = dict(contents["computers"][0], deviceId="computer-back-1")
        # Written by an older computer: the one that came back is on both lists.
        contents["computers"] = contents["computers"] + [back]
        contents["removed"] = ["computer-back-1", "computer-old-1"]
        await ws.memory.keys_put({"ke": keyring["ke"], "base": keyring["nonce"],
                                  "keyring": crypto.seal_keyring(held.r, keyring["ke"], contents)})
        _public, key = _phone()
        xpub = crypto.data_key_public(X25519PrivateKey.generate())
        await ws.push({"type": "mobile.widgetKey.request",
                       "payload": _key_request(key, link._device_id, xpub, req_id="rq-back")})
        await _until(lambda: bool(ws.grants))
        assert ws.grants[0]["removed"] == ["computer-old-1"]
    finally:
        await link.stop()


async def test_a_paired_phones_removal_is_taken_and_acknowledged() -> None:
    ws = WidgetServer()
    link = await _connected(ws.server)
    try:
        await service.publish(_small(), "a · claude")
        held = keys.load()
        _public, key = _phone()
        rev = int(time.time() * 1000) + 10_000
        envelope = crypto.seal_envelope(k=held.k, ke=held.ke, kind="removed", rev=rev, widget_id="build-status",
                                        body="{}", by="phone:ph-1", agent="", signer=key)
        await ws.push({"type": "widget.removed", "payload": {"reqId": "rm-1", "phoneId": "ph-1",
                                                             "envelope": envelope}})
        await _until(lambda: ws.acks == ["rm-1"])
        assert (await service.list_widgets())["widgets"] == []
        # Signed by someone else: acknowledged, and nothing changes.
        await service.publish(_small("other"), "a · claude")
        forged = crypto.seal_envelope(k=held.k, ke=held.ke, kind="removed", rev=rev, widget_id="other", body="{}",
                                      by="phone:ph-1", agent="", signer=Ed25519PrivateKey.generate())
        await ws.push({"type": "widget.removed", "payload": {"reqId": "rm-2", "phoneId": "ph-1",
                                                             "envelope": forged}})
        await _until(lambda: ws.acks == ["rm-1", "rm-2"])
        assert [w["id"] for w in (await service.list_widgets())["widgets"]] == ["other"]
    finally:
        await link.stop()


async def test_rotation_and_computer_left_pushes_reach_their_handlers(monkeypatch) -> None:
    calls: list[tuple] = []

    async def rec(name: str, *args: Any) -> None:
        calls.append((name, *args))

    rotation = types.ModuleType("agent_team_backend.agent_widgets.rotation")
    rotation.on_link_up = lambda: rec("up")  # type: ignore[attr-defined]
    rotation.on_rotate_needed = lambda p: rec("needed", p)  # type: ignore[attr-defined]
    rotation.on_rotated = lambda p: rec("rotated", p)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "agent_team_backend.agent_widgets.rotation", rotation)
    monkeypatch.setattr(keys, "on_computer_left", lambda d, reason="": rec("left", d, reason), raising=False)
    ws = WidgetServer()
    link = await _connected(ws.server)
    try:
        await _until(lambda: ("up",) in calls)
        await ws.push({"type": "widget.rotate.needed", "payload": {"leaving": ["ph-9"], "leavingComputers": []}})
        await ws.push({"type": "widget.rotated", "payload": {"ke": 2, "cursor": 5}})
        await ws.push({"type": "widget.computer.left", "payload": {"deviceId": "dev-b", "reason": "signed-out"}})
        await _until(lambda: len(calls) == 4)
        assert calls[1:] == [("needed", {"leaving": ["ph-9"], "leavingComputers": []}),
                             ("rotated", {"ke": 2, "cursor": 5}), ("left", "dev-b", "signed-out")]
    finally:
        await link.stop()


async def test_pushes_with_no_handler_yet_are_ignored(monkeypatch) -> None:
    monkeypatch.delitem(sys.modules, "agent_team_backend.agent_widgets.rotation", raising=False)
    relay = link_relay.ServerLinkRelay(FakeLink())
    await link_relay.on_event(relay, "widget.rotated", {"ke": 2})
    await link_relay.on_event(relay, "widget.changed", {"cursor": 3})


# ---- who leaves: the key rotation is asked for ---------------------------------


def _fake_rotation(monkeypatch, calls: list, fail: bool = False) -> None:
    async def request(*, leaving_phones=(), leaving_computers=(), relay=None):
        calls.append((list(leaving_phones), list(leaving_computers)))
        if fail:
            raise RuntimeError("relay down")
        return {"ok": True}

    rotation = types.ModuleType("agent_team_backend.agent_widgets.rotation")
    rotation.request = request  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "agent_team_backend.agent_widgets.rotation", rotation)


async def test_a_phone_revoked_here_asks_for_a_rotation_without_it(monkeypatch) -> None:
    calls: list = []
    _fake_rotation(monkeypatch, calls)
    _phone()
    ws = WidgetServer()
    link = await _connected(ws.server)
    try:
        assert (await link.revoke_mobile_device("ph-1"))["ok"] is True
        assert calls == [(["ph-1"], [])]
    finally:
        await link.stop()


async def test_a_refused_revoke_asks_for_nothing(monkeypatch) -> None:
    calls: list = []
    _fake_rotation(monkeypatch, calls)
    _phone()
    link = server_link.ServerLink.__new__(server_link.ServerLink)

    async def refused(_type, _payload):
        return {"ok": False, "error": {"code": "LINK_OFFLINE", "message": "down"}}

    link._carry = refused  # type: ignore[method-assign]
    assert (await link.revoke_mobile_device("ph-1"))["ok"] is False
    assert calls == []


async def test_a_computer_unpaired_here_asks_for_a_rotation_without_it(monkeypatch) -> None:
    from agent_team_backend import trust_store, ws_handlers

    calls: list = []
    _fake_rotation(monkeypatch, calls)
    monkeypatch.setattr(server_link, "local_device_id", lambda: "dev-mine")
    monkeypatch.setattr(trust_store, "forget_device", lambda d: {"found": d == "dev-b"})
    monkeypatch.setattr(server_link, "forget_access_requests_for_device", lambda d: False)
    monkeypatch.setattr(server_link, "trust_full", lambda: False)

    async def nothing(*_a, **_k):
        return None

    monkeypatch.setattr(server_link, "revoke_pairing", nothing)
    monkeypatch.setattr(ws_handlers, "_announce_trust_notices", nothing)

    class Session:
        sent: list = []

        async def send_json(self, frame):
            self.sent.append(frame)

    await ws_handlers.unpair_device(Session(), "m1", "p2p.trust.device.unpair", "dev-b")
    await ws_handlers.unpair_device(Session(), "m2", "p2p.trust.device.unpair", "dev-unknown")
    assert calls == [([], ["dev-b"])]


async def test_a_failed_rotation_request_never_undoes_the_removal(monkeypatch) -> None:
    calls: list = []
    _fake_rotation(monkeypatch, calls, fail=True)
    await link_relay.leaving(phones=["ph-1"])
    assert calls == [(["ph-1"], [])]


async def test_no_rotation_module_yet_is_ignored(monkeypatch) -> None:
    monkeypatch.setitem(sys.modules, "agent_team_backend.agent_widgets.rotation", None)
    await link_relay.leaving(computers=["dev-b"])


# ---- Q6: recoveryPending -------------------------------------------------------


async def test_recovery_pending_is_sent_and_answered_as_is() -> None:
    link = FakeLink()
    link.replies["widget.recovery.pending"] = {"ok": True, "payload": {"recoveryPending": None}}
    relay = link_relay.ServerLinkRelay(link)
    assert await relay.recovery_pending("clear") == {"recoveryPending": None}
    assert link.sent == [("widget.recovery.pending", {"state": "clear"})]


async def test_keys_get_carries_recovery_pending_as_is() -> None:
    pending = {"deviceId": "dev-b", "name": "Mac", "at": "2026-12-21T02:25:00Z"}
    link = FakeLink()
    link.replies["widget.keys.get"] = {"ok": True, "payload": {"ke": 1, "recoveryPending": pending}}
    assert (await link_relay.ServerLinkRelay(link).keys_get())["recoveryPending"] == pending


async def test_a_recovery_pending_push_reaches_keys(monkeypatch) -> None:
    seen: list = []

    async def changed(value):
        seen.append(value)

    monkeypatch.setattr(keys, "on_recovery_pending_changed", changed, raising=False)
    relay = link_relay.ServerLinkRelay(FakeLink())
    await link_relay.on_event(relay, "widget.recovery.pending.changed", {"recoveryPending": None})
    await link_relay.on_event(relay, "widget.recovery.pending.changed",
                              {"recoveryPending": {"deviceId": "dev-b", "name": "Mac", "at": "t"}})
    assert seen == [None, {"deviceId": "dev-b", "name": "Mac", "at": "t"}]
