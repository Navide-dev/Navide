"""Agent widgets on the computer: the format check, the envelope, the account's
keys and publishing through the relay (plan agent_85fa1e)."""

from __future__ import annotations

import base64
import json
import sys
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

from agent_team_backend import device_signing
from agent_team_backend.agent_widgets import crypto, keys, service
from agent_team_backend.agent_widgets.relay import MemoryRelay, set_relay
from agent_team_backend.agent_widgets.schema import WidgetRefused, check_definition

FIXTURES = Path(__file__).parent / "data" / "widget_fixtures"


@pytest.fixture(autouse=True)
def _no_relay():
    set_relay(None)
    yield
    set_relay(None)


def _fixture(kind: str, name: str) -> dict:
    return json.loads((FIXTURES / kind / name).read_text(encoding="utf-8"))


def _small(widget_id: str = "build-status", **extra) -> dict:
    return {"v": 1, "id": widget_id, "title": "Build",
            "layouts": {"small": {"type": "vstack", "children": [
                {"type": "text", "bind": "$.name", "style": "headline"},
                {"type": "progress", "bind": "$.pct", "variant": "circular", "color": "accent"}]}},
            "data": {"name": "Navide", "pct": 0.6}, **extra}


# ---- the format ----------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(p.name for p in (FIXTURES / "valid").glob("*.json")))
def test_every_valid_fixture_is_accepted(name: str) -> None:
    check_definition(_fixture("valid", name))


@pytest.mark.parametrize("name, code", [
    ("bad-id.json", "bad_definition"),
    ("bind-expression.json", "bad_bind"),
    ("chart-too-many-values.json", "bad_node"),
    ("external-route.json", "bad_route"),
    ("hex-color.json", "bad_color"),
    ("image-url-node.json", "bad_node"),
    ("list-too-many-rows.json", "bad_node"),
    ("no-layout.json", "bad_definition"),
    ("text-and-bind.json", "bad_node"),
    ("unknown-icon.json", "bad_icon"),
    ("unknown-size.json", "bad_definition"),
    ("version-2.json", "bad_definition"),
])
def test_every_invalid_fixture_is_refused_with_its_code(name: str, code: str) -> None:
    with pytest.raises(WidgetRefused) as refused:
        check_definition(_fixture("invalid", name))
    assert refused.value.code == code


def test_every_invalid_fixture_has_an_expected_code() -> None:
    listed = {"bad-id.json", "bind-expression.json", "chart-too-many-values.json", "external-route.json",
              "hex-color.json", "image-url-node.json", "list-too-many-rows.json", "no-layout.json",
              "text-and-bind.json", "unknown-icon.json", "unknown-size.json", "version-2.json"}
    assert {p.name for p in (FIXTURES / "invalid").glob("*.json")} == listed


def _nested(depth: int) -> dict:
    node: dict = {"type": "spacer"}
    for _ in range(depth - 1):
        node = {"type": "vstack", "children": [node]}
    return node


def test_limits() -> None:
    check_definition({**_small(), "layouts": {"small": _nested(6)}})
    with pytest.raises(WidgetRefused) as refused:
        check_definition({**_small(), "layouts": {"small": _nested(7)}})
    assert refused.value.code == "too_deep"

    wide = {"type": "vstack", "children": [{"type": "hstack", "children": [{"type": "spacer"}] * 12}] * 5}
    with pytest.raises(WidgetRefused) as refused:
        check_definition({**_small(), "layouts": {"small": wide}})
    assert refused.value.code == "too_many_nodes"

    with pytest.raises(WidgetRefused) as refused:
        check_definition(_small(data={"text": "x" * 201}))
    assert refused.value.code == "too_large"

    with pytest.raises(WidgetRefused) as refused:
        check_definition(_small(data={f"k{i}": "x" * 190 for i in range(100)}))
    assert refused.value.code == "too_large"

    with pytest.raises(WidgetRefused) as refused:
        check_definition({**_small(), "layouts": {"small": {"type": "text", "bind": "@.name"}}})
    assert refused.value.code == "bad_bind"

    with pytest.raises(WidgetRefused) as refused:
        check_definition(_small(timeline=[{"at": 5, "data": {}}, {"at": 5, "data": {}}]))
    assert refused.value.code == "bad_definition"

    with pytest.raises(WidgetRefused) as refused:
        check_definition(_small(data={"line": "a\tb"}))
    assert refused.value.code == "bad_node"


# ---- the envelope ----------------------------------------------------------------


def test_an_envelope_opens_and_verifies_as_the_phone_checks_it() -> None:
    k = crypto.random_key()
    signer = device_signing.private_key()
    body = json.dumps(_small())
    envelope = crypto.seal_envelope(k=k, ke=1, kind="def", rev=7, widget_id="build-status", body=body,
                                    by="device-1", agent="release · claude", signer=signer)
    assert set(envelope) == {"wid", "ke", "kind", "rev", "nonce", "ct"}
    assert len(envelope["wid"]) == 43 and len(envelope["nonce"]) == 16
    assert "build-status" not in json.dumps(envelope)
    inner = crypto.open_envelope(k, envelope)
    assert inner["id"] == "build-status" and inner["body"] == body and inner["by"] == "device-1"
    public = Ed25519PublicKey.from_public_bytes(base64.b64decode(device_signing.public_key()))
    assert crypto.check_signature(public, envelope, inner)

    tampered = {**envelope, "rev": 8}
    with pytest.raises(Exception):
        crypto.open_envelope(k, tampered)
    with pytest.raises(Exception):
        crypto.open_envelope(crypto.random_key(), envelope)


def test_hid_is_hmac_under_the_hkdf_id_key() -> None:
    import hashlib
    import hmac

    k = bytes(range(32))
    kid = crypto.hkdf32(k, "navide/widget-id/v1")
    expected = base64.urlsafe_b64encode(hmac.new(kid, b"widget:x", hashlib.sha256).digest()).rstrip(b"=").decode()
    assert crypto.widget_hid(k, "x") == expected


def test_a_key_grant_opens_with_the_phone_exchange_key() -> None:
    k = crypto.random_key()
    phone = X25519PrivateKey.generate()
    xpub = crypto.data_key_public(phone)
    grant = crypto.key_grant(k=k, ke=1, device_id="device-1", phone_id="phone-1", req_id="r1", xpub=xpub,
                             account_sign_pub="A" * 43, signer=device_signing.private_key())
    info = "navide/widget-key/v1\nphone-1\nr1\n1"
    shared = phone.exchange(crypto.X25519PublicKey.from_public_bytes(crypto.from_b64url(grant["epk"])))
    assert crypto._open(crypto.hkdf32(shared, info), grant["nonce"], grant["ct"], info) == k


# ---- the account's keys ------------------------------------------------------------


async def test_the_first_computer_creates_epoch_one_and_keeps_its_keys() -> None:
    relay = MemoryRelay(device_id="device-1")
    made = await keys.ensure(relay)
    assert made.ke == 1 and made.r is not None
    stored = relay.blobs
    assert set(stored) == {"keyring", "dataKey", "dataKeyNotice"}
    contents = crypto.open_keyring(made.r, stored["keyring"])
    assert crypto.from_b64url(contents["K"]) == made.k
    assert contents["computers"] == [{"deviceId": "device-1", "signingKey": keys.pairing_public_key()}]
    assert keys.load().k == made.k
    assert (await keys.ensure(relay)).k == made.k


async def test_a_computer_that_loses_the_create_race_keeps_nothing() -> None:
    relay = MemoryRelay()
    other = await keys.ensure(relay)
    keys._reset_for_test()
    with pytest.raises(keys.NeedsRecoveryCode):
        await keys.ensure(relay)
    assert keys.load() is None
    assert relay.blobs["keyring"]["ke"] == other.ke


# ---- publishing ----------------------------------------------------------------------


async def test_publish_without_a_relay_waits_and_goes_out_on_flush() -> None:
    answer = await service.publish(_small(), "release · claude")
    assert answer["ok"] and answer["delivery"] == "waiting" and answer["waiting_reason"] == "no_relay"
    relay = MemoryRelay(device_id="device-1")
    set_relay(relay)
    assert await service.flush() == {"waiting": 0}
    (envelope,) = relay.envelopes.values()
    inner = crypto.open_envelope(keys.load().k, envelope)
    assert json.loads(inner["body"])["id"] == "build-status"
    assert inner["agent"] == "release · claude" and inner["by"] == "device-1"


async def test_publish_update_remove_list() -> None:
    relay = MemoryRelay(device_id="device-1")
    set_relay(relay)
    first = await service.publish(_small(), "a · claude")
    assert first["delivery"] == "sent"
    updated = await service.update_data("build-status", {"name": "Navide", "pct": 0.9}, "a · claude")
    assert updated["rev"] > first["rev"]
    listed = await service.list_widgets()
    assert [w["id"] for w in listed["widgets"]] == ["build-status"] and listed["relay"] == "linked"
    removed = await service.remove("build-status", "a · claude")
    assert removed["removed"] is True
    assert [kind for (_wid, kind) in relay.envelopes] == ["removed"]
    assert (await service.list_widgets())["widgets"] == []
    with pytest.raises(WidgetRefused) as refused:
        await service.update_data("build-status", {}, "a · claude")
    assert refused.value.code == "not_found"


async def test_a_credential_is_refused_and_never_echoed() -> None:
    fake = "ghp_" + "Ab1" * 12
    with pytest.raises(WidgetRefused) as refused:
        await service.publish(_small(data={"name": fake, "pct": 0.1}), "")
    assert refused.value.code == "secret_found"
    assert fake not in json.dumps(refused.value.to_dict())
    assert not service.store_path().exists()


async def test_quota_full_stores_nothing() -> None:
    relay = MemoryRelay(limits={"storageBytes": 5_000_000, "widgets": 1, "writesPerMinute": 30})
    set_relay(relay)
    await service.publish(_small("one"), "")
    with pytest.raises(WidgetRefused) as refused:
        await service.publish(_small("two"), "")
    assert refused.value.code == "quota_full" and refused.value.details["which"] == "widgets"
    assert [w["id"] for w in (await service.list_widgets())["widgets"]] == ["one"]
    # A removal always goes through.
    assert (await service.remove("one", ""))["removed"] is True


async def test_rev_never_goes_back(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "_now_ms", lambda: 1000)
    first = await service.publish(_small(), "")
    second = await service.update_data("build-status", {"name": "x", "pct": 0.2}, "")
    assert (first["rev"], second["rev"]) == (1000, 1001)


@pytest.mark.skipif(sys.platform == "win32", reason="mode bits are POSIX only; Windows uses DPAPI")
def test_the_stores_are_owner_only() -> None:
    import stat

    keys.save(keys.AccountKeys(ke=1, k=crypto.random_key(), data_private=X25519PrivateKey.generate()))
    assert stat.S_IMODE(keys.keys_path().stat().st_mode) == 0o600


async def test_the_switch_off_refuses_new_writes_but_not_removal(monkeypatch: pytest.MonkeyPatch) -> None:
    await service.publish(_small(), "")
    async def off() -> bool:
        return False
    monkeypatch.setattr(service, "publishing_enabled", off)
    for call in (service.publish(_small("other"), ""), service.update_data("build-status", {}, "")):
        with pytest.raises(WidgetRefused) as refused:
            await call
        assert refused.value.code == "disabled"
    listed = await service.list_widgets()
    assert listed["enabled"] is False and [w["id"] for w in listed["widgets"]] == ["build-status"]
    assert (await service.remove("build-status", ""))["removed"] is True


async def test_the_switch_reads_only_an_explicit_false_as_off(monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_team_backend import app

    for stored, expected in (({}, True), ({service.ENABLED_SETTING: True}, True),
                             ({service.ENABLED_SETTING: False}, False), ({service.ENABLED_SETTING: "no"}, True)):
        monkeypatch.setattr(app.ui_settings_store, "get", lambda stored=stored: stored)
        assert await service.publishing_enabled() is expected
