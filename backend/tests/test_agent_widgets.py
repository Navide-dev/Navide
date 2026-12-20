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
                             account_sign_pub="A" * 43, removed=[], signer=device_signing.private_key())
    info = "navide/widget-key/v1\nphone-1\nr1\n1"
    shared = phone.exchange(crypto.X25519PublicKey.from_public_bytes(crypto.from_b64url(grant["epk"])))
    assert crypto._open(crypto.hkdf32(shared, info), grant["nonce"], grant["ct"], info) == k


# ---- the account's keys ------------------------------------------------------------


async def test_the_first_computer_creates_epoch_one_and_keeps_its_keys() -> None:
    relay = MemoryRelay(device_id="device-1")
    made = await keys.ensure(relay)
    assert made.ke == 1 and made.r is not None
    stored = relay.blobs
    assert set(stored) == {"keyring", "dataKey", "dataKeyNotice", "recovery"}
    contents = crypto.open_keyring(made.r, stored["keyring"])
    assert crypto.from_b64url(contents["K"]) == made.k
    (entry,) = contents["computers"]
    assert {k: entry[k] for k in ("deviceId", "signingKey", "xpub")} == {
        "deviceId": "device-1", "signingKey": keys.pairing_public_key(), "xpub": keys.computer_exchange_public()}
    assert crypto.check_computer_cert(crypto.account_signing_key(made.r).public_key(), 1, entry["cert"], entry["xpub"])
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


# ---- security review 12-20: credential scan ----------------------------------------


def _gh_token() -> str:
    return "ghp_" + "Ab1" * 12


def _jwt() -> str:
    return "eyJ" + "hbGciOiJI" + "." + "eyJzdWIi" + "OjEyMyJ9" + "." + "sig" + "XyZ12345abc"


@pytest.mark.parametrize("hide", [
    pytest.param(lambda t: {"name": t[:6] + "​" + t[6:]}, id="zero-width inside"),
    pytest.param(lambda t: {"name": t[:6] + "‮" + t[6:]}, id="bidi control inside"),
    pytest.param(lambda t: {"name": t[:6] + " " + t[6:16] + "\n" + t[16:]}, id="whitespace inside"),
    pytest.param(lambda t: {"parts": [t[:8], t[8:20], t[20:]]}, id="split across a list"),
    pytest.param(lambda t: {"chars": list(t)}, id="array of characters"),
    pytest.param(lambda t: {"a": t[:10], "b": t[10:]}, id="split across object values"),
    pytest.param(lambda t: {t: 1}, id="in an object key"),
    pytest.param(lambda t: {"aws": "AKIA" + "QWER" * 4}, id="AKIA prefix"),
    pytest.param(lambda t: {"openai": "sk-" + "proj" + "Ab1" * 8}, id="sk- prefix"),
    pytest.param(lambda t: {"jwt": _jwt()}, id="JWT"),
    pytest.param(lambda t: {"auth": "Bearer " + "Ab1Cd2" * 4}, id="bearer token"),
])
async def test_a_hidden_credential_is_still_refused(hide) -> None:
    with pytest.raises(WidgetRefused) as refused:
        await service.update_data("build-status", hide(_gh_token()), "")
    assert refused.value.code == "secret_found"
    with pytest.raises(WidgetRefused) as refused:
        await service.publish(_small(data=hide(_gh_token())), "")
    assert refused.value.code == "secret_found"


@pytest.mark.parametrize("value", [
    "3f" * 32,  # a git SHA-256
    "a94a8fe5ccb19ba61c4c0873d391e987982fbbd3",  # a git SHA-1
    "task-runner finished",
    "Bearer authentication is required here",
    "零寬連接字 👩‍💻 可以",
])
async def test_ordinary_text_is_not_taken_for_a_credential(value: str) -> None:
    assert (await service.publish(_small(data={"name": value, "pct": 0.1}), ""))["ok"]


@pytest.mark.parametrize("where", ["type", "key", "size"])
async def test_a_refusal_never_echoes_a_secret_hidden_in_a_type_or_key(where: str) -> None:
    token = _gh_token()
    definition = _small()
    if where == "type":
        definition["layouts"]["small"]["children"][0]["type"] = token
    elif where == "key":
        definition["layouts"]["small"][token] = 1
    else:
        definition["layouts"][token] = definition["layouts"].pop("small")
    with pytest.raises(WidgetRefused) as refused:
        await service.publish(definition, "")
    assert token not in json.dumps(refused.value.to_dict()) and token not in str(refused.value)


@pytest.mark.parametrize("where", ["type", "size"])
def test_a_format_refusal_does_not_echo_the_value(where: str) -> None:
    marker = "zz-marker-value"
    definition = _small()
    if where == "type":
        definition["layouts"]["small"]["children"][0]["type"] = marker
    else:
        definition["layouts"][marker] = definition["layouts"].pop("small")
    with pytest.raises(WidgetRefused) as refused:
        check_definition(definition)
    assert marker not in json.dumps(refused.value.to_dict())


def test_invisible_characters_are_refused_by_the_format_check() -> None:
    for ch in ("​", "‮", "⁦", "﻿"):
        with pytest.raises(WidgetRefused) as refused:
            check_definition(_small(title="Bu" + ch + "ild"))
        assert refused.value.code == "bad_node"


# ---- security review 12-20: envelopes ----------------------------------------------


def _sealed(k: bytes, **extra):
    fields = dict(k=k, ke=1, kind="def", rev=7, widget_id="build-status", body="{}", by="device-1",
                  agent="a", signer=device_signing.private_key())
    fields.update(extra)
    return crypto.seal_envelope(**fields)


def test_a_signature_by_another_key_or_over_other_fields_is_refused() -> None:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    k = crypto.random_key()
    mine = Ed25519PublicKey.from_public_bytes(base64.b64decode(device_signing.public_key()))
    other = Ed25519PrivateKey.generate()
    envelope = _sealed(k, signer=other)
    inner = crypto.open_envelope(k, envelope)
    assert not crypto.check_signature(mine, envelope, inner)  # signed by another device
    assert crypto.check_signature(other.public_key(), envelope, inner)
    good = _sealed(k)
    inner = crypto.open_envelope(k, good)
    assert not crypto.check_signature(mine, good, {**inner, "sig": crypto.b64url(b"\0" * 64)})
    assert not crypto.check_signature(mine, good, {**inner, "by": "device-2"})
    assert not crypto.check_signature(mine, good, {**inner, "body": "{\"x\":1}"})
    assert not crypto.check_signature(mine, good, {**inner, "sig": inner["sig"] + "="})


@pytest.mark.parametrize("change", [
    pytest.param(lambda e, k: {**e, "wid": crypto.widget_hid(k, "other")}, id="wid"),
    pytest.param(lambda e, k: {**e, "kind": "data"}, id="kind"),
    pytest.param(lambda e, k: {**e, "ke": 2}, id="ke"),
    pytest.param(lambda e, k: {**e, "nonce": crypto.b64url(b"\1" * 13)}, id="nonce length"),
    pytest.param(lambda e, k: {**e, "nonce": crypto.b64url(b"\1" * 8)}, id="short nonce"),
])
def test_a_tampered_envelope_does_not_open(change) -> None:
    k = crypto.random_key()
    with pytest.raises(Exception):
        crypto.open_envelope(k, change(_sealed(k), k))


def test_an_inner_id_that_does_not_match_wid_is_refused() -> None:
    k = crypto.random_key()
    wid = crypto.widget_hid(k, "build-status")
    inner = json.dumps({"id": "other", "body": "{}", "by": "d", "agent": "", "sig": ""}).encode()
    nonce, ct = crypto._seal(k, inner, crypto.envelope_aad(wid, 1, "def", 1))
    with pytest.raises(ValueError):
        crypto.open_envelope(k, {"wid": wid, "ke": 1, "kind": "def", "rev": 1, "nonce": nonce, "ct": ct})


@pytest.mark.parametrize("text", ["QUJD=", "QU+D", "QU/D", "QUJ", "A", "QR", "QUJD\n", "QU JD"])
def test_from_b64url_is_strict(text: str) -> None:
    with pytest.raises(ValueError):
        crypto.from_b64url(text)
    assert crypto.from_b64url(crypto.b64url(b"ABC")) == b"ABC"


# ---- security review 12-20: keys -------------------------------------------------------


async def test_an_older_keyring_epoch_is_refused() -> None:
    from dataclasses import replace

    relay = MemoryRelay()
    made = await keys.ensure(relay)
    with pytest.raises(ValueError):
        await keys.refresh(relay, replace(made, ke=2))


async def test_a_keyring_under_another_root_key_needs_the_recovery_code() -> None:
    from dataclasses import replace

    relay = MemoryRelay()
    made = await keys.ensure(relay)
    with pytest.raises(keys.NeedsRecoveryCode):
        await keys.refresh(relay, replace(made, r=crypto.random_key()))


@pytest.mark.parametrize("tamper", ["sig", "pub", "other_root"])
async def test_a_tampered_data_key_notice_is_refused(tamper: str) -> None:
    relay = MemoryRelay()
    made = await keys.ensure(relay)
    notice = dict(relay.blobs["dataKeyNotice"])
    if tamper == "sig":
        notice["sig"] = crypto.b64url(b"\0" * 64)
    elif tamper == "pub":
        notice["pub"] = crypto.data_key_public(X25519PrivateKey.generate())
    else:
        notice = crypto.data_key_notice(crypto.random_key(), 1, notice["pub"])
    relay.blobs["dataKeyNotice"] = notice
    with pytest.raises(ValueError):
        await keys.refresh(relay, made)


def test_load_refuses_a_key_of_the_wrong_length() -> None:
    from agent_team_backend.osplat import secret_files

    doc = {"ke": 1, "k": crypto.b64url(b"\1" * 16), "dataKey": crypto.b64url(b"\2" * 32)}
    secret_files.write_private(keys.keys_path(), json.dumps(doc).encode())
    assert keys.load() is None
    doc["k"] = crypto.b64url(b"\1" * 32)
    secret_files.write_private(keys.keys_path(), json.dumps(doc).encode())
    assert keys.load() is not None
    keys._reset_for_test()


async def test_a_create_that_fails_before_the_keys_are_saved_recovers_them(monkeypatch) -> None:
    relay = MemoryRelay()
    real_save = keys.save

    def broken(_keys) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(keys, "save", broken)
    with pytest.raises(OSError):
        await keys.ensure(relay)
    assert relay.blobs.get("keyring") and keys.load() is None and keys.pending_path().exists()
    monkeypatch.setattr(keys, "save", real_save)
    held = await keys.ensure(relay)
    contents = crypto.open_keyring(held.r, relay.blobs["keyring"])
    assert crypto.from_b64url(contents["K"]) == held.k
    assert not keys.pending_path().exists()


async def test_a_create_whose_answer_was_lost_recovers_the_keys() -> None:
    from agent_team_backend.agent_widgets.relay import RelayError

    relay = MemoryRelay()
    put = relay.keys_put

    async def lost(frame):
        await put(frame)
        raise RelayError("BUSY", "connection dropped")

    relay.keys_put = lost
    with pytest.raises(RelayError):
        await keys.ensure(relay)
    relay.keys_put = put
    held = await keys.ensure(relay)
    assert crypto.from_b64url(crypto.open_keyring(held.r, relay.blobs["keyring"])["K"]) == held.k


async def test_a_pending_create_that_lost_the_race_is_erased() -> None:
    relay = MemoryRelay()
    await keys.ensure(relay)
    keys._reset_for_test()
    keys._write(keys.pending_path(), keys.AccountKeys(ke=1, k=crypto.random_key(),
                                                     data_private=X25519PrivateKey.generate(),
                                                     r=crypto.random_key()))
    with pytest.raises(keys.NeedsRecoveryCode):
        await keys.ensure(relay)
    assert not keys.pending_path().exists() and keys.load() is None


@pytest.mark.parametrize("ch", ["\u200e", "\u200f", "\u00ad"])
async def test_lrm_rlm_and_soft_hyphen_pass_but_do_not_hide_a_token(ch: str) -> None:
    assert (await service.publish(_small(title="Build" + ch + " עברית"), ""))["ok"]
    check_definition(_small(data={"name": "Silben" + ch + "trennung", "pct": 0.2}))
    token = _gh_token()
    with pytest.raises(WidgetRefused) as refused:
        await service.update_data("build-status", {"name": token[:7] + ch + token[7:]}, "")
    assert refused.value.code == "secret_found"
