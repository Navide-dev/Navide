"""cert v2 (navide/widget-grant-by/v2, with xpub), the recovery put's sig,
the relay's order for a recovery put, and widget.computer.left. The vectors
are shared with the Navide-Server and the phones."""

from __future__ import annotations

import hashlib

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

from agent_team_backend import device_signing
from agent_team_backend.agent_widgets import crypto, keys, recovery, service
from agent_team_backend.agent_widgets.relay import MemoryRelay, RelayError, set_relay

DEVICE = "3f2c8a1e-5b7d-4c9a-8e21-0d4b6f9a7c35"
# Test-only keys: R, the computer's pairing key and its exchange key are fixed bytes.
R = bytes(range(32))
PAIRING = Ed25519PrivateKey.from_private_bytes(bytes(range(32, 64)))
ACCOUNT_SIGN_PUB = "Pg14omFfwrzic21j3bsZ9sgzSEf8epu3kGk03PhRn9k"
SIGNING_KEY = "Kay64UG8yvCyLhqU000LxzYeUm0L_hLIl5S8kyKWbdc"
XPUB = "eaYx7t4b-cmPEgMs3q3Q56B5OY_HhriMyEbsia-FpRo"
CERT_TEXT = f"navide/widget-grant-by/v2\n1\n{DEVICE}\n{SIGNING_KEY}\n{XPUB}"
CERT_SIG = "Qnm64ENtBUuEKaCnrPJxu0-w3j47gslkcKmnq5AC5anzwAW3M4zBDJUFW5ekvA_StpCFp-JKRyLhihLQ8Ag9Bw"

BLOB = {"salt": "c2FsdHNhbHRzYWx0c2FsdA", "params": {"alg": "argon2id", "v": 19, "m": 65536, "t": 3, "p": 4},
        "nonce": "bm9uY2Vub25jZW5v", "ct": "Y2lwaGVydGV4dA"}
DIGEST = "ed30866a722258d938a3e2251b4451a610c6d86274c46291047dda339e010fff"
BASE = "a2V5cmluZ25vbmNl"
RECOVERY_BASE = "b2xkbm9uY2Vvbm9uY2U"
PUT_SIG_NULL_BASE = "F-k5JmOn8vI591e4J-T3O6RnkZMDmSbPqFSkrvmxcd04ME9V1rKSQ8xwJMkuFXMjCz-o3FflL_huc9oFwd1KAQ"
PUT_SIG = "goS3FPd83P5lW6E5o5ACcLnckx4WI_KYU9dF78W1TB2s_qlameHWxCWfyyNYA6dpln9opq2SHHXLe4Bda2NLDQ"


@pytest.fixture(autouse=True)
def _clean():
    set_relay(None)
    keys._reset_for_test()
    service._reset_for_test()
    yield
    keys._reset_for_test()
    service._reset_for_test()
    set_relay(None)


def _raw(key) -> str:
    return crypto.b64url(key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))


# ---- the shared vectors -------------------------------------------------------------


def test_the_fixed_keys_are_these() -> None:
    assert _raw(crypto.account_signing_key(R)) == ACCOUNT_SIGN_PUB
    assert _raw(PAIRING) == SIGNING_KEY
    assert _raw(X25519PrivateKey.from_private_bytes(bytes(range(64, 96)))) == XPUB


def test_the_cert_v2_vector() -> None:
    assert crypto.cert_message(1, DEVICE, SIGNING_KEY, XPUB) == CERT_TEXT.encode("utf-8")
    assert crypto.cert_message(1, DEVICE, SIGNING_KEY, XPUB).hex() == (
        "6e61766964652f7769646765742d6772616e742d62792f76320a310a33663263386131652d356237642d346339612d38"
        "6532312d3064346236663961376333350a4b61793634554738797643794c6871553030304c787a5965556d304c5f684c"
        "496c3553386b794b576264630a65615978377434622d636d5045674d7333713351353642354f595f486872694d794562"
        "7369612d4670526f")
    cert = crypto.computer_cert(R, 1, DEVICE, SIGNING_KEY, XPUB)
    assert cert == {"deviceId": DEVICE, "signingKey": SIGNING_KEY, "xpub": XPUB, "sig": CERT_SIG}
    assert crypto.check_computer_cert(crypto.account_signing_key(R).public_key(), 1, cert, XPUB)


def test_the_recovery_put_vector() -> None:
    fields = "c2FsdHNhbHRzYWx0c2FsdA\nbm9uY2Vub25jZW5v\nY2lwaGVydGV4dA\nargon2id\n19\n65536\n3\n4"
    assert hashlib.sha256(fields.encode("utf-8")).hexdigest() == DIGEST == crypto.recovery_digest(BLOB)
    text = f"navide/widget-recovery-put/v1\n{DEVICE}\n1\n{BASE}\n{RECOVERY_BASE}\n{DIGEST}"
    assert crypto.recovery_put_message(DEVICE, 1, BASE, RECOVERY_BASE, BLOB) == text.encode("utf-8")
    assert crypto.recovery_put_message(DEVICE, 1, BASE, None, BLOB) == \
        f"navide/widget-recovery-put/v1\n{DEVICE}\n1\n{BASE}\n\n{DIGEST}".encode("utf-8")
    frame = {"ke": 1, "base": BASE, "recoveryBase": RECOVERY_BASE, "recovery": BLOB}
    crypto.check_recovery_frame(frame)
    assert crypto.sign_recovery_put(PAIRING, DEVICE, frame) == PUT_SIG
    assert crypto.sign_recovery_put(PAIRING, DEVICE, {**frame, "recoveryBase": None}) == PUT_SIG_NULL_BASE
    assert crypto.check_recovery_put(SIGNING_KEY, DEVICE, {**frame, "sig": PUT_SIG})


# ---- cert v2 only --------------------------------------------------------------------


def _v1_cert(r: bytes, ke: int, device_id: str, signing_key: str) -> dict:
    sig = crypto.account_signing_key(r).sign(f"navide/widget-grant-by/v1\n{ke}\n{device_id}\n{signing_key}".encode())
    return {"deviceId": device_id, "signingKey": signing_key, "sig": crypto.b64url(sig)}


def test_a_v1_cert_is_refused() -> None:
    pub = crypto.account_signing_key(R).public_key()
    v1 = _v1_cert(R, 1, DEVICE, SIGNING_KEY)
    assert not crypto.check_computer_cert(pub, 1, v1, XPUB)
    assert not crypto.check_computer_cert(pub, 1, {**v1, "xpub": XPUB}, XPUB)  # a v1 signature with an xpub added


def test_the_cert_xpub_must_be_the_entrys() -> None:
    pub = crypto.account_signing_key(R).public_key()
    cert = crypto.computer_cert(R, 1, DEVICE, SIGNING_KEY, XPUB)
    other = crypto.b64url(bytes(32))
    assert not crypto.check_computer_cert(pub, 1, cert, other)
    assert not crypto.check_computer_cert(pub, 1, cert, None)
    assert not crypto.check_computer_cert(pub, 1, {**cert, "xpub": other}, other)
    short = crypto.computer_cert(R, 1, DEVICE, SIGNING_KEY, "AAAA")
    assert not crypto.check_computer_cert(pub, 1, short, "AAAA")  # not 32 bytes
    assert not crypto.check_computer_cert(pub, 1, {**cert, "extra": 1}, XPUB)


async def test_the_relay_refuses_a_cert_without_xpub() -> None:
    first = MemoryRelay("computer-a")
    made = await keys.ensure(first)
    assert set(first.computer_certs[0]) == {"deviceId", "signingKey", "xpub", "sig"}
    keyring = first.blobs["keyring"]
    contents = crypto.open_keyring(made.r, keyring)
    me = keys._computer_entry(made.r, 1, "computer-a")
    v1 = {k: v for k, v in me["cert"].items() if k != "xpub"}
    with pytest.raises(RelayError) as refused:
        await first.keyring_join({"ke": 1, "base": keyring["nonce"],
                                  "keyring": crypto.seal_keyring(made.r, 1, contents), "cert": v1})
    assert refused.value.code == "BAD_REQUEST"

    fresh = MemoryRelay("computer-b")
    keys._reset_for_test()
    real = fresh.keys_put

    async def without_xpub(frame):
        return await real({**frame, "cert": {k: v for k, v in frame["cert"].items() if k != "xpub"}})

    fresh.keys_put = without_xpub
    with pytest.raises(RelayError) as refused:
        await keys.ensure(fresh)
    assert refused.value.code == "BAD_REQUEST" and "keyring" not in fresh.blobs


# ---- a recovery put, in the Navide-Server's order ------------------------------------


def _cas(relay: MemoryRelay, r: bytes) -> dict:
    keyring, held = relay.blobs["keyring"], relay.blobs.get("recovery")
    return {"ke": keyring["ke"], "base": keyring["nonce"], "recoveryBase": held["nonce"] if held else None,
            "recovery": recovery.wrap_recovery(r, recovery.new_recovery_code())}


def _signed(relay: MemoryRelay, frame: dict) -> dict:
    return {**frame, "sig": crypto.sign_recovery_put(device_signing.private_key(), relay.device_id(), frame)}


async def test_an_unsigned_recovery_put_is_refused_after_not_found_and_before_the_signature() -> None:
    relay = MemoryRelay()
    made = await keys.ensure(relay)
    frame = _cas(relay, made.r)
    relay.rotating = True  # unsigned comes before ROTATING
    with pytest.raises(RelayError) as refused:
        await relay.keys_put(frame)
    assert refused.value.code == "BAD_REQUEST" and refused.value.details == {"reason": "unsigned"}
    relay.computer_certs = []  # and before no_cert
    with pytest.raises(RelayError) as refused:
        await relay.keys_put(frame)
    assert refused.value.details == {"reason": "unsigned"}
    with pytest.raises(RelayError) as refused:
        await MemoryRelay().keys_put(frame)  # NOT_FOUND first
    assert refused.value.code == "NOT_FOUND"
    with pytest.raises(RelayError) as refused:
        await relay.keys_put({**frame, "base": "e+A"})  # a malformed field before that
    assert refused.value.code == "BAD_REQUEST" and refused.value.details == {}


async def test_the_same_blob_again_is_a_success_before_ke_and_base() -> None:
    relay = MemoryRelay()
    made = await keys.ensure(relay)
    frame = _cas(relay, made.r)
    answer = await relay.keys_put(_signed(relay, frame))
    assert answer == {"ke": 1, "recoveryNonce": frame["recovery"]["nonce"]}
    moved = {**frame, "ke": 7, "base": "ZWxzZXdoZXJl", "recoveryBase": "ZWxzZXdoZXJl"}
    assert await relay.keys_put(_signed(relay, moved)) == answer


async def test_another_epoch_is_stale_key_with_the_notice() -> None:
    relay = MemoryRelay()
    made = await keys.ensure(relay)
    frame = {**_cas(relay, made.r), "ke": 2}
    with pytest.raises(RelayError) as refused:
        await relay.keys_put(_signed(relay, frame))
    assert refused.value.code == "STALE_KEY"
    assert refused.value.details == {"ke": 1, "notice": relay.blobs["dataKeyNotice"]}


async def test_every_put_keys_sends_is_signed() -> None:
    relay = MemoryRelay()
    await keys.ensure(relay)
    code = await keys.replace_recovery(relay)
    assert recovery.open_recovery(relay.blobs["recovery"], code) is not None


# ---- widget.computer.left -----------------------------------------------------------


async def test_another_computer_leaving_reads_the_keys_again(monkeypatch: pytest.MonkeyPatch) -> None:
    relay = MemoryRelay("computer-a")
    await keys.ensure(relay)
    set_relay(relay)
    other = keys._computer_entry(keys.load().r, 1, "computer-b")
    relay.computer_certs.append(other["cert"])
    reads: list = []
    real = relay.keys_get

    async def counted():
        reads.append(True)
        return await real()

    relay.keys_get = counted
    event = relay.computer_left("computer-b")
    assert event == {"type": "widget.computer.left", "deviceId": "computer-b", "reason": "signed-out"}
    assert [c["deviceId"] for c in relay.computer_certs] == ["computer-a"] and "computer-b" in relay.revoked
    await keys.on_computer_left(event["deviceId"], reason=event["reason"])
    assert len(reads) == 1 and keys.load() is not None


async def test_its_own_leaving_and_no_relay_do_nothing() -> None:
    await keys.on_computer_left("computer-a")  # no relay
    relay = MemoryRelay("computer-a")
    await keys.ensure(relay)
    set_relay(relay)
    reads: list = []
    real = relay.keys_get

    async def counted():
        reads.append(True)
        return await real()

    relay.keys_get = counted
    await keys.on_computer_left("computer-a", reason="signed-out")
    assert reads == []


async def test_a_relay_that_cannot_answer_is_only_logged(caplog) -> None:
    relay = MemoryRelay("computer-a")
    await keys.ensure(relay)
    set_relay(relay)

    async def down():
        raise RelayError("TIMEOUT")

    relay.keys_get = down
    await keys.on_computer_left("computer-b", reason="signed-out")
    assert "computer left" in caplog.text
