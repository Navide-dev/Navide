"""mobile_e2e against the shared vectors (apps/docs/mobile/vectors/mobile-e2e-v1.json).

The vectors are read the way the phones read them: every key comes from the
file's own hex, not from the generator's constants, so a desktop that drifted
from the file fails here exactly as a phone would.
"""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from agent_team_backend import mobile_e2e as e2e
from agent_team_backend import mobile_pairing

ROOT = Path(__file__).resolve().parents[2]
VECTORS = ROOT / "apps" / "docs" / "mobile" / "vectors" / "mobile-e2e-v1.json"
DATA = json.loads(VECTORS.read_text(encoding="utf-8"))
KEYS = DATA["keys"]
MIN = 60 * 1000
HOUR = 60 * MIN

ID_FIELD = {"prompt": "promptId", "reply": "replyId", "dispatch": "msgKey", "answer": "promptId"}
AT_FIELD = {"prompt": "at", "reply": "at", "dispatch": "sentAt", "answer": "sentAt"}
EXTRA_FIELD = {"prompt": "kind", "reply": "inReplyTo", "dispatch": "mode"}


def _generator():
    spec = importlib.util.spec_from_file_location(
        "gen_mobile_e2e_vectors", ROOT / "backend" / "scripts" / "gen_mobile_e2e_vectors.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _pub(name: str) -> bytes:
    return e2e.strict_b64url(KEYS[name])


def _enc_priv(who: str) -> bytes:
    return bytes.fromhex(KEYS[f"{who}EncPrivHex"])


def _sign_seed(who: str) -> bytes:
    return bytes.fromhex(KEYS[f"{who}SignSeedHex"])


def _header(kind: str, frame: dict[str, Any], stored: dict[str, Any] | None) -> e2e.Header:
    source = stored if kind == "answer" else frame
    return e2e.Header(
        kind=kind,
        device_id=frame["deviceId"],
        phone_id=frame["phoneId"],
        msg_id=frame[ID_FIELD[kind]],
        workspace=(source or {}).get("workspace", ""),
        pane_name=(source or {}).get("paneName", ""),
        at=frame[AT_FIELD[kind]],
        extra="" if kind == "answer" else frame.get(EXTRA_FIELD[kind], ""),
    )


def _receive(kind: str, frame: dict[str, Any], recipient: str, state: dict[str, Any]) -> str:
    reason = e2e.downgrade_reason(kind, frame, bool(state.get("pinned", True)))
    if reason:
        return reason
    now = state.get("now", DATA["conventions"]["now"])
    if e2e.DIRECTION[kind] == e2e.D2P:
        keys = {KEYS[f"{recipient}EncKid"]: _enc_priv(recipient)}
        signer = _pub("desktopSignPub")
    else:
        keys = {KEYS["desktopEncKid"]: _enc_priv("desktop")}
        published = state.get("currentKeyPublishedAt")
        if published is not None and now - published <= 24 * HOUR:
            keys[KEYS["desktopPrevEncKid"]] = _enc_priv("desktopPrev")
        signer = _pub("phoneSignPub")
    stored = state.get("prompt") if kind == "answer" else None
    opened = e2e.open_sealed(_header(kind, frame, stored), frame["e2e"], keys, signer, frame.get("sig"))
    if opened.reason != e2e.OK:
        return opened.reason
    at = frame[AT_FIELD[kind]]
    if e2e.too_far_ahead(at, now):
        return e2e.BAD_SIGNATURE
    if kind in ("dispatch", "answer") and abs(now - at) > 5 * MIN:
        return "stale"
    if kind == "reply" and now - at > 24 * HOUR:
        return "stale"
    if kind in ("reply", "dispatch"):
        seen = state.setdefault("seen", [])
        if frame[ID_FIELD[kind]] in seen:
            return "replay"
        seen.append(frame[ID_FIELD[kind]])
    if kind == "answer":
        answered = state.setdefault("answered", [])
        if frame["promptId"] in answered:
            return "gone"
        if opened.inner.get("promptDigest") != mobile_pairing.prompt_digest(stored):
            return "changed"
        answered.append(frame["promptId"])
    return e2e.OK


def _inner(case: dict[str, Any]) -> str:
    if "innerUtf8" in case:
        return case["innerUtf8"]
    gen = case["innerGen"]
    return gen["prefix"] + gen["repeat"] * gen["count"] + gen["suffix"]


SEALED = [c for c in DATA["cases"] if "ephPrivHex" in c]
OPENED = [c for c in DATA["cases"] if "receive" in c]


def test_the_file_is_what_the_generator_writes():
    assert VECTORS.read_text(encoding="utf-8") == _generator().render()


def test_keys_match_their_seed_labels():
    prefix = KEYS["labelPrefix"]
    for name in ("desktopSign", "phoneSign", "otherSign"):
        raw = hashlib.sha256((prefix + KEYS[f"{name}SeedLabel"]).encode()).digest()
        assert raw.hex() == KEYS[f"{name}SeedHex"]
        public = Ed25519PrivateKey.from_private_bytes(raw).public_key().public_bytes_raw()
        assert e2e.b64url(public) == KEYS[f"{name}Pub"]
    for name in ("desktop", "desktopPrev", "phone", "phone2"):
        raw = bytearray(hashlib.sha256((prefix + KEYS[f"{name}EncSeedLabel"]).encode()).digest())
        raw[0] &= 248
        raw[31] = (raw[31] & 127) | 64
        assert bytes(raw).hex() == KEYS[f"{name}EncPrivHex"]
        assert e2e.b64url(e2e.x25519_public(bytes(raw))) == KEYS[f"{name}EncPub"]
        assert e2e.kid(_pub(f"{name}EncPub")) == KEYS[f"{name}EncKid"]


@pytest.mark.parametrize("case", [c for c in DATA["cases"] if c["kind"] == "kid"], ids=lambda c: c["name"])
def test_kid(case):
    assert e2e.kid(e2e.strict_b64url(case["input"]["encKey"])) == case["expect"]["kid"]


@pytest.mark.parametrize("case", SEALED, ids=lambda c: c["name"])
def test_seal_matches_byte_for_byte(case):
    kind = case["kind"]
    signer = Ed25519PrivateKey.from_private_bytes(
        _sign_seed("desktop" if case["direction"] == "d2p" else "phone")
    ).sign
    stored = case.get("state", {}).get("prompt")
    sealed = e2e.seal(
        _header(kind, case["frame"], stored), _inner(case), _pub(f"{case['recipient']}EncPub"), signer,
        eph_private=bytes.fromhex(case["ephPrivHex"]), nonce=e2e.strict_b64url(case["nonceB64u"]),
    )
    expect = case["expect"]
    for field in ("aadUtf8", "info", "saltHex", "sharedHex", "keyHex", "sigMessageUtf8"):
        assert sealed.trace[field] == expect[field], field
    assert (sealed.e2e.get("sig") or sealed.sig) == expect["sig"]
    if "ct" in expect:
        assert sealed.e2e == expect["e2e"]
    else:
        assert hashlib.sha256(sealed.e2e["ct"].encode()).hexdigest() == expect["ctSha256"]


@pytest.mark.parametrize("case", OPENED, ids=lambda c: f"{c['spec']}-{c['name']}")
def test_open_outcome(case):
    assert _receive(case["kind"], case["receive"], case["recipient"], copy.deepcopy(case["state"])) == case["open"]


def test_resend_after_a_forged_stale_key_runs_once():
    case = next(c for c in DATA["cases"] if c["spec"] == 28)
    state = copy.deepcopy(case["state"])
    got = [_receive("dispatch", step["receive"], "desktop", state) for step in case["steps"]]
    assert got == case["open"] == ["ok", "replay", "replay"]


@pytest.mark.parametrize("case", [c for c in DATA["cases"] if c["kind"] == "encKeyReg"], ids=lambda c: c["name"])
def test_phone_enc_key_registration(case):
    got = e2e.check_phone_enc_key(
        case["deviceId"], case["phoneId"], _pub("phoneSignPub"), case["hello"], case["state"]["current"]
    )
    assert got == case["open"]
    assert e2e.phone_enc_key_message(
        case["deviceId"], case["phoneId"], case["hello"]["encKey"], case["hello"]["encKeyAt"]
    ).decode() != "" and case["sigMessageUtf8"].startswith("navide/mobile-e2e/v1/enc-key/phone\n")


@pytest.mark.parametrize("case", [c for c in DATA["cases"] if c["kind"] == "desktopEncKey"], ids=lambda c: c["name"])
def test_desktop_enc_key_publication(case):
    got = e2e.check_desktop_enc_key(case["deviceId"], _pub("desktopSignPub"), case["publish"], case["state"]["current"])
    assert got == case["open"]


def test_pinned_hello_without_e2e_keeps_the_key():
    case = next(c for c in DATA["cases"] if c["kind"] == "pinState")
    current = case["state"]["current"]
    assert e2e.check_phone_enc_key(KEYS["deviceId"], KEYS["phoneId"], _pub("phoneSignPub"), {}, current) == "rejected_key"
    assert case["expect"]["state"] == current


def test_every_spec_case_is_present():
    # 1-38 from the spec table; 40-42 the cases settled after review (2026-12-21).
    assert {c["spec"] for c in DATA["cases"]} == set(range(1, 39)) | {40, 41, 42, 43}
    assert not [c["name"] for c in DATA["cases"] if c.get("pending")]
    assert DATA["serverChecks"]


# ---- unit checks beyond the vectors ------------------------------------------


def test_strict_b64url():
    assert e2e.strict_b64url("AAAA") == b"\0\0\0"
    assert e2e.strict_b64url("AAA=") is None
    assert e2e.strict_b64url("AAB") is None  # stray bits
    assert e2e.strict_b64url("AA+A") is None
    assert e2e.strict_b64url("A") is None
    assert e2e.strict_b64url("") is None
    assert e2e.strict_b64url("AAAA", 4) is None


def test_small_order_blocklist_ignores_the_top_bit():
    zero = bytes(32)
    assert e2e.is_small_order(zero)
    assert e2e.is_small_order(zero[:31] + b"\x80")
    assert not e2e.is_small_order(_pub("phoneEncPub"))
    assert e2e.strict_enc_key(e2e.b64url(zero)) is None


@pytest.mark.parametrize(
    ("current", "key", "at", "want"),
    [
        (None, "K", 5, "ok"),
        ({"encKey": "K", "encKeyAt": 5}, "K", 5, "same"),
        ({"encKey": "K", "encKeyAt": 5}, "K", 6, "rejected_key"),
        ({"encKey": "K", "encKeyAt": 5}, "J", 6, "ok"),
        ({"encKey": "K", "encKeyAt": 5}, "J", 5, "rejected_key"),
        ({"encKey": "K", "encKeyAt": 5}, "J", 4, "rejected_key"),
    ],
)
def test_enc_key_change(current, key, at, want):
    assert e2e.enc_key_change(current, key, at) == want


def test_seal_refuses_an_inner_over_the_cap():
    header = e2e.Header("answer", "d", "p", "prm", "w", "n", 1, "")
    sign = Ed25519PrivateKey.generate().sign
    e2e.seal(header, "x" * e2e.INNER_MAX["answer"], _pub("desktopEncPub"), sign)
    with pytest.raises(e2e.TooLarge):
        e2e.seal(header, "x" * (e2e.INNER_MAX["answer"] + 1), _pub("desktopEncPub"), sign)


def test_ct_limits_match_the_spec():
    assert {k: e2e.ct_chars_max(k) for k in e2e.INNER_MAX} == {
        "prompt": 32790, "reply": 87744, "dispatch": 87744, "answer": 12310,
        **dict.fromkeys(e2e.SETTINGS_KINDS, 15040), "settings.catalog": 259435,
    }


def test_ten_full_prompts_and_a_plain_copy_stay_under_900_kib():
    sign = Ed25519PrivateKey.generate().sign
    inner = "x" * e2e.INNER_MAX["prompt"]
    header = e2e.Header("prompt", "d", "p", "prm", "w", "n", 1, "permission")
    table = {f"phone-{i}": e2e.seal(header, inner, _pub("phoneEncPub"), sign).e2e for i in range(10)}
    publish = {"promptId": "prm", "workspace": "w", "paneName": "n", "kind": "permission", "at": 1,
               "e2e": table, "plain": {"title": "t" * 200, "body": "b" * 24000}, "plainFor": ["old"]}
    assert len(json.dumps(publish).encode()) < 900 * 1024


def test_each_seal_uses_a_fresh_one_time_key_and_nonce():
    header = e2e.Header("reply", "d", "p", "r", "w", "n", 1, "")
    sign = Ed25519PrivateKey.generate().sign
    one = e2e.seal(header, "{}", _pub("phoneEncPub"), sign).e2e
    two = e2e.seal(header, "{}", _pub("phoneEncPub"), sign).e2e
    assert one["epk"] != two["epk"] and one["nonce"] != two["nonce"]


def _pair_case(kind: str) -> dict[str, Any]:
    return next(c for c in DATA["cases"] if c["kind"] == kind)


def test_pair_proof_v1_and_v2():
    case = _pair_case("pairProof")
    i = case["inputs"]
    assert mobile_pairing.code_proof(i["code"], i["phoneKey"], i["phoneNonce"]) == case["expect"]["proofV1"]
    assert mobile_pairing.code_proof_v2(i["code"], i["phoneKey"], i["phoneNonce"], i["encKey"]) == case["expect"]["proofV2"]
    for t in case["tampered"]:
        assert t["sent"] != t["recomputed"] and t["result"] == "bad_proof"
    swapped = next(t for t in case["tampered"] if t["name"] == "enc-key-swapped")
    assert mobile_pairing.code_proof_v2(i["code"], i["phoneKey"], i["phoneNonce"], swapped["encKey"]) == swapped["recomputed"]


def test_pair_digits_v2():
    case = _pair_case("pairDigits")
    i = case["inputs"]
    raw = {k: e2e.strict_b64url(i[k]) for k in ("desktopKey", "phoneKey", "encKey")}
    assert mobile_pairing.pairing_code(raw["desktopKey"], raw["phoneKey"], i["desktopNonce"], i["phoneNonce"]) == (
        case["expect"]["digitsV1"])
    assert mobile_pairing.pairing_code_v2(raw["desktopKey"], raw["phoneKey"], raw["encKey"], i["desktopNonce"],
                                          i["phoneNonce"]) == case["expect"]["digitsV2"]
    assert case["expect"]["digitsV2EncKeySwapped"] != case["expect"]["digitsV2"]


def test_approval_v3():
    case = _pair_case("approvalV3")
    i = case["inputs"]
    message = mobile_pairing.approval_message_v3(
        i["deviceId"], i["phoneKey"], i["phoneNonce"], i["phoneId"], i["expiresAt"], i["encKey"], i["encKeyAt"],
        i["desktopEncKey"], i["desktopEncKeyAt"])
    assert message.decode() == case["expect"]["messageUtf8"] and len(message.decode().split("\n")) == 10
    desktop = _pub("desktopSignPub")
    assert e2e.verify_strict(desktop, case["expect"]["sig"], message)
    v2 = next(t for t in case["tampered"] if t["name"] == "v2-approval-after-e2e-qr")
    assert v2["messageUtf8"].startswith("navide/mobile-approval/v2\n") and v2["result"] == "abort"
