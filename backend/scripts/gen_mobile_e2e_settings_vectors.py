"""Generate apps/docs/mobile/vectors/mobile-e2e-settings-v1.json: confirmation
cards and settings, sealed (protocol.md "Sealed cards and settings").

The seal is the one mobile-e2e-v1.json pins (same keys block, same seed
labels); this file adds the kinds, their headers, inner JSON and limits. That
file is left as it is, because the apps pin it by hash.

Each case's expected outcome is written down by hand and checked against the
reference receiver below while generating.

Usage::

    uv --project backend run python backend/scripts/gen_mobile_e2e_settings_vectors.py          # write
    uv --project backend run python backend/scripts/gen_mobile_e2e_settings_vectors.py --check  # compare
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import gen_mobile_e2e_vectors as base  # noqa: E402

from agent_team_backend import mobile_e2e as e2e  # noqa: E402
from agent_team_backend import mobile_pairing  # noqa: E402

OUT = base.ROOT / "apps" / "docs" / "mobile" / "vectors" / "mobile-e2e-settings-v1.json"

NOW, MIN, HOUR = base.NOW, base.MIN, base.HOUR
DEVICE_ID, PHONE_ID, PHONE2_ID = base.DEVICE_ID, base.PHONE_ID, base.PHONE2_ID
KIB = 1024
#: The relay's cap on a whole frame, by kind.
FRAME_MAX = {kind: 256 * KIB if kind == "settings.catalog" else 16 * KIB for kind in e2e.SETTINGS_KINDS}
#: Frames that answer a request may say, unsealed, only that it was refused.
STATE_RESULTS = ("settings.set.result", "settings.action.result", "confirm.answer.result")
VIEW_ANSWERS = ("settings.catalog", "settings.values")
UNSEALED_REASONS = (e2e.E2E_REQUIRED, e2e.PLAINTEXT_DOWNGRADE)


def inner_text(obj: dict[str, Any]) -> str:
    return base.inner_text(obj)


def header_of(kind: str, frame: dict[str, Any]) -> e2e.Header:
    if kind == "confirm":
        msg_id, extra = frame["confirmId"], str(frame["expiresAt"])
    else:
        msg_id, extra = "" if kind == "settings.changed" else frame["reqId"], ""
    at = frame["at" if e2e.DIRECTION[kind] == e2e.D2P else "sentAt"]
    return e2e.settings_header(kind, frame["deviceId"], frame["phoneId"], msg_id, at, extra)


def frame_of(kind: str, **over: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"type": f"mobile.{kind}", "deviceId": DEVICE_ID, "phoneId": PHONE_ID}
    if kind == "confirm":
        out.update(confirmId="card-1", expiresAt=NOW + 10 * MIN)
    elif kind != "settings.changed":
        out["reqId"] = "req-1"
    out["at" if e2e.DIRECTION[kind] == e2e.D2P else "sentAt"] = NOW - 1000
    out.update(over)
    return out


def seal_case(name: str, kind: str, frame: dict[str, Any], inner: str, recipient: str,
              sign_seed: bytes | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    """(the case, the frame as received)."""
    direction = e2e.DIRECTION[kind]
    sign_seed = sign_seed or (base.DESKTOP_SIGN if direction == e2e.D2P else base.PHONE_SIGN)
    eph = base.x25519_seed(f"eph/{name}")
    nonce = base.seed(f"nonce/{name}")[:12]
    sealed = e2e.seal(header_of(kind, frame), inner, base.PUB[recipient], base.signer(sign_seed),
                      eph_private=eph, nonce=nonce)
    expect = dict(sealed.trace, ct=sealed.e2e["ct"], sig=sealed.e2e.get("sig") or sealed.sig, e2e=sealed.e2e)
    case = {
        "kind": kind, "direction": direction, "recipient": recipient, "frame": frame, "innerUtf8": inner,
        "ephSeedLabel": f"eph/{name}", "ephPrivHex": eph.hex(),
        "nonceSeedLabel": f"nonce/{name}", "nonceB64u": base.b64(nonce), "expect": expect,
    }
    return case, base.received(frame, sealed.e2e, sealed.sig)


# ---- the reference receiver ----------------------------------------------------


def unsealed_refusal(kind: str, frame: dict[str, Any]) -> bool:
    """An answer without ``e2e`` that carries a reason code and nothing else.
    The relay takes phoneId off what it hands a phone, so it may be missing."""
    routing = {"type", "deviceId", "reqId"}
    fields = set(frame) - {"phoneId"}
    if kind in STATE_RESULTS:
        return (fields == routing | {"state", "reason"} and frame["state"] == "refused"
                and frame["reason"] in UNSEALED_REASONS)
    return kind in VIEW_ANSWERS and fields == routing | {"error"} and frame["error"] in UNSEALED_REASONS


def receive(kind: str, frame: dict[str, Any], recipient: str, state: dict[str, Any]) -> str:
    """What a recipient decides, in the order protocol.md fixes."""
    d2p = e2e.DIRECTION[kind] == e2e.D2P
    if d2p and unsealed_refusal(kind, frame):
        return "refused_unsealed" if frame["reqId"] in state.get("waiting", []) else "unexpected"
    reason = e2e.downgrade_reason(kind, frame, bool(state.get("pinned", True)))
    if reason:
        return reason
    if "e2e" not in frame:
        return e2e.E2E_REQUIRED
    now = state["now"]
    if d2p:
        keys, signer = {base.KID[recipient]: base.PRIV[recipient]}, base.ed_public(base.DESKTOP_SIGN)
    else:
        keys, signer = {base.KID["desktop"]: base.PRIV["desktop"]}, base.ed_public(base.PHONE_SIGN)
    opened = e2e.open_sealed(header_of(kind, frame), frame["e2e"], keys, signer, frame.get("sig"))
    if opened.reason != e2e.OK:
        return opened.reason
    inner = opened.inner
    if d2p:
        if e2e.too_far_ahead(frame["at"], now):
            return e2e.BAD_SIGNATURE
        if kind == "settings.changed":
            return e2e.OK if inner["rev"] > state.get("rev", 0) else "old_rev"
        if kind != "confirm" and frame["reqId"] not in state.get("waiting", []):
            return "unexpected"
        return e2e.OK
    replay_key = f"settings:{frame['reqId']}"
    if kind == "confirm.answer":
        replay_key = f"confirm:{inner.get('confirmId')}"
        verdict = check_answer(inner, frame["phoneId"], state.get("cards", {}))
        if verdict:
            return verdict
    at = frame["sentAt"]
    if e2e.too_far_ahead(at, now):
        return e2e.BAD_SIGNATURE
    if abs(now - at) > 5 * MIN:
        return "stale"
    if kind != "settings.get" and replay_key in state.get("seen", []):
        return "replay"
    return e2e.OK


def check_answer(inner: dict[str, Any], phone_id: str, cards: dict[str, Any]) -> str:
    decision, selected = inner.get("decision"), inner.get("selected")
    if not isinstance(inner.get("confirmId"), str) or decision not in ("approve", "reject"):
        return "bad_request"
    if selected is not None and (decision != "approve" or not selected or len(set(selected)) != len(selected)):
        return "bad_request"
    card = cards.get(inner["confirmId"])
    if card is None:
        return "gone"
    if card["phoneId"] != phone_id:
        return e2e.BAD_SIGNATURE
    shown = card["inner"]
    if selected is not None and (not shown.get("selectable") or not set(selected) <= {i["id"] for i in shown["items"]}):
        return "bad_request"
    return "" if inner.get("confirmDigest") == digest_of(shown, card["expiresAt"]) else "changed"


def digest_of(card: dict[str, Any], expires_at: int) -> str:
    return mobile_pairing.confirm_digest(card["title"], card["body"], card["items"], expires_at, card,
                                         card.get("destructive") is True)


# ---- contents --------------------------------------------------------------------

SETTINGS_CARD = {
    "title": "設定",
    "body": "lead 想變更設定",
    "items": [{"id": "messaging.loop_guard", "label": "Loop guard: On → Off"}],
}
CHANGE_CARD = {
    "title": "Revoke these 2 share links?", "body": "", "items": [{"id": "i0", "label": "A"}, {"id": "i1", "label": "B"}],
    "selectable": True, "destructive": True,
    "warning": {"tone": "danger", "text": "拿到連結的人會立刻打不開，撤銷後無法復原"},
    "approveLabel": "撤銷 2 個連結", "rejectLabel": "不要撤銷", "approveLabelTemplate": "撤銷 {n} 個連結",
    "requestedBy": "lead 提出",
}
NOTICE_CARD = {"title": "Use a saved sign-in?", "body": "example.com", "items": [], "noticeOnly": True}
CATALOG = {"rev": NOW, "sections": [{"id": "general", "label": "一般", "groups": [
    {"id": "general", "label": "一般", "items": [
        {"id": "messaging.loop_guard", "label": "Loop guard", "value": True, "writable": True, "tier": "b", "type": "bool"},
        {"id": "cloud.state", "label": "Navide Cloud", "type": "state", "value": "已連線 ✅", "writable": False, "tier": "c"},
    ]}]}]}
VALUES = {"rev": NOW, "items": [{"id": "messaging.loop_guard", "value": False, "writable": True}]}
SEALED_LINK = {k: base.b64(base.seed(f"share/{k}")[:n]) for k, n in (("epk", 32), ("nonce", 12), ("ct", 32))}
SEALED_LINK["sig"] = base.b64(base.seed("share/sig-1") + base.seed("share/sig-2"))


def build() -> dict[str, Any]:
    cases: list[dict[str, Any]] = []
    waiting = {"pinned": True, "now": NOW, "waiting": ["req-1"]}
    plain_state = {"pinned": True, "now": NOW}

    def add(name: str, case: dict[str, Any], recv: dict[str, Any], state: dict[str, Any], want: str, note: str) -> None:
        got = receive(case["kind"], recv, case["recipient"], json.loads(json.dumps(state)))
        if got != want:
            raise SystemExit(f"{name}: want {want}, got {got}")
        entry = {"name": name, **case, "receive": recv, "state": state, "open": want}
        if note:
            entry["note"] = note
        cases.append(entry)

    def state_for(kind: str) -> dict[str, Any]:
        return waiting if e2e.DIRECTION[kind] == e2e.D2P and kind not in ("confirm", "settings.changed") else plain_state

    def recipient_for(kind: str) -> str:
        return "phone" if e2e.DIRECTION[kind] == e2e.D2P else "desktop"

    def sealed(name: str, kind: str, inner: dict[str, Any], want: str = "ok", state: dict[str, Any] | None = None,
               note: str = "", sign_seed: bytes | None = None, **over: Any) -> dict[str, Any]:
        case, recv = seal_case(name, kind, frame_of(kind, **over), inner_text(inner), recipient_for(kind), sign_seed)
        add(name, case, recv, state or state_for(kind), want, note)
        return recv

    def altered(name: str, kind: str, recv: dict[str, Any], want: str, state: dict[str, Any] | None = None,
                note: str = "", recipient: str = "") -> None:
        add(name, {"kind": kind, "direction": e2e.DIRECTION[kind], "recipient": recipient or recipient_for(kind)},
            recv, state or state_for(kind), want, note)

    # Each kind, sealed and opened.
    good: dict[str, dict[str, Any]] = {}
    good["confirm"] = sealed("confirm-settings-card", "confirm", SETTINGS_CARD)
    sealed("confirm-change-card", "confirm", CHANGE_CARD, confirmId="gate:card-2")
    sealed("confirm-notice-only", "confirm", NOTICE_CARD, confirmId="gate:card-3")
    good["settings.catalog"] = sealed("settings-catalog", "settings.catalog", CATALOG)
    good["settings.values"] = sealed("settings-values", "settings.values", VALUES)
    good["settings.changed"] = sealed("settings-changed", "settings.changed", VALUES,
                                      note="the id line of the AAD is empty")
    good["settings.set.result"] = sealed("settings-set-result-applied", "settings.set.result",
                                         {"state": "applied", "value": False})
    sealed("settings-set-result-needs-confirm", "settings.set.result", {"state": "needs_confirm", "confirmId": "card-1"})
    sealed("settings-set-result-refused", "settings.set.result", {"state": "refused", "reason": "read_only"})
    good["settings.action.result"] = sealed("settings-action-result-message", "settings.action.result",
                                            {"state": "done", "message": "已是最新版本"})
    sealed("settings-action-result-share-link", "settings.action.result", {"state": "done", "sealed": SEALED_LINK},
           note="the share link's own seal travels inside; here it is filler that does not open")
    good["confirm.answer.result"] = sealed("confirm-answer-result", "confirm.answer.result",
                                           {"confirmId": "card-1", "state": "approved"})
    good["settings.get"] = sealed("settings-get", "settings.get", {"ids": ["messaging.loop_guard"]})
    good["settings.set"] = sealed("settings-set", "settings.set",
                                  {"id": "messaging.loop_guard", "rowId": "", "valueJson": "false"})
    sealed("settings-set-row", "settings.set", {"id": "cli_profiles.label", "rowId": "r1", "valueJson": '"工作"'})
    good["settings.action"] = sealed("settings-action", "settings.action",
                                     {"actionId": "updates.check", "rowId": "", "argsJson": "{}"})

    # What went wrong, sealed: a view says it in place of its content.
    for name, kind, code in (("settings-values-error-stale-key", "settings.values", "e2e_stale_key"),
                             ("settings-values-error-stale", "settings.values", "stale"),
                             ("settings-values-error-open-failed", "settings.values", "e2e_open_failed"),
                             ("settings-values-error-too-large", "settings.values", "too_large"),
                             ("settings-catalog-error-too-large", "settings.catalog", "too_large")):
        sealed(name, kind, {"error": code})
    for kind in STATE_RESULTS:
        sealed(f"{kind.replace('.', '-')}-refused-stale-key", kind, {"state": "refused", "reason": "e2e_stale_key"},
               note="no confirmId: the computer could not read which card" if kind == "confirm.answer.result" else "")
    sealed("settings-set-result-value-left-out", "settings.set.result", {"state": "applied"},
           note="done, and the value did not fit: the state stays true")

    # Answers, against the cards the computer sent.
    expires = NOW + 10 * MIN
    cards = {
        "card-1": {"phoneId": PHONE_ID, "expiresAt": expires, "inner": SETTINGS_CARD},
        "gate:card-2": {"phoneId": PHONE_ID, "expiresAt": expires, "inner": CHANGE_CARD},
        "card-other": {"phoneId": PHONE2_ID, "expiresAt": expires, "inner": SETTINGS_CARD},
    }
    answering = {"pinned": True, "now": NOW, "cards": cards}
    digest, change_digest = digest_of(SETTINGS_CARD, expires), digest_of(CHANGE_CARD, expires)
    approve = {"confirmId": "card-1", "decision": "approve", "confirmDigest": digest}
    pick = {"confirmId": "gate:card-2", "decision": "approve", "selected": ["i1"], "confirmDigest": change_digest}
    good["confirm.answer"] = sealed("confirm-answer-approve", "confirm.answer", approve, state=answering)
    sealed("confirm-answer-reject", "confirm.answer", dict(approve, decision="reject"), state=answering)
    sealed("confirm-answer-selected", "confirm.answer", pick, state=answering)
    for name, inner, want in (
        ("selected-unknown-item", dict(pick, selected=["i9"]), "bad_request"),
        ("selected-with-reject", dict(pick, decision="reject"), "bad_request"),
        ("selected-not-selectable", dict(approve, selected=["messaging.loop_guard"]), "bad_request"),
        ("no-decision", {k: v for k, v in approve.items() if k != "decision"}, "bad_request"),
        ("card-gone", dict(approve, confirmId="card-9"), "gone"),
        ("another-phones-card", dict(approve, confirmId="card-other"), "bad_signature"),
        ("digest-of-another-card", dict(approve, confirmDigest=change_digest), "changed"),
    ):
        sealed(f"confirm-answer-{name}", "confirm.answer", inner, want, state=answering)
    altered("confirm-answer-replay", "confirm.answer", good["confirm.answer"], "replay",
            dict(answering, seen=["confirm:card-1"]), "one answer per card: the replay key is the card")

    # A field beside the seal that was changed on the way.
    changes: dict[str, list[tuple[str, Any]]] = {
        "confirm": [("deviceId", "desktop-other"), ("phoneId", PHONE2_ID), ("confirmId", "card-9"),
                    ("expiresAt", expires + 1), ("at", NOW - 2000)],
        "settings.catalog": [("phoneId", PHONE2_ID), ("reqId", "req-2"), ("at", NOW - 2000)],
        "settings.changed": [("phoneId", PHONE2_ID), ("at", NOW - 2000)],
        "settings.set": [("deviceId", "desktop-other"), ("phoneId", PHONE2_ID), ("reqId", "req-2"), ("sentAt", NOW - 2000)],
        "confirm.answer": [("phoneId", PHONE2_ID), ("reqId", "req-2"), ("sentAt", NOW - 2000)],
    }
    for kind, fields in changes.items():
        for field, value in fields:
            altered(f"tamper-{kind.replace('.', '-')}-{field}", kind, dict(good[kind], **{field: value}), "bad_signature")

    # One kind sent as another.
    for kind, as_kind in (("settings.values", "settings.catalog"), ("settings.set.result", "settings.action.result"),
                          ("settings.set", "settings.action")):
        altered(f"{kind.replace('.', '-')}-as-{as_kind.replace('.', '-')}", as_kind,
                dict(good[kind], type=f"mobile.{as_kind}"), "bad_signature", note="the kind is in the AAD")

    # Another signer, a changed ciphertext, another phone's copy, an unknown key.
    sealed("confirm-sig-other-key", "confirm", SETTINGS_CARD, "bad_signature", sign_seed=base.OTHER_SIGN)
    sealed("settings-set-sig-other-key", "settings.set", {"id": "x", "rowId": "", "valueJson": "true"}, "bad_signature",
           sign_seed=base.OTHER_SIGN)
    for kind in ("confirm", "settings.set"):
        recv = good[kind]
        altered(f"{kind.replace('.', '-')}-ct-bit-flip", kind,
                dict(recv, e2e=dict(recv["e2e"], ct=base.flip_bit(recv["e2e"]["ct"]))), "bad_signature")
    two, recv2 = seal_case("confirm-phone-2", "confirm", frame_of("confirm", phoneId=PHONE2_ID, confirmId="card-1b"),
                           inner_text(SETTINGS_CARD), "phone2")
    add("confirm-phone-2", two, recv2, plain_state, "ok",
        "the same card for a second phone: its own confirmId and its own frame")
    altered("confirm-opened-by-another-phone", "confirm", recv2, "e2e_stale_key", recipient="phone")
    prev, recv_prev = seal_case("settings-set-old-computer-key", "settings.set", frame_of("settings.set"),
                                inner_text({"id": "messaging.loop_guard", "rowId": "", "valueJson": "false"}),
                                "desktopPrev")
    altered("settings-set-old-computer-key", "settings.set", recv_prev, "e2e_stale_key",
            note="sealed to a key the computer no longer has: seal again, once, under the same reqId")
    prev, recv_prev = seal_case("settings-get-old-computer-key", "settings.get", frame_of("settings.get"),
                                inner_text({"ids": ["messaging.loop_guard"]}), "desktopPrev")
    altered("settings-get-old-computer-key", "settings.get", recv_prev, "e2e_stale_key")

    # Signed by the right key, and what is inside is no JSON object.
    for kind in ("confirm", "settings.values", "settings.get", "settings.set"):
        name = f"{kind.replace('.', '-')}-inner-not-object"
        case, recv = seal_case(name, kind, frame_of(kind), "[1,2]", recipient_for(kind))
        add(name, case, recv, state_for(kind), "e2e_open_failed", "")

    # Clock and replay.
    sealed("confirm-at-11-min-ahead", "confirm", SETTINGS_CARD, "bad_signature", at=NOW + 11 * MIN)
    sealed("settings-set-at-11-min-ahead", "settings.set", {"id": "x", "rowId": "", "valueJson": "true"},
           "bad_signature", sentAt=NOW + 11 * MIN)
    for label, sign in (("future", 1), ("past", -1)):
        sealed(f"settings-set-stale-{label}", "settings.set", {"id": "x", "rowId": "", "valueJson": "true"}, "stale",
               sentAt=NOW + sign * (5 * MIN + 1))
    altered("settings-set-replay", "settings.set", good["settings.set"], "replay", dict(plain_state, seen=["settings:req-1"]))
    sealed("settings-get-stale-past", "settings.get", {"ids": ["messaging.loop_guard"]}, "stale",
           sentAt=NOW - 5 * MIN - 1)
    altered("settings-get-asked-again", "settings.get", good["settings.get"], "ok", dict(plain_state, seen=["settings:req-1"]),
            "reading changes nothing: only the clock is checked")
    altered("settings-catalog-not-asked", "settings.catalog", good["settings.catalog"], "unexpected", plain_state)
    altered("settings-changed-old-rev", "settings.changed", good["settings.changed"], "old_rev", dict(plain_state, rev=NOW))
    sealed("settings-changed-second-frame", "settings.changed", dict(VALUES, rev=NOW + 1), state=dict(plain_state, rev=NOW),
           note="one change split over frames: each has a rev of its own, higher than the last")

    # Unsealed.
    plain: dict[str, dict[str, Any]] = {
        "confirm": SETTINGS_CARD,
        "settings.catalog": {"body": inner_text(CATALOG), "sig": SEALED_LINK["sig"]},
        "settings.values": {"body": inner_text(VALUES), "sig": SEALED_LINK["sig"]},
        "settings.changed": {"body": inner_text(VALUES), "sig": SEALED_LINK["sig"]},
        "settings.set.result": {"state": "applied", "value": False},
        "settings.action.result": {"state": "done", "message": "已是最新版本"},
        "confirm.answer.result": {"confirmId": "card-1", "state": "approved"},
        "confirm.answer": {"confirmId": "card-1", "decision": "approve", "sig": SEALED_LINK["sig"]},
        "settings.get": {"ids": ["messaging.loop_guard"]},
        "settings.set": {"id": "messaging.loop_guard", "rowId": "", "valueJson": "false", "sig": SEALED_LINK["sig"]},
        "settings.action": {"actionId": "updates.check", "rowId": "", "argsJson": "{}", "sig": SEALED_LINK["sig"]},
    }
    for kind, fields in plain.items():
        slug = kind.replace(".", "-")
        altered(f"unsealed-{slug}", kind, dict(frame_of(kind), **fields), "plaintext_downgrade")
        altered(f"unsealed-{slug}-not-pinned", kind, dict(frame_of(kind), **fields), "e2e_required",
                dict(state_for(kind), pinned=False), "never taken unsealed, whether or not the sender's key is known")
        mixed = {k: v for k, v in fields.items() if k != "sig"} or {"sig": fields["sig"]}
        altered(f"sealed-{slug}-with-a-plain-field", kind, dict(good[kind], **mixed), "plaintext_downgrade")
    for kind in STATE_RESULTS:
        slug = kind.replace(".", "-")
        refusal = {k: v for k, v in frame_of(kind).items() if k != "at"}
        refusal.update(state="refused", reason="e2e_required")
        altered(f"refusal-{slug}", kind, refusal, "refused_unsealed", waiting, "a reason code and nothing else")
        altered(f"refusal-{slug}-not-asked", kind, refusal, "unexpected", plain_state)
        altered(f"refusal-{slug}-other-reason", kind, dict(refusal, reason="read_only"), "plaintext_downgrade", waiting)
        altered(f"refusal-{slug}-with-text", kind, dict(refusal, message="x"), "plaintext_downgrade", waiting)
    for kind in VIEW_ANSWERS:
        refusal = {k: v for k, v in frame_of(kind).items() if k != "at"}
        altered(f"refusal-{kind.replace('.', '-')}", kind, dict(refusal, error="e2e_required"), "refused_unsealed", waiting,
                "a reason code and nothing else")
        altered(f"sealed-{kind.replace('.', '-')}-with-a-plain-error", kind, dict(good[kind], error="e2e_required"),
                "plaintext_downgrade")
    altered("refusal-settings-set-result-no-phone-id", "settings.set.result",
            {"type": "mobile.settings.set.result", "deviceId": DEVICE_ID, "reqId": "req-1", "state": "refused",
             "reason": "e2e_required"}, "refused_unsealed", waiting, "as the relay hands it to the phone")
    altered("settings-set-with-the-relays-locale", "settings.set", dict(good["settings.set"], locale="zh-Hant-TW"), "ok",
            note="the relay adds phoneId, and locale when it knows it: neither is content")
    altered("settings-set-result-after-a-refusal", "settings.set.result", good["settings.set.result"], "ok",
            dict(waiting, refused=["req-1"]), "the sealed result counts, whatever an unsealed refusal said before it")

    return {
        "version": 1,
        "note": "測試專用固定種子推導的金鑰，非真實金鑰（Test-only keys derived from fixed public seed labels; "
                "never real keys). The seal is mobile-e2e-v1.json's. Generated by "
                "backend/scripts/gen_mobile_e2e_settings_vectors.py; do not edit by hand.",
        "conventions": {
            "now": NOW,
            "kind": "the frame's type without \"mobile.\"",
            "aad": "mobile-e2e-v1.json's ten lines; workspace and paneName are \"\" (their lines are sha256hex(\"\")); "
                   "the id line is confirmId for confirm, \"\" for settings.changed, reqId otherwise; the last line is "
                   "expiresAt in decimal for confirm, \"\" otherwise",
            "receive": "the frame as the recipient gets it; deviceId and phoneId stand for the values the recipient "
                       "itself holds: the relay takes phoneId off what it hands a phone, and adds phoneId (and "
                       "locale) to what it hands the computer",
            "serverChecks": "ct lengths. A relay that counts only the whole frame (16 KiB, 256 KiB for the catalog) "
                            "passes the accept:false ones; they hold for a relay that checks ct too. The recipient "
                            "refuses them either way",
            "state.pinned": "the recipient has the sender's E2E key pinned",
            "state.waiting": "reqIds the phone still waits on; one refused unsealed stays among them",
            "state.refused": "reqIds an unsealed refusal came for",
            "state.rev": "the highest rev the phone took",
            "state.seen": "replay keys the computer already took, without the phoneId",
            "state.cards": "open cards on the computer: the phone each went to, expiresAt and the inner as sent",
            "order": "to the phone: unsealed refusal, downgrade, format, kid, signature, open, clock, then rev or reqId. "
                     "To the computer: downgrade, format, kid, signature, open, then for confirm.answer its fields, "
                     "card, selected and confirmDigest, then clock and replay (settings.get: clock only)",
            "open": "ok | refused_unsealed (nothing is known: never shown as not done, never sent again by itself) | unexpected | old_rev | "
                    "plaintext_downgrade | e2e_required | bad_signature | e2e_stale_key | e2e_open_failed | "
                    "bad_request | gone | changed | stale | replay",
        },
        "limits": {
            "innerMax": {k: e2e.INNER_MAX[k] for k in e2e.SETTINGS_KINDS},
            "ctCharsMax": {k: e2e.ct_chars_max(k) for k in e2e.SETTINGS_KINDS},
            "frameMax": FRAME_MAX,
        },
        "keys": base.keys_block(),
        "cases": cases,
        "serverChecks": server_checks(good),
    }


def server_checks(good: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Size checks the relay runs; every frame at its limit fits FRAME_MAX,
    with ids of 64 characters."""
    out = []
    for kind in e2e.SETTINGS_KINDS:
        limit = e2e.ct_chars_max(kind)
        at_limit = limit - 1 if limit % 4 == 1 else limit
        over = limit + 2 if (limit + 1) % 4 == 1 else limit + 1
        frame = {k: "x" * 64 if k.endswith("Id") else v for k, v in good[kind].items()}
        frame["e2e"] = dict(frame["e2e"], ct="A" * at_limit)
        size = len(json.dumps(frame).encode("utf-8"))
        if size > FRAME_MAX[kind]:
            raise SystemExit(f"{kind}: {size} bytes at the limit, over the relay's {FRAME_MAX[kind]}")
        rest = {k: v for k, v in good[kind]["e2e"].items() if k != "ct"}
        for name, chars, accept in (("at-limit", at_limit, True), ("over-limit", over, False)):
            entry = {"name": f"{kind.replace('.', '-')}-ct-{name}", "type": f"mobile.{kind}", "e2e": rest,
                     "ctGen": {"zeroBytes": chars * 3 // 4}, "ctChars": chars, "accept": accept}
            if not accept:
                entry["reason"] = "too_large"
            out.append(entry)
    return out


def render() -> str:
    data = build()
    base.assert_seed_derived(data)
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
    OUT.write_text(text, encoding="utf-8")
    print(f"wrote {OUT.relative_to(base.ROOT)} ({len(text.encode('utf-8'))} bytes, {len(json.loads(text)['cases'])} cases)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
