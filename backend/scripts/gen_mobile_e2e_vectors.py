"""Generate apps/docs/mobile/vectors/mobile-e2e-v1.json (plan 0-2-59_56ea32, section 7).

The vectors the desktop, Android, iOS and the server run byte for byte. Every
key, one-time key and nonce is derived from a fixed label (SHA-256 of
"navide/mobile-e2e/v1/test-vector/<label>"), so the output is deterministic:
these are public test values, never real keys. The file states each label so
anyone can re-derive them.

Each case's expected outcome is written down here by hand (``want``) and
checked against the reference receiver below while generating, so a vector
that disagrees with the spec fails to generate instead of being shipped.

Usage::

    uv --project backend run python backend/scripts/gen_mobile_e2e_vectors.py          # write
    uv --project backend run python backend/scripts/gen_mobile_e2e_vectors.py --check  # compare
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from agent_team_backend import mobile_e2e as e2e
from agent_team_backend import mobile_pairing

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "apps" / "docs" / "mobile" / "vectors" / "mobile-e2e-v1.json"

LABEL_PREFIX = "navide/mobile-e2e/v1/test-vector/"
NOW = 1766300000000
MIN = 60 * 1000
HOUR = 60 * MIN
DEVICE_ID = "desktop-test-1"
PHONE_ID = "phone-test-1"
PHONE2_ID = "phone-test-2"


# ---- deterministic test keys ---------------------------------------------------


def seed(label: str) -> bytes:
    return hashlib.sha256((LABEL_PREFIX + label).encode("utf-8")).digest()


def x25519_seed(label: str) -> bytes:
    """Pre-clamped, so every library reads the same scalar from the hex."""
    raw = bytearray(seed(label))
    raw[0] &= 248
    raw[31] &= 127
    raw[31] |= 64
    return bytes(raw)


def ed_public(private_seed: bytes) -> bytes:
    return Ed25519PrivateKey.from_private_bytes(private_seed).public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)


def signer(private_seed: bytes):
    key = Ed25519PrivateKey.from_private_bytes(private_seed)
    return key.sign


DESKTOP_SIGN = seed("desktop-sign")
PHONE_SIGN = seed("phone-sign")
OTHER_SIGN = seed("other-sign")
DESKTOP_ENC = x25519_seed("desktop-enc")
DESKTOP_PREV_ENC = x25519_seed("desktop-prev-enc")
PHONE_ENC = x25519_seed("phone-enc")
PHONE2_ENC = x25519_seed("phone2-enc")

PUB = {
    "desktop": e2e.x25519_public(DESKTOP_ENC),
    "desktopPrev": e2e.x25519_public(DESKTOP_PREV_ENC),
    "phone": e2e.x25519_public(PHONE_ENC),
    "phone2": e2e.x25519_public(PHONE2_ENC),
}
PRIV = {"desktop": DESKTOP_ENC, "desktopPrev": DESKTOP_PREV_ENC, "phone": PHONE_ENC, "phone2": PHONE2_ENC}
KID = {name: e2e.kid(pub) for name, pub in PUB.items()}
SMALL_ORDER_POINT = bytes.fromhex("e0eb7a7c3b41b8ae1656e3faf19fc46ada098deb9c32b1fd866205165f49b800")


def b64(raw: bytes) -> str:
    return e2e.b64url(raw)


def keys_block() -> dict[str, Any]:
    return {
        "labelPrefix": LABEL_PREFIX,
        "derivation": "seed = SHA-256(labelPrefix + seedLabel); X25519 seeds are then clamped "
                      "(byte0 &= 248, byte31 &= 127, byte31 |= 64)",
        "desktopSignSeedLabel": "desktop-sign",
        "desktopSignSeedHex": DESKTOP_SIGN.hex(),
        "desktopSignPub": b64(ed_public(DESKTOP_SIGN)),
        "desktopEncSeedLabel": "desktop-enc",
        "desktopEncPrivHex": DESKTOP_ENC.hex(),
        "desktopEncPub": b64(PUB["desktop"]),
        "desktopEncKid": KID["desktop"],
        "desktopPrevEncSeedLabel": "desktop-prev-enc",
        "desktopPrevEncPrivHex": DESKTOP_PREV_ENC.hex(),
        "desktopPrevEncPub": b64(PUB["desktopPrev"]),
        "desktopPrevEncKid": KID["desktopPrev"],
        "phoneSignSeedLabel": "phone-sign",
        "phoneSignSeedHex": PHONE_SIGN.hex(),
        "phoneSignPub": b64(ed_public(PHONE_SIGN)),
        "phoneEncSeedLabel": "phone-enc",
        "phoneEncPrivHex": PHONE_ENC.hex(),
        "phoneEncPub": b64(PUB["phone"]),
        "phoneEncKid": KID["phone"],
        "phone2EncSeedLabel": "phone2-enc",
        "phone2EncPrivHex": PHONE2_ENC.hex(),
        "phone2EncPub": b64(PUB["phone2"]),
        "phone2EncKid": KID["phone2"],
        "otherSignSeedLabel": "other-sign",
        "otherSignSeedHex": OTHER_SIGN.hex(),
        "otherSignPub": b64(ed_public(OTHER_SIGN)),
        "deviceId": DEVICE_ID,
        "phoneId": PHONE_ID,
        "phone2Id": PHONE2_ID,
        "pairCode": b64(seed("pair-code")[:16]),
        "desktopNonce": b64(seed("desktop-nonce")[:16]),
        "phoneNonce": b64(seed("phone-nonce")[:16]),
    }


# ---- frames ----------------------------------------------------------------------

ID_FIELD = {"prompt": "promptId", "reply": "replyId", "dispatch": "msgKey", "answer": "promptId"}
AT_FIELD = {"prompt": "at", "reply": "at", "dispatch": "sentAt", "answer": "sentAt"}
EXTRA_FIELD = {"prompt": "kind", "reply": "inReplyTo", "dispatch": "mode"}
TYPE = {"prompt": "mobile.prompt", "reply": "mobile.reply", "dispatch": "mobile.dispatch",
        "answer": "mobile.prompt.answer"}

STORED_PROMPT = {
    "promptId": "prm-answer-1",
    "workspace": "Agent-Team",
    "paneName": "開發",
    "title": "Allow this edit?",
    "body": "src/app.ts",
    "options": [{"id": "1", "label": "Yes"}, {"id": "2", "label": "No"}],
    "allowText": True,
    "multiSelect": True,
    "allowKeys": True,
}


def header_of(kind: str, frame: dict[str, Any], stored: dict[str, Any] | None = None) -> e2e.Header:
    """The header a recipient builds (2.3): from the frame, except an answer's
    workspace and pane name, which come from the computer's stored prompt."""
    source = stored if kind == "answer" else frame
    return e2e.Header(
        kind=kind,
        device_id=frame["deviceId"],
        phone_id=frame["phoneId"],
        msg_id=frame[ID_FIELD[kind]],
        workspace=(source or {}).get("workspace", ""),
        pane_name=(source or {}).get("paneName", ""),
        at=frame[AT_FIELD[kind]],
        extra=frame.get(EXTRA_FIELD.get(kind, ""), "") if kind != "answer" else "",
    )


def frame_of(kind: str, **over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {"type": TYPE[kind], "deviceId": DEVICE_ID, "phoneId": PHONE_ID}
    if kind == "prompt":
        base.update(promptId="prm-1", workspace="Agent-Team", paneName="開發", kind="permission", at=NOW - 1000)
    elif kind == "reply":
        base.update(replyId="rep-1", workspace="Agent-Team", paneName="開發", inReplyTo="msg-1", at=NOW - 1000)
    elif kind == "dispatch":
        base.update(msgKey="msg-1", workspace="Agent-Team", paneName="開發", mode="queue", sentAt=NOW - 1000)
    else:
        base.update(promptId=STORED_PROMPT["promptId"], sentAt=NOW - 1000)
    base.update(over)
    return base


def inner_text(obj: dict[str, Any]) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


PROMPT_INNER = inner_text({
    "title": "Allow this edit?",
    "body": "Edit src/app.tsx",
    "options": [{"id": "1", "label": "Yes"}, {"id": "2", "label": "No"}],
    "allowText": False, "multiSelect": False, "allowKeys": False,
})


def seal_case(name: str, kind: str, frame: dict[str, Any], inner: str, recipient: str,
              stored: dict[str, Any] | None = None, sign_seed: bytes | None = None) -> tuple[dict[str, Any], e2e.Sealed]:
    direction = e2e.DIRECTION[kind]
    sign_seed = sign_seed or (DESKTOP_SIGN if direction == e2e.D2P else PHONE_SIGN)
    eph = x25519_seed(f"eph/{name}")
    nonce = seed(f"nonce/{name}")[:12]
    sealed = e2e.seal(header_of(kind, frame, stored), inner, PUB[recipient], signer(sign_seed),
                      eph_private=eph, nonce=nonce)
    expect = dict(sealed.trace)
    expect["ct"] = sealed.e2e["ct"]
    expect["sig"] = sealed.e2e.get("sig") or sealed.sig
    expect["e2e"] = sealed.e2e
    case = {
        "kind": kind, "direction": direction, "recipient": recipient, "frame": frame,
        "ephSeedLabel": f"eph/{name}", "ephPrivHex": eph.hex(),
        "nonceSeedLabel": f"nonce/{name}", "nonceB64u": b64(nonce), "expect": expect,
    }
    if len(inner) < 4096:
        case["innerUtf8"] = inner
    return case, sealed


def received(frame: dict[str, Any], sealed_e2e: dict[str, Any], sig: str = "") -> dict[str, Any]:
    out = dict(frame)
    out["e2e"] = sealed_e2e
    if sig:
        out["sig"] = sig
    return out


def manual_seal(kind: str, frame: dict[str, Any], inner: str, recipient: str, name: str, *,
                seal_dir: str | None = None, seal_kind: str | None = None, info_override: bytes | None = None,
                ct_aad: str | None = None, epk_override: bytes | None = None,
                ct_override: bytes | None = None, sign_seed: bytes | None = None,
                stored: dict[str, Any] | None = None) -> dict[str, Any]:
    """A deliberately wrong seal for the negative cases. Returns the frame as
    received (``e2e`` included, top-level ``sig`` for p2d)."""
    direction = seal_dir or e2e.DIRECTION[kind]
    header = header_of(kind, frame, stored)
    rkid = KID[recipient]
    aad_text = e2e.aad(header, rkid, direction)
    eph = x25519_seed(f"eph/{name}")
    nonce = seed(f"nonce/{name}")[:12]
    if epk_override is not None:
        epk = epk_override
        ct = ct_override if ct_override is not None else seed(f"ct/{name}")[:24]
    else:
        epk = e2e.x25519_public(eph)
        shared = e2e._exchange(eph, PUB[recipient])  # noqa: SLF001 - the generator is the reference
        key_info = info_override or e2e.info(direction, seal_kind or kind)
        key = e2e.derive_key(shared, epk, PUB[recipient], key_info)
        ct = AESGCM(key).encrypt(nonce, inner.encode("utf-8"), (ct_aad or aad_text).encode("utf-8"))
    sign_with = sign_seed or (DESKTOP_SIGN if e2e.DIRECTION[kind] == e2e.D2P else PHONE_SIGN)
    sig = b64(signer(sign_with)(e2e.sig_message(direction, aad_text, b64(epk), b64(nonce), ct)))
    sealed = {"v": 1, "kid": rkid, "epk": b64(epk), "nonce": b64(nonce), "ct": b64(ct)}
    if e2e.DIRECTION[kind] == e2e.D2P:
        sealed["sig"] = sig
        return received(frame, sealed)
    return received(frame, sealed, sig)


# ---- the reference receiver ----------------------------------------------------


def receive(kind: str, frame: dict[str, Any], recipient: str, state: dict[str, Any]) -> str:
    """What a recipient decides, in the order the spec fixes: downgrade, format
    and kid and signature and seal (mobile_e2e.open_sealed), then the clock,
    then replay, then (answer) the prompt digest."""
    pinned = bool(state.get("pinned", True))
    reason = e2e.downgrade_reason(kind, frame, pinned)
    if reason:
        return reason
    if "e2e" not in frame:
        return "plaintext"  # the old-peer path; not a vector outcome
    now = state.get("now", NOW)
    direction = e2e.DIRECTION[kind]
    if direction == e2e.D2P:
        keys = {KID[recipient]: PRIV[recipient]}
        signer_pub = ed_public(DESKTOP_SIGN)
    else:
        keys = {KID["desktop"]: PRIV["desktop"]}
        prev_published = state.get("currentKeyPublishedAt")
        if prev_published is not None and now - prev_published <= 24 * HOUR:
            keys[KID["desktopPrev"]] = PRIV["desktopPrev"]
        signer_pub = ed_public(PHONE_SIGN)
    stored = state.get("prompt") if kind == "answer" else None
    try:
        header = header_of(kind, frame, stored)
    except KeyError:
        return e2e.BAD_SIGNATURE
    opened = e2e.open_sealed(header, frame["e2e"], keys, signer_pub, frame.get("sig"))
    if opened.reason != e2e.OK:
        return opened.reason
    at = header.at
    if e2e.too_far_ahead(at, now):
        return e2e.BAD_SIGNATURE
    if kind in ("dispatch", "answer") and abs(now - at) > 5 * MIN:
        return "stale"
    if kind == "reply" and now - at > 24 * HOUR:
        return "stale"
    seen = state.setdefault("seen", [])
    if kind in ("reply", "dispatch"):
        if header.msg_id in seen:
            return "replay"
        seen.append(header.msg_id)
    if kind == "answer":
        answered = state.setdefault("answered", [])
        if header.msg_id in answered:
            return "gone"
        if opened.inner.get("promptDigest") != mobile_pairing.prompt_digest(stored):
            return "changed"
        answered.append(header.msg_id)
    return e2e.OK


# ---- base64url tampering -------------------------------------------------------


def padded(text: str) -> str:
    return text + "="


def stray_bits(text: str) -> str:
    """The same bytes with a non-zero spare bit in the last character."""
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
    spare = {2: 4, 3: 2}[len(text) % 4]  # bits left over in the final character
    assert spare > 0
    value = alphabet.index(text[-1]) | 1
    out = text[:-1] + alphabet[value]
    assert out != text
    return out


def flip_bit(text: str) -> str:
    raw = bytearray(e2e.strict_b64url(text))
    raw[len(raw) // 2] ^= 0x01
    return b64(bytes(raw))


def non_canonical_s(sig: str) -> str:
    raw = e2e.strict_b64url(sig)
    s = int.from_bytes(raw[32:], "little") + (2**252 + 27742317777372353535851937790883648493)
    return b64(raw[:32] + s.to_bytes(32, "little"))


# ---- the cases -------------------------------------------------------------------


def build() -> dict[str, Any]:
    cases: list[dict[str, Any]] = []

    def add(spec: int, name: str, case: dict[str, Any], want: Any) -> None:
        entry = {"spec": spec, "name": name}
        entry.update(case)
        entry["open"] = want
        cases.append(entry)

    def check(kind: str, frame: dict[str, Any], recipient: str, state: dict[str, Any], want: str) -> None:
        got = receive(kind, frame, recipient, json.loads(json.dumps(state)))
        if got != want:
            raise SystemExit(f"vector disagrees with the spec: want {want}, got {got} for {kind} {frame.get('type')}")

    def neg(spec: int, name: str, kind: str, recv: dict[str, Any], want: str, recipient: str,
            state: dict[str, Any] | None = None, note: str = "") -> None:
        state = state if state is not None else {"pinned": True, "now": NOW}
        check(kind, recv, recipient, state, want)
        case = {"kind": kind, "direction": e2e.DIRECTION[kind], "recipient": recipient,
                "receive": recv, "state": state}
        if note:
            case["note"] = note
        add(spec, name, case, want)

    def pos(spec: int, name: str, kind: str, frame: dict[str, Any], inner: str, recipient: str,
            state: dict[str, Any] | None = None, stored: dict[str, Any] | None = None) -> tuple[dict, e2e.Sealed]:
        case, sealed = seal_case(name, kind, frame, inner, recipient, stored)
        recv = received(frame, sealed.e2e, sealed.sig)
        st = state if state is not None else {"pinned": True, "now": NOW}
        if stored is not None:
            st = dict(st, prompt=stored)
        check(kind, recv, recipient, st, "ok")
        case["receive"] = recv
        case["state"] = st
        add(spec, name, case, "ok")
        return frame, sealed

    # 1 kid
    for who in ("desktop", "phone", "phone2"):
        add(1, f"kid-{who}", {"kind": "kid", "input": {"encKey": b64(PUB[who])}, "expect": {"kid": KID[who]}}, "ok")

    # 2 prompt basic
    p_frame, p_sealed = pos(2, "prompt-basic", "prompt", frame_of("prompt"), PROMPT_INNER, "phone")

    # 3 prompt with CJK, emoji, combining marks
    pos(3, "prompt-unicode", "prompt", frame_of("prompt", promptId="prm-3"), inner_text({
        "title": "要允許這個修改嗎？編集を許可しますか？🚀", "body": "é café 👩‍💻 第二行\n第三行",
        "options": [{"id": "1", "label": "是／はい ✅"}, {"id": "2", "label": "否／いいえ ❌"}],
        "allowText": True, "multiSelect": False, "allowKeys": False,
    }), "phone")

    # 3 a prompt with a card and moreOptions (settled 12-21 16:20 (a)): they
    # are content and travel inside the inner only, never beside it
    pos(3, "prompt-card", "prompt", frame_of("prompt", promptId="prm-3c"), inner_text({
        "title": "Allow this command?", "body": "rm -r build", "options": [{"id": "1", "label": "Allow"},
                                                                        {"id": "2", "label": "Reject"}],
        "allowText": False, "multiSelect": False, "allowKeys": False,
        "card": {"title": "Delete a folder", "reason": "Clean the build output", "destination": "build/",
                 "notes": ["3 files"], "allowLabel": "Delete", "rejectLabel": "Keep", "subject": "build",
                 "warning": "This cannot be undone", "destructive": True},
        "moreOptions": [{"id": "3", "label": "Always allow in this folder"}],
    }), "phone")

    # 4 workspace / paneName with newlines and CJK
    pos(4, "prompt-names-newline", "prompt",
        frame_of("prompt", promptId="prm-4", workspace="工作區\n第二行", paneName="開發\n指揮"), PROMPT_INNER, "phone")

    # 5 one prompt sealed for two phones; phone 2 opens phone 1's copy
    two = frame_of("prompt", promptId="prm-5")
    case1, sealed1 = seal_case("prompt-two-phones-1", "prompt", two, PROMPT_INNER, "phone")
    two2 = dict(two, phoneId=PHONE2_ID)
    case2, sealed2 = seal_case("prompt-two-phones-2", "prompt", two2, PROMPT_INNER, "phone2")
    wrong = received(two2, sealed1.e2e)
    check("prompt", wrong, "phone2", {"pinned": True, "now": NOW}, "e2e_stale_key")
    add(5, "prompt-two-phones", {"kind": "prompt", "direction": "d2p", "recipient": "phone2",
                                 "copies": {"phone": case1, "phone2": case2}, "receive": wrong,
                                 "state": {"pinned": True, "now": NOW},
                                 "note": "phone 2 opens phone 1's copy"}, "e2e_stale_key")

    # 6 reply of exactly 64 KiB of text
    gen6 = {"prefix": '{"text":"', "repeat": "a", "count": 65536, "suffix": '"}'}
    inner6 = gen6["prefix"] + gen6["repeat"] * gen6["count"] + gen6["suffix"]
    _, s6 = pos(6, "reply-64kib", "reply", frame_of("reply", replyId="rep-6"), inner6, "phone")
    # The long ct once (in ``receive``); the expectations carry its SHA-256.
    big = cases[-1]
    big["innerGen"] = gen6
    ct_sha = hashlib.sha256(big["expect"]["ct"].encode("ascii")).hexdigest()
    del big["expect"]["ct"]
    big["expect"]["ctSha256"] = ct_sha
    big["expect"]["e2e"] = {k: v for k, v in big["expect"]["e2e"].items() if k != "ct"}
    big["expect"]["e2e"]["ctSha256"] = ct_sha

    # 7 reply over the inner cap: the sender refuses
    over = e2e.INNER_MAX["reply"] + 1 - len(gen6["prefix"]) - len(gen6["suffix"])
    gen7 = dict(gen6, count=over)
    try:
        e2e.seal(header_of("reply", frame_of("reply")), gen7["prefix"] + "a" * over + gen7["suffix"],
                 PUB["phone"], signer(DESKTOP_SIGN))
        raise SystemExit("case 7 sealed")
    except e2e.TooLarge:
        pass
    add(7, "reply-too-large", {"kind": "reply", "direction": "d2p", "frame": frame_of("reply", replyId="rep-7"),
                               "innerGen": gen7, "innerBytes": e2e.INNER_MAX["reply"] + 1,
                               "note": "the sender refuses to seal it"}, "too_large")

    # 8 dispatch basic
    d_frame, d_sealed = pos(8, "dispatch-basic", "dispatch", frame_of("dispatch"),
                            inner_text({"text": "run the tests"}), "desktop")

    # 9 answers of each choice
    digest = mobile_pairing.prompt_digest(STORED_PROMPT)
    for i, inner in enumerate([
        {"choice": "option", "optionIds": ["1"], "promptDigest": digest},
        {"choice": "options", "optionIds": ["1", "2"], "text": "both", "promptDigest": digest},
        {"choice": "text", "text": "use the other file", "promptDigest": digest},
        {"choice": "keys", "keys": ["down", "enter"], "promptDigest": digest},
    ]):
        pos(9, f"answer-{inner['choice']}", "answer", frame_of("answer", promptId=f"prm-answer-{i + 1}"),
            inner_text(inner), "desktop", stored=dict(STORED_PROMPT, promptId=f"prm-answer-{i + 1}"))

    # 10 tampered AAD fields: the signature no longer matches
    good_prompt = received(p_frame, p_sealed.e2e)
    for field, value in [("paneName", "other"), ("workspace", "other"), ("deviceId", "desktop-other"),
                         ("phoneId", PHONE2_ID), ("promptId", "prm-other"), ("at", NOW - 2000),
                         ("kind", "question")]:
        tampered = dict(good_prompt)
        tampered[field] = value
        neg(10, f"tamper-{field}", "prompt", tampered, "bad_signature", "phone")

    # 11 the AAD signed is right but the ciphertext was sealed under another AAD
    wrong_aad = e2e.aad(header_of("prompt", dict(p_frame, paneName="other")), KID["phone"])
    neg(11, "ct-wrong-aad", "prompt",
        manual_seal("prompt", p_frame, PROMPT_INNER, "phone", "ct-wrong-aad", ct_aad=wrong_aad),
        "e2e_open_failed", "phone")

    # 12 the HKDF info names another kind than the AAD
    neg(12, "info-kind-mismatch", "prompt",
        manual_seal("prompt", p_frame, PROMPT_INNER, "phone", "info-kind-mismatch", seal_kind="reply"),
        "e2e_open_failed", "phone")

    # 13 the wrong direction's domains
    neg(13, "prompt-sealed-p2d", "prompt",
        manual_seal("prompt", p_frame, PROMPT_INNER, "phone", "prompt-sealed-p2d", seal_dir="p2d"),
        "bad_signature", "phone")
    neg(13, "dispatch-sealed-d2p", "dispatch",
        manual_seal("dispatch", d_frame, inner_text({"text": "run the tests"}), "desktop", "dispatch-sealed-d2p",
                    seal_dir="d2p"),
        "bad_signature", "desktop")

    def with_e2e(base: dict[str, Any], **fields: Any) -> dict[str, Any]:
        out = dict(base)
        out["e2e"] = dict(base["e2e"], **fields)
        return out

    # 14 one bit of ct flipped
    neg(14, "ct-bit-flip", "prompt", with_e2e(good_prompt, ct=flip_bit(p_sealed.e2e["ct"])), "bad_signature", "phone")

    # 15 signed by another key
    neg(15, "sig-other-key", "prompt",
        manual_seal("prompt", p_frame, PROMPT_INNER, "phone", "sig-other-key", sign_seed=OTHER_SIGN),
        "bad_signature", "phone")
    good_dispatch = received(d_frame, d_sealed.e2e, d_sealed.sig)
    neg(15, "dispatch-sig-other-key", "dispatch",
        manual_seal("dispatch", d_frame, inner_text({"text": "run the tests"}), "desktop", "dispatch-sig-other-key",
                    sign_seed=OTHER_SIGN), "bad_signature", "desktop")

    # 16 S >= L
    neg(16, "sig-non-canonical-s", "prompt", with_e2e(good_prompt, sig=non_canonical_s(p_sealed.e2e["sig"])),
        "bad_signature", "phone")
    s16 = dict(good_dispatch, sig=non_canonical_s(d_sealed.sig))
    neg(16, "dispatch-sig-non-canonical-s", "dispatch", s16, "bad_signature", "desktop")

    # 17 padding and stray bits
    ct_text = p_sealed.e2e["ct"]
    if len(ct_text) % 4 == 0:
        raise SystemExit("case 17 needs a ct with spare bits; change PROMPT_INNER")
    for field in ("epk", "nonce", "ct", "sig"):
        neg(17, f"padded-{field}", "prompt", with_e2e(good_prompt, **{field: padded(p_sealed.e2e[field])}),
            "bad_signature", "phone")
    for field in ("epk", "ct", "sig"):
        neg(17, f"stray-bits-{field}", "prompt", with_e2e(good_prompt, **{field: stray_bits(p_sealed.e2e[field])}),
            "bad_signature", "phone")
    neg(17, "stray-bits-dispatch-sig", "dispatch", dict(good_dispatch, sig=stray_bits(d_sealed.sig)),
        "bad_signature", "desktop", note="a nonce (12 bytes, 16 characters) has no spare bits")

    # 18 tag cut short
    raw_ct = e2e.strict_b64url(ct_text)
    neg(18, "ct-truncated-tag", "prompt", with_e2e(good_prompt, ct=b64(raw_ct[:-1])), "bad_signature", "phone")

    # 19 nonce lengths
    for size in (11, 13):
        neg(19, f"nonce-{size}-bytes", "prompt", with_e2e(good_prompt, nonce=b64(seed("nonce/bad")[:size])),
            "bad_signature", "phone")

    # 20 empty ct
    neg(20, "ct-empty", "prompt", with_e2e(good_prompt, ct=""), "bad_signature", "phone")

    # 21 small-order epk, validly signed: the exchange fails
    neg(21, "epk-small-order", "prompt",
        manual_seal("prompt", p_frame, PROMPT_INNER, "phone", "epk-small-order", epk_override=SMALL_ORDER_POINT),
        "e2e_open_failed", "phone")

    # 22 / 32 encKey registration
    def reg(name: str, spec: int, enc_key: bytes, at: int, phone_id: str, current: dict | None, want: str,
            sign_phone_id: str | None = None) -> None:
        enc = b64(enc_key)
        message = e2e.phone_enc_key_message(DEVICE_ID, sign_phone_id or phone_id, enc, at)
        fields = {"e2e": 1, "encKey": enc, "encKeyAt": at,
                  "encKeySig": b64(signer(PHONE_SIGN)(message))}
        got = e2e.check_phone_enc_key(DEVICE_ID, phone_id, ed_public(PHONE_SIGN), fields, current)
        if got != want:
            raise SystemExit(f"{name}: want {want}, got {got}")
        add(spec, name, {"kind": "encKeyReg", "deviceId": DEVICE_ID, "phoneId": phone_id, "hello": fields,
                         "sigMessageUtf8": message.decode("utf-8"), "state": {"current": current}}, want)

    reg("enckey-small-order", 22, SMALL_ORDER_POINT, NOW, PHONE_ID, None, "rejected_key")
    current = {"encKey": b64(PUB["phone"]), "encKeyAt": NOW - HOUR}
    reg("enckey-ok", 32, PUB["phone"], NOW - HOUR, PHONE_ID, None, "ok")
    reg("enckey-same", 32, PUB["phone"], NOW - HOUR, PHONE_ID, current, "same")
    reg("enckey-rotate", 32, PUB["phone2"], NOW, PHONE_ID, current, "ok")
    reg("enckey-wrong-phone-id", 32, PUB["phone"], NOW - HOUR, PHONE_ID, None, "rejected_key",
        sign_phone_id=PHONE2_ID)
    reg("enckey-at-smaller", 32, PUB["phone2"], NOW - 2 * HOUR, PHONE_ID, current, "rejected_key")
    reg("enckey-same-at-other-key", 32, PUB["phone2"], NOW - HOUR, PHONE_ID, current, "rejected_key")

    # 23 replay
    neg(23, "reply-replay", "reply", received(*_sealed_reply()), "replay", "phone",
        {"pinned": True, "now": NOW, "seen": ["rep-23"]})
    neg(23, "dispatch-replay", "dispatch", good_dispatch, "replay", "desktop",
        {"pinned": True, "now": NOW, "seen": ["msg-1"]})

    # 24 reply older than 24 hours
    old = frame_of("reply", replyId="rep-24", at=NOW - 24 * HOUR - 1)
    c24, s24 = seal_case("reply-stale", "reply", old, inner_text({"text": "old"}), "phone")
    neg(24, "reply-stale", "reply", received(old, s24.e2e), "stale", "phone")

    # 25 dispatch outside +-5 minutes
    for sign, label in ((1, "future"), (-1, "past")):
        f25 = frame_of("dispatch", msgKey=f"msg-25-{label}", sentAt=NOW + sign * (5 * MIN + 1))
        _, s25 = seal_case(f"dispatch-stale-{label}", "dispatch", f25, inner_text({"text": "late"}), "desktop")
        neg(25, f"dispatch-stale-{label}", "dispatch", received(f25, s25.e2e, s25.sig), "stale", "desktop")

    # 26 a second answer to an answered prompt (cleared, desktop restarted)
    stored26 = dict(STORED_PROMPT, promptId="prm-26")
    f26 = frame_of("answer", promptId="prm-26")
    _, s26 = seal_case("answer-second", "answer", f26,
                       inner_text({"choice": "option", "optionIds": ["2"], "promptDigest":
                                   mobile_pairing.prompt_digest(stored26)}), "desktop", stored26)
    neg(26, "answer-second", "answer", received(f26, s26.e2e, s26.sig), "gone", "desktop",
        {"pinned": True, "now": NOW, "prompt": stored26, "answered": ["prm-26"]},
        note="the first answer was taken; the prompt was cleared and the computer restarted since")

    # 27 the answer's promptDigest does not match the stored prompt
    stored27 = dict(STORED_PROMPT, promptId="prm-27")
    f27 = frame_of("answer", promptId="prm-27")
    _, s27 = seal_case("answer-changed", "answer", f27,
                       inner_text({"choice": "option", "optionIds": ["1"],
                                   "promptDigest": mobile_pairing.prompt_digest(dict(stored27, title="Other"))}),
                       "desktop", stored27)
    neg(27, "answer-changed", "answer", received(f27, s27.e2e, s27.sig), "changed", "desktop",
        {"pinned": True, "now": NOW, "prompt": stored27})

    # 28 a forged e2e_stale_key: the same msgKey resent three times
    steps = []
    state28: dict[str, Any] = {"pinned": True, "now": NOW, "seen": []}
    for i in range(3):
        f28 = frame_of("dispatch", msgKey="msg-28", sentAt=NOW - 3000 + i * 1000)
        _, s28 = seal_case(f"dispatch-resend-{i}", "dispatch", f28, inner_text({"text": "once"}), "desktop")
        recv = received(f28, s28.e2e, s28.sig)
        want = "ok" if i == 0 else "replay"
        got = receive("dispatch", recv, "desktop", state28)
        if got != want:
            raise SystemExit(f"case 28 step {i}: {got}")
        steps.append({"receive": recv, "open": want})
    add(28, "dispatch-resend-same-msgkey", {"kind": "dispatch", "direction": "p2d", "recipient": "desktop",
                                            "state": {"pinned": True, "now": NOW, "seen": []}, "steps": steps,
                                            "note": "steps run in order against one state"}, ["ok", "replay", "replay"])

    # 29 a pinned peer sends plaintext
    plain_prompt = dict(p_frame, title="Allow?", body="", options=[], allowText=False, multiSelect=False,
                        allowKeys=False)
    neg(29, "pinned-plaintext-prompt", "prompt", plain_prompt, "plaintext_downgrade", "phone")
    text = "run the tests"
    v1 = mobile_pairing.dispatch_message("msg-29", PHONE_ID, DEVICE_ID, "Agent-Team", "開發", "queue", NOW - 1000, text)
    plain_dispatch = dict(frame_of("dispatch", msgKey="msg-29"), text=text, sig=b64(signer(PHONE_SIGN)(v1)))
    neg(29, "pinned-plaintext-dispatch", "dispatch", plain_dispatch, "plaintext_downgrade", "desktop")

    # 30 an e2e frame carrying a v1 signature (and the text it covers)
    v1_30 = mobile_pairing.dispatch_message("msg-1", PHONE_ID, DEVICE_ID, "Agent-Team", "開發", "queue", NOW - 1000, text)
    mixed = dict(good_dispatch, text=text, sig=b64(signer(PHONE_SIGN)(v1_30)))
    neg(30, "e2e-frame-v1-signature", "dispatch", mixed, "plaintext_downgrade", "desktop",
        note="an e2e frame that still carries a plaintext field its v1/v2 signature covers")

    # 31 a pinned phone's hello stripped of the e2e fields
    kept = {"encKey": b64(PUB["phone"]), "encKeyAt": NOW - HOUR, "e2ePinned": True}
    got31 = e2e.check_phone_enc_key(DEVICE_ID, PHONE_ID, ed_public(PHONE_SIGN), {}, kept)
    if got31 != "rejected_key":
        raise SystemExit("case 31")
    add(31, "pinned-hello-stripped", {"kind": "pinState", "hello": {}, "state": {"current": kept},
                                      "expect": {"state": kept},
                                      "note": "the stored key and e2ePinned are kept; the phone is never treated as old"},
        "rejected_key")

    # 33 desktop encKey publication
    def pub(name: str, enc_key: bytes, at: int, current: dict | None, want: str, tamper: bool = False) -> None:
        enc = b64(enc_key)
        message = e2e.desktop_enc_key_message(DEVICE_ID, enc, at)
        fields = {"encKey": enc, "encKeyAt": at, "sig": b64(signer(DESKTOP_SIGN)(message))}
        if tamper:
            fields["encKey"] = b64(PUB["desktopPrev"])
        got = e2e.check_desktop_enc_key(DEVICE_ID, ed_public(DESKTOP_SIGN), fields, current)
        if got != want:
            raise SystemExit(f"{name}: want {want}, got {got}")
        add(33, name, {"kind": "desktopEncKey", "deviceId": DEVICE_ID, "publish": fields,
                       "sigMessageUtf8": message.decode("utf-8"), "state": {"current": current}}, want)

    dcur = {"encKey": b64(PUB["desktopPrev"]), "encKeyAt": NOW - HOUR}
    pub("desktop-enckey-ok", PUB["desktop"], NOW, dcur, "ok")
    pub("desktop-enckey-tampered", PUB["desktop"], NOW, dcur, "rejected_key", tamper=True)
    pub("desktop-enckey-same-at-other-key", PUB["desktop"], NOW - HOUR, dcur, "rejected_key")

    # 34 the computer's previous key, inside and past 24 hours
    f34 = frame_of("dispatch", msgKey="msg-34")
    _, s34 = seal_case("dispatch-prev-key", "dispatch", f34, inner_text({"text": "old key"}), "desktopPrev")
    r34 = received(f34, s34.e2e, s34.sig)
    neg(34, "prev-key-inside-24h", "dispatch", r34, "ok", "desktop",
        {"pinned": True, "now": NOW, "currentKeyPublishedAt": NOW - 24 * HOUR},
        note="the previous key is kept 24 hours from when the current one was published")
    neg(34, "prev-key-past-24h", "dispatch", r34, "e2e_stale_key", "desktop",
        {"pinned": True, "now": NOW, "currentKeyPublishedAt": NOW - 24 * HOUR - 1})

    # Settled after review (2026-12-21): one negative case each.
    # (a) a time that is not a positive safe integer; an inner that is JSON but not an object
    for name, value in (("at-over-safe-integer", 2**53), ("at-zero", 0), ("at-float", 1766299999000.5)):
        neg(40, name, "prompt", dict(good_prompt, at=value), "bad_signature", "phone",
            note="the time is not a positive safe integer")
    neg(40, "inner-not-object", "prompt",
        manual_seal("prompt", p_frame, "[1,2]", "phone", "inner-not-object"), "e2e_open_failed", "phone",
        note="the inner is valid JSON but not an object")
    # (b) a small-order epk with the top bit of its last byte set (libsodium ignores that bit)
    top_bit = SMALL_ORDER_POINT[:31] + bytes([SMALL_ORDER_POINT[31] | 0x80])
    neg(41, "epk-small-order-top-bit", "prompt",
        manual_seal("prompt", p_frame, PROMPT_INNER, "phone", "epk-small-order-top-bit", epk_override=top_bit),
        "e2e_open_failed", "phone", note="small-order point with the top bit set: still on the blocklist")
    reg("enckey-small-order-top-bit", 41, bytes(31) + b"\x80", NOW, PHONE_ID, None, "rejected_key")
    # (c) a newline in an AAD line taken as it is
    for field, value in (("deviceId", "desktop\ntest"), ("phoneId", "phone\ntest"), ("promptId", "prm\n1"),
                         ("kind", "permission\nx")):
        neg(42, f"newline-in-{field}", "prompt", dict(good_prompt, **{field: value}), "bad_signature", "phone",
            note="deviceId, phoneId, the id and extra may not hold a newline")

    # 43 the clock (settled 12-21 16:20): more than 10 minutes past the
    # recipient's clock is bad_signature; within 10 minutes it is taken.
    for minutes, want in ((11, "bad_signature"), (9, "ok")):
        f43 = frame_of("prompt", promptId=f"prm-43-{minutes}", at=NOW + minutes * MIN)
        name = f"prompt-at-{minutes}-min-ahead"
        _, s43 = seal_case(name, "prompt", f43, PROMPT_INNER, "phone")
        neg(43, name, "prompt", received(f43, s43.e2e), want, "phone",
            note=f"at is {minutes} minutes past the recipient's clock")
    f43d = frame_of("dispatch", msgKey="msg-43", sentAt=NOW + 11 * MIN)
    _, s43d = seal_case("dispatch-at-11-min-ahead", "dispatch", f43d, inner_text({"text": "early"}), "desktop")
    neg(43, "dispatch-at-11-min-ahead", "dispatch", received(f43d, s43d.e2e, s43d.sig), "bad_signature", "desktop",
        note="the clock rule comes before the dispatch's +-5 minute window")

    # 35-37 pairing (1.3). Keys inside the proof and the six digits are raw
    # 32 bytes; in the approval they are base64url text, times in decimal.
    pair = {
        "code": keys_block()["pairCode"],
        "phoneKey": b64(ed_public(PHONE_SIGN)),
        "desktopKey": b64(ed_public(DESKTOP_SIGN)),
        "phoneNonce": keys_block()["phoneNonce"],
        "desktopNonce": keys_block()["desktopNonce"],
        "encKey": b64(PUB["phone"]),
    }
    swapped = b64(PUB["phone2"])
    proof_v1 = mobile_pairing.code_proof(pair["code"], pair["phoneKey"], pair["phoneNonce"])
    proof_v2 = mobile_pairing.code_proof_v2(pair["code"], pair["phoneKey"], pair["phoneNonce"], pair["encKey"])
    proof_swapped = mobile_pairing.code_proof_v2(pair["code"], pair["phoneKey"], pair["phoneNonce"], swapped)
    if len({proof_v1, proof_v2, proof_swapped}) != 3:
        raise SystemExit("pair-proof: tampering must change the proof")
    add(35, "pair-proof", {
        "kind": "pairProof", "inputs": pair,
        "encoding": "HMAC-SHA256(key = code as UTF-8, 'navide/mobile-proof/v2' || phoneKey raw 32 || phoneNonce "
                    "UTF-8 || encKey raw 32 || 'e2e=1'), base64url without padding; v1 has no encKey and no 'e2e=1'",
        "expect": {"proofV1": proof_v1, "proofV2": proof_v2},
        "tampered": [
            {"name": "e2e-stripped", "note": "the relay drops the e2e fields: the phone sent v2, the computer "
                                            "recomputes v1", "sent": proof_v2, "recomputed": proof_v1,
             "result": "bad_proof"},
            {"name": "enc-key-swapped", "note": "the relay swaps encKey for phone2EncPub", "encKey": swapped,
             "sent": proof_v2, "recomputed": proof_swapped, "result": "bad_proof"},
        ],
    }, "ok")
    raw = {k: e2e.strict_b64url(v) for k, v in pair.items() if k in ("phoneKey", "desktopKey", "encKey")}
    digits_v1 = mobile_pairing.pairing_code(raw["desktopKey"], raw["phoneKey"], pair["desktopNonce"], pair["phoneNonce"])
    digits_v2 = mobile_pairing.pairing_code_v2(raw["desktopKey"], raw["phoneKey"], raw["encKey"],
                                               pair["desktopNonce"], pair["phoneNonce"])
    digits_swapped = mobile_pairing.pairing_code_v2(raw["desktopKey"], raw["phoneKey"], PUB["phone2"],
                                                    pair["desktopNonce"], pair["phoneNonce"])
    if digits_v2 == digits_swapped:
        raise SystemExit("pair-digits: swapping encKey must change the digits")
    add(36, "pair-digits", {
        "kind": "pairDigits", "inputs": pair,
        "encoding": "SHA-256('navide/mobile-pair/v2' || desktopKey raw 32 || phoneKey raw 32 || encKey raw 32 || "
                    "desktopNonce UTF-8 || phoneNonce UTF-8); first 4 bytes big-endian mod 1000000, 6 digits",
        "expect": {"digitsV1": digits_v1, "digitsV2": digits_v2, "digitsV2EncKeySwapped": digits_swapped},
    }, "ok")
    approval = {
        "deviceId": DEVICE_ID, "phoneKey": pair["phoneKey"], "phoneNonce": pair["phoneNonce"], "phoneId": PHONE_ID,
        "expiresAt": NOW + 5 * MIN, "encKey": pair["encKey"], "encKeyAt": NOW - HOUR,
        "desktopEncKey": b64(PUB["desktop"]), "desktopEncKeyAt": NOW - HOUR,
    }
    message = mobile_pairing.approval_message_v3(
        approval["deviceId"], approval["phoneKey"], approval["phoneNonce"], approval["phoneId"],
        approval["expiresAt"], approval["encKey"], approval["encKeyAt"], approval["desktopEncKey"],
        approval["desktopEncKeyAt"])
    v2_message = mobile_pairing.approval_message_v2(
        DEVICE_ID, PHONE_ID, pair["phoneKey"], pair["phoneNonce"], approval["expiresAt"])
    add(37, "approval-v3", {
        "kind": "approvalV3", "inputs": approval,
        "encoding": "the ten lines joined with \\n, keys as base64url text, times in decimal; Ed25519 by the "
                    "computer's signing key (desktopSignPub), base64url without padding",
        "expect": {"messageUtf8": message.decode("utf-8"), "sig": b64(signer(DESKTOP_SIGN)(message))},
        "tampered": [
            {"name": "v2-approval-after-e2e-qr", "note": "the QR said e2e=1 but the approval is v2",
             "messageUtf8": v2_message.decode("utf-8"), "sig": b64(signer(DESKTOP_SIGN)(v2_message)),
             "result": "abort"},
            {"name": "enc-key-swapped", "note": "the approval names phone2EncPub, not this phone's key",
             "encKey": swapped, "result": "abort"},
        ],
    }, "ok")

    # 38 sealed with the widget or share-link info
    for name, key_info in (("widget-info", b"navide/widget-key/v1"), ("share-url-info", b"navide/mobile-share-url/v1")):
        neg(38, name, "prompt", manual_seal("prompt", p_frame, PROMPT_INNER, "phone", name, info_override=key_info),
            "e2e_open_failed", "phone")

    return {
        "version": 1,
        "note": "測試專用固定種子推導的金鑰，非真實金鑰（Test-only keys derived from fixed public seed labels; "
                "never real keys). Spec: .agent-team/plans/0-2-59_56ea32.html section 7. "
                "Generated by backend/scripts/gen_mobile_e2e_vectors.py; do not edit by hand.",
        "conventions": {
            "now": NOW,
            "receive": "the frame as the recipient gets it. Its deviceId and phoneId stand for the values the recipient puts in AAD lines 2-3 (the phone: its stored pairing; the desktop: its own id and the phoneId "
                       "the server attaches), so a tampered one is a mismatch with what the sender bound",
            "clock": "after the signature: at (sentAt) more than 10 minutes past state.now is bad_signature; within "
                     "10 minutes it is taken, and its replay entry is kept from max(now, at)",
            "state.pinned": "the sender is e2ePinned",
            "state.seen": "replyIds (phone) or msgKeys (desktop) already taken",
            "state.answered": "promptIds already answered (desktop)",
            "state.prompt": "the prompt the desktop stored; an answer's AAD lines 5 and 6 and promptDigest use it",
            "state.currentKeyPublishedAt": "when the desktop's current encKey was published; its previous key "
                                           "(desktopPrev) opens for 24 hours after",
            "innerGen": "inner = prefix + repeat * count + suffix (instead of innerUtf8)",
            "ctSha256": "SHA-256 hex of the ct string (ASCII), where the ct itself is too long to repeat",
            "ctGen": "serverChecks: ct = base64url of zeroBytes zero bytes, unpadded",
            "order": "downgrade, format (1.5), kid, signature, open, clock, replay, promptDigest",
            "open": "ok | e2e_stale_key | bad_signature | e2e_open_failed | replay | stale | too_large | "
                    "plaintext_downgrade | changed | gone | rejected_key | same (null: pending slot)",
        },
        "limits": {
            "innerMax": {k: e2e.INNER_MAX[k] for k in TYPE},
            "ctCharsMax": {k: e2e.ct_chars_max(k) for k in TYPE},
        },
        "keys": keys_block(),
        "cases": cases,
        "serverChecks": server_checks(p_sealed.e2e, d_sealed.e2e, d_sealed.sig),
    }


def _sealed_reply() -> tuple[dict[str, Any], dict[str, Any]]:
    frame = frame_of("reply", replyId="rep-23")
    _, sealed = seal_case("reply-replay", "reply", frame, inner_text({"text": "done"}), "phone")
    return frame, sealed.e2e


def server_checks(prompt_e2e: dict[str, Any], dispatch_e2e: dict[str, Any], dispatch_sig: str) -> list[dict[str, Any]]:
    """Format and size checks the relay runs on what it cannot open (39)."""
    out: list[dict[str, Any]] = []

    def ct_of(chars: int) -> str:
        # A canonical base64url string of exactly ``chars`` characters.
        size = chars * 3 // 4
        text = b64(bytes(size))
        assert len(text) == chars, (chars, len(text))
        return text

    def first_canonical(limit: int) -> int:
        n = limit
        while n % 4 == 1:
            n -= 1
        return n

    for kind, publish in (("prompt", "mobile.prompt.publish"), ("reply", "mobile.reply.publish"),
                          ("dispatch", "mobile.dispatch"), ("answer", "mobile.prompt.answer")):
        limit = e2e.ct_chars_max(kind)
        at_limit = first_canonical(limit)
        over = limit + 1 if (limit + 1) % 4 != 1 else limit + 2
        base = dict(prompt_e2e) if e2e.DIRECTION[kind] == e2e.D2P else dict(dispatch_e2e)
        for name, chars, accept in ((f"{kind}-ct-at-limit", at_limit, True), (f"{kind}-ct-over-limit", over, False)):
            ct_of(chars)  # asserts the rule below gives exactly ``chars`` characters
            entry = {"name": name, "type": publish, "e2e": {k: v for k, v in base.items() if k != "ct"},
                     "ctGen": {"zeroBytes": chars * 3 // 4}, "ctChars": chars, "accept": accept}
            if not accept:
                entry["reason"] = "too_large"
            out.append(entry)
    table = {f"phone-{i}": dict(prompt_e2e) for i in range(11)}
    out.append({"name": "prompt-e2e-11-entries", "type": "mobile.prompt.publish", "e2eKeys": sorted(table),
                "accept": True, "keep": 10, "note": "the entries past 10 are dropped, not the prompt"})
    out.append({"name": "plainfor-downgrade", "type": "mobile.prompt.publish",
                "state": {"phoneE2e": {PHONE_ID: 1}, "desktopMobileE2e": 1},
                "plainFor": [PHONE_ID], "accept": True, "dropPlainFor": [PHONE_ID], "reason": "plaintext_downgrade"})
    for name, title, accept in (("title-u2028", "開發 指揮", False), ("title-513", "a" * 513, False),
                                ("title-512", "a" * 512, True), ("title-empty", "", False),
                                ("title-cf", "開發​", False), ("title-cjk", "開發指揮", True)):
        entry = {"name": name, "type": "mobile.events.publish", "title": title, "accept": accept}
        if not accept:
            entry.update(reason="bad_title", stored="")
        out.append(entry)
    out.append({"name": "dispatch-dedupe-key", "type": "mobile.dispatch",
                "frames": [{"phoneId": PHONE_ID, "msgKey": "msg-39", "sentAt": NOW - 2000},
                           {"phoneId": PHONE_ID, "msgKey": "msg-39", "sentAt": NOW - 1000},
                           {"phoneId": PHONE_ID, "msgKey": "msg-39", "sentAt": NOW - 1000}],
                "accept": [True, True, False],
                "note": "the relay dedupes on (phoneId, msgKey, sentAt) so a resend after e2e_stale_key passes"})
    return out


def assert_seed_derived(data: dict[str, Any]) -> None:
    """Every private value in the file must come from its seed label.

    apps/docs/mobile/vectors/ is allow-listed for the secret scan on that
    condition alone: a hex value that is not derived from a stated label (a
    real key pasted in, say) makes generation fail instead of being shipped.
    """
    keys = data["keys"]
    for field, value in keys.items():
        if field.endswith("SeedHex"):
            label = keys[field[: -len("Hex")] + "Label"]
            if value != seed(label).hex():
                raise SystemExit(f"keys.{field} is not derived from its seed label")
        elif field.endswith("EncPrivHex"):
            label = keys[field[: -len("PrivHex")] + "SeedLabel"]
            if value != x25519_seed(label).hex():
                raise SystemExit(f"keys.{field} is not derived from its seed label")
        elif field.endswith(("Hex", "Seed", "Priv")):
            raise SystemExit(f"keys.{field}: unexpected private-looking field")

    def walk(node: Any, path: str) -> None:
        if isinstance(node, dict):
            if "ephPrivHex" in node and node["ephPrivHex"] != x25519_seed(node.get("ephSeedLabel", "")).hex():
                raise SystemExit(f"{path}.ephPrivHex is not derived from ephSeedLabel")
            if "nonceB64u" in node and node["nonceB64u"] != b64(seed(node.get("nonceSeedLabel", ""))[:12]):
                raise SystemExit(f"{path}.nonceB64u is not derived from nonceSeedLabel")
            for k, v in node.items():
                walk(v, f"{path}.{k}")
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, f"{path}[{i}]")

    walk(data["cases"], "cases")


def render() -> str:
    data = build()
    assert_seed_derived(data)
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="fail when the file differs from a fresh run")
    args = parser.parse_args()
    text = render()
    if args.check:
        current = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
        if current != text:
            print(f"{OUT} is out of date; run {Path(__file__).name}", file=sys.stderr)
            return 1
        return 0
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(text, encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)} ({len(text.encode('utf-8'))} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
