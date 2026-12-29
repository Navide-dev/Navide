"""Confirmation cards and settings go to a phone sealed, or not at all, and an
unsealed or altered frame from a phone changes nothing (protocol.md "Sealed
cards and settings"; vectors: apps/docs/mobile/vectors/mobile-e2e-settings-v1.json).

The vectors' keys come from public seed labels and the other keys are generated
per test; nothing here is a real credential.
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from agent_team_backend import app, change_gate, mobile_e2e, mobile_e2e_state, mobile_pairing, mobile_settings
from agent_team_backend import mobile_gate_cards, mobile_settings_lists, prompt_skills, share_links
from agent_team_backend import settings_changes as changes

from . import mobile_sealed_phone
from .test_mobile_gate_cards import _gate_cards, _request, gate  # noqa: F401 - gate is a fixture
from .test_mobile_settings import (  # noqa: F401 - env, link and phone_key are fixtures
    DEVICE, OTHER, PHONE, SEALED_VERBS, _action_frame, _answer_frame, _get_frame, _sent, _set_frame, _trust, _value,
    env, link, phone_key,
)

ALERTS = "agentTeam.resources.alerts"
POLICY = "quota_failover.policy"
VECTORS = Path(__file__).resolve().parents[2] / "apps/docs/mobile/vectors/mobile-e2e-settings-v1.json"
DATA = json.loads(VECTORS.read_text("utf-8"))
KEYS = DATA["keys"]


def _raw(link, verb: str) -> list[dict]:
    return [p for t, p in link.sent if t == verb]


def _pane() -> dict[str, Any]:
    return {"kind": "pane", "pane": "lead"}


def _unkeyed(phone_id: str) -> Ed25519PrivateKey:
    """Trusted, but its end-to-end key never came."""
    key = Ed25519PrivateKey.generate()
    raw = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    mobile_pairing.add_trusted(phone_id, "Pixel", mobile_pairing.b64url(raw), mobile_pairing.new_pairing_id())
    return key


# ── the shared vectors ────────────────────────────────────────────────────


@pytest.mark.parametrize("case", [c for c in DATA["cases"] if "ephPrivHex" in c and "expect" in c],
                         ids=lambda c: c["name"])
def test_seal_matches_the_vectors_byte_for_byte(case: dict[str, Any]) -> None:
    f, kind = case["frame"], case["kind"]
    d2p = case["direction"] == "d2p"
    header = mobile_e2e.settings_header(
        kind, f["deviceId"], f["phoneId"], f["confirmId"] if kind == "confirm" else f.get("reqId", ""),
        f["at" if d2p else "sentAt"], str(f["expiresAt"]) if kind == "confirm" else "")
    gen = case.get("innerGen")
    inner = case["innerUtf8"] if gen is None else gen["prefix"] + gen["repeat"] * gen["count"] + gen["suffix"]
    signer = "desktop" if d2p else "phone"
    if case["name"].endswith("-sig-other-key"):
        signer = "other"  # signed by a key that is not the sender's, to be refused when opened
    sign = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(KEYS[f"{signer}SignSeedHex"]))
    sealed = mobile_e2e.seal(
        header, inner, mobile_e2e.strict_b64url(KEYS[f"{case['recipient']}EncPub"]), sign.sign,
        eph_private=bytes.fromhex(case["ephPrivHex"]), nonce=mobile_e2e.strict_b64url(case["nonceB64u"]))
    assert sealed.trace["aadUtf8"] == case["expect"]["aadUtf8"] and sealed.trace["info"] == case["expect"]["info"]
    assert (sealed.e2e.get("sig") or sealed.sig) == case["expect"]["sig"]


@pytest.fixture
def vector_link(link, monkeypatch):
    """This computer with the vectors' keys and both their phones, at their time."""
    doc_now = DATA["conventions"]["now"]
    desktop = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(KEYS["desktopSignSeedHex"]))
    monkeypatch.setattr(mobile_e2e_state, "desktop_keys",
                        lambda: {KEYS["desktopEncKid"]: bytes.fromhex(KEYS["desktopEncPrivHex"])})
    monkeypatch.setattr(mobile_e2e_state, "sign", desktop.sign)
    monkeypatch.setattr(time, "time", lambda: doc_now / 1000)
    link._device_id = KEYS["deviceId"]
    # What a frame asks for is not what is tested here: nothing is looked up or run.
    for lookup in ("list_by_id", "item_by_id", "action_by_id"):
        monkeypatch.setattr(mobile_settings, lookup, lambda _id: None)

    async def approved(*_args: Any) -> tuple[str, str]:
        return "approved", ""

    monkeypatch.setattr(link._mobile_settings, "_gate_answer", approved)
    return link


@pytest.mark.parametrize("case", [c for c in DATA["cases"] if c.get("recipient") == "desktop" and "receive" in c],
                         ids=lambda c: c["name"])
async def test_this_computer_takes_the_vectors_frames_as_they_say(vector_link, case: dict[str, Any]) -> None:
    link, state, want = vector_link, case["state"], case["open"]
    ms = link._mobile_settings
    for phone_id, signer in ((KEYS["phoneId"], "phone"), (KEYS["phone2Id"], "other")):
        mobile_pairing.add_trusted(phone_id, "Pixel", KEYS[f"{signer}SignPub"], mobile_pairing.new_pairing_id())
        if state["pinned"]:
            enc_key, sign = KEYS["phoneEncPub"], Ed25519PrivateKey.from_private_bytes(
                bytes.fromhex(KEYS[f"{signer}SignSeedHex"]))
            message = mobile_e2e.phone_enc_key_message(KEYS["deviceId"], phone_id, enc_key, 1)
            fields = {"e2e": 1, "encKey": enc_key, "encKeyAt": 1, "encKeySig": mobile_e2e.b64url(sign.sign(message))}
            assert mobile_e2e_state.record_phone_enc_key(KEYS["deviceId"], phone_id, fields) == mobile_e2e.OK
    for key in state.get("seen", []):
        kind, _, rest = key.partition(":")
        assert mobile_pairing.check_fresh(state["now"], f"{kind}:{KEYS['phoneId']}:{rest}") == ""
    for confirm_id, held in state.get("cards", {}).items():
        inner = held["inner"]
        ms.cards[confirm_id] = mobile_settings.Card(
            confirm_id=confirm_id, title=inner["title"], body=inner["body"], items=inner["items"],
            expires_at=held["expiresAt"], phone_id=held["phoneId"], destructive=inner.get("destructive", False),
            gate_id="req" if confirm_id.startswith("gate:") else "", gate_items={i["id"]: "x" for i in inner["items"]},
            wording={k: inner[k] for k in mobile_pairing.CONFIRM_WORDING_KEYS if k in inner})
    frame = {k: v for k, v in case["receive"].items() if k != "type"}
    handler = {"settings.get": ms.on_get, "settings.set": ms.on_set, "settings.action": ms.on_action,
               "confirm.answer": ms.on_confirm_answer}[case["kind"]]
    await handler(frame)
    [(verb, reply)] = [m for m in link.sent  # not how a card ended
                       if m[0] != "mobile.confirm.cleared" and m[1].get("reqId") not in state.get("cards", {})]
    kind = verb.removeprefix("mobile.")
    if want in (mobile_e2e.E2E_REQUIRED, mobile_e2e.PLAINTEXT_DOWNGRADE):
        said = reply  # the one answer that goes unsealed
        assert set(reply) <= {"phoneId", "deviceId", "reqId", "state", "reason", "error"}
    else:
        assert set(reply) <= {"phoneId", "deviceId", "reqId", "at", "e2e"}
        raw = bytes.fromhex(KEYS["phoneEncPrivHex"])
        header = mobile_e2e.settings_header(kind, KEYS["deviceId"], reply["phoneId"], reply["reqId"], reply["at"])
        opened = mobile_e2e.open_sealed(header, reply["e2e"], {KEYS["phoneEncKid"]: raw},
                                        mobile_e2e.strict_b64url(KEYS["desktopSignPub"]))
        assert opened.reason == mobile_e2e.OK
        said = opened.inner
    got = said.get("error") or said.get("reason") or said.get("state") or "ok"
    # An accepted change stops at "unknown" here: the setting is not looked up.
    assert got == want if want != "ok" else got in ("ok", "unknown", "approved", "rejected"), said


# ── nothing readable goes out ─────────────────────────────────────────────


async def test_everything_a_phone_shows_goes_out_sealed(link, phone_key) -> None:
    ms = link._mobile_settings
    await ms.push_changes()  # baseline
    await ms.on_list({"reqId": "l-1", "phoneId": PHONE, "deviceId": DEVICE, "locale": "en-US"})
    await ms.on_get(_get_frame(phone_key, [ALERTS]))
    await ms.on_set(_set_frame(phone_key, ALERTS, "false"))
    await ms.push_changes()
    await ms.on_action(_action_frame(phone_key, "no.such"))
    await ms.on_set(_set_frame(phone_key, POLICY, '"auto"', req_id="r-2"))
    card = _sent(link, "mobile.confirm")[-1]
    await ms.on_confirm_answer(_answer_frame(phone_key, card, "approve"))
    await ms.drain()
    # The share list on the phone is asked of the server with an empty frame, which goes to no phone.
    assert [m for m in link.sent if not m[0].startswith("mobile.") and m != ("links.list", {})] == []
    assert {t for t, _ in link.sent if t.startswith("mobile.")} == {*SEALED_VERBS, "mobile.confirm.cleared"}
    for verb, frame in link.sent:
        if verb in SEALED_VERBS:
            assert "e2e" in frame, verb
            _sent(link, verb)  # opens, and carries nothing else (opened_settings)


# ── no key, or an old server ──────────────────────────────────────────────


@pytest.mark.parametrize("why", ["no-key", "old-server"])
async def test_without_a_key_nothing_is_sent_and_nothing_is_done(gate, link, why: str) -> None:
    key = _unkeyed(PHONE) if why == "no-key" else _trust(PHONE)
    link._server_mobile_e2e = why == "no-key"
    ms = link._mobile_settings
    await _request([])
    out = await changes.propose(POLICY, "auto", actor=_pane(), reason="r")
    await ms.push_changes()
    app.ui_settings_store.set({"agentTeam.loopFailoverResume": True})
    await ms.push_changes()
    assert link.sent == []
    # Both requests still wait in the window.
    assert out["status"] == "needs-user" and len(changes.requests.pending()) == 1
    assert len(change_gate.requests.pending()) == 1
    # A phone waiting for an answer gets a reason code alone.
    card = {"confirmId": "c", "title": "t", "body": "b", "items": [], "expiresAt": 1}
    await ms.on_list({"reqId": "l-1", "phoneId": PHONE, "deviceId": DEVICE})
    await ms.on_get(_get_frame(key, [ALERTS]))
    await ms.on_set(_set_frame(key, ALERTS, "false"))
    await ms.on_action(_action_frame(key, "updates.check"))
    await ms.on_confirm_answer(_answer_frame(key, card, "approve"))
    ids = {"phoneId": PHONE}
    refused = {"state": "refused", "reason": "e2e_required"}
    assert link.sent == [
        ("mobile.settings.catalog", {**ids, "reqId": "l-1", "deviceId": DEVICE, "error": "e2e_required"}),
        ("mobile.settings.values", {**ids, "reqId": "g-1", "deviceId": DEVICE, "error": "e2e_required"}),
        ("mobile.settings.set.result", {**ids, "reqId": "r-1", **refused}),
        ("mobile.settings.action.result", {**ids, "reqId": "a-1", **refused}),
        ("mobile.confirm.answer.result", {**ids, "reqId": "c-1", **refused}),
    ]
    assert await _value(ALERTS) is True


async def test_an_unsealed_change_is_not_made(link, phone_key) -> None:
    sent_at = int(time.time() * 1000)
    message = mobile_pairing.settings_set_message("r-1", PHONE, DEVICE, ALERTS, "", sent_at, "false")
    plain = {"reqId": "r-1", "phoneId": PHONE, "deviceId": DEVICE, "id": ALERTS, "rowId": "", "valueJson": "false",
             "sentAt": sent_at, "sig": mobile_pairing.b64url(phone_key.sign(message))}
    await link._mobile_settings.on_set(plain)
    # A plain field beside the sealed ones is no better.
    await link._mobile_settings.on_set({**_set_frame(phone_key, ALERTS, "false", req_id="r-2"), "valueJson": "false"})
    assert [r["reason"] for r in _raw(link, "mobile.settings.set.result")] == ["plaintext_downgrade"] * 2
    assert await _value(ALERTS) is True


async def test_nothing_is_taken_while_the_trusted_list_is_unreadable(link, phone_key, monkeypatch) -> None:
    frame = _set_frame(phone_key, ALERTS, "false")

    def unreadable(_phone_id: str, strict: bool = False) -> dict[str, Any] | None:
        assert strict
        raise mobile_pairing.TrustStoreUnreadable("x", corrupt=True)

    with monkeypatch.context() as m:
        m.setattr(mobile_pairing, "trusted_phone", unreadable)
        await link._mobile_settings.on_set(frame)
    assert link.sent == [] and await _value(ALERTS) is True


# ── a key that comes later ────────────────────────────────────────────────


async def test_a_phone_gets_the_waiting_cards_once_its_key_comes(gate, link, phone_key) -> None:
    late = _unkeyed(OTHER)
    await _request([])
    await changes.propose(POLICY, "auto", actor=_pane(), reason="r")
    assert {c["phoneId"] for c in _sent(link, "mobile.confirm")} == {PHONE}
    link.sent.clear()
    await link._on_mobile_phone_enc_key({"phoneId": OTHER, **mobile_sealed_phone.key_fields(OTHER, late)})
    await link._mobile_settings.on_phone_key(OTHER)
    await link._mobile_settings.drain()
    cards = {c["confirmId"]: c for c in _sent(link, "mobile.confirm")}
    # Both kinds, to that phone alone.
    assert len(cards) == 2 and {c["phoneId"] for c in cards.values()} == {OTHER}
    assert sorted(c.startswith("gate:") for c in cards) == [False, True]


async def test_a_new_key_seals_the_open_card_again(gate, link, phone_key) -> None:
    await _request([])
    [card] = _gate_cards(link)
    before = _raw(link, "mobile.confirm")[-1]
    link.sent.clear()
    await link._on_mobile_phone_enc_key({"phoneId": PHONE, **mobile_sealed_phone.key_fields(PHONE, phone_key, 1)})
    await link._mobile_settings.on_phone_key(PHONE)
    again = _raw(link, "mobile.confirm")[-1]
    assert again["e2e"]["kid"] != before["e2e"]["kid"]
    assert mobile_sealed_phone.opened_settings("confirm", again) == card  # the same card, the same confirmId
    assert len(link._mobile_settings.cards) == 1


@pytest.mark.parametrize("kind", ["setting", "gate"])
async def test_a_request_decided_between_two_phones_sends_no_second_card(gate, link, phone_key, monkeypatch,
                                                                         kind: str) -> None:
    _trust(OTHER, "iPad")
    carry = link._carry

    async def decided_meanwhile(msg_type: str, payload: dict) -> dict:
        if msg_type == "mobile.confirm":
            if kind == "gate":
                change_gate.requests.pending()[0].status = "rejected"
            else:
                changes.requests._records[changes.requests.pending()[0]["approval_id"]]["status"] = "rejected"
        return await carry(msg_type, payload)

    monkeypatch.setattr(link, "_carry", decided_meanwhile)
    if kind == "gate":
        await _request([])
    else:
        await changes.propose(POLICY, "auto", actor=_pane(), reason="r")
    [card] = _raw(link, "mobile.confirm")
    assert [c["confirmId"] for c in _raw(link, "mobile.confirm.cleared")] == [card["confirmId"]]
    assert link._mobile_settings.cards == {}


# ── how a card ended ──────────────────────────────────────────────────────

OUTCOMES = ("approved", "rejected", "expired", "decided_elsewhere")


def _open_card(link, confirm_id: str = "card-1") -> mobile_settings.Card:
    card = mobile_settings.Card(confirm_id=confirm_id, title="t", body="b", items=[], phone_id=PHONE,
                                expires_at=int(time.time() * 1000) + 60_000)
    link._mobile_settings.cards[confirm_id] = card
    return card


async def test_how_a_card_ended_goes_sealed_then_that_it_ended(link, phone_key) -> None:
    lengths = set()
    for n, outcome in enumerate(OUTCOMES):
        link.sent.clear()
        await link._mobile_settings.clear(_open_card(link, f"card-{n}"), outcome)
        await link._mobile_settings.drain()
        [(first, sealed), (second, ended)] = link.sent
        assert (first, second) == ("mobile.confirm.answer.result", "mobile.confirm.cleared")
        assert set(sealed) == {"phoneId", "reqId", "at", "e2e"} and ended == {"confirmId": f"card-{n}"}
        read = mobile_sealed_phone.opened_settings("confirm.answer.result", sealed)
        assert read == {"phoneId": PHONE, "reqId": f"card-{n}", "confirmId": f"card-{n}", "state": "cleared",
                        "reason": outcome, "pad": " " * (17 - len(outcome))}
        assert outcome not in json.dumps(link.sent)
        lengths.add(len(json.dumps(sealed)))
    assert len(lengths) == 1  # the length does not tell which


@pytest.mark.parametrize("why", ["no-key", "unpaired", "refused"])
async def test_a_card_ends_even_when_its_outcome_cannot_go(link, why: str) -> None:
    if why == "no-key":
        _unkeyed(PHONE)
    elif why == "refused":
        _trust(PHONE)
        link.replies["mobile.confirm.answer.result"] = {"ok": False, "error": {"code": "BAD_REQUEST", "message": "x"}}
    for outcome in OUTCOMES:
        link.sent.clear()
        await link._mobile_settings.clear(_open_card(link), outcome)
        await link._mobile_settings.drain()
        assert link.sent[-1] == ("mobile.confirm.cleared", {"confirmId": "card-1"})
        assert [t for t, _ in link.sent[:-1]] == (["mobile.confirm.answer.result"] if why == "refused" else [])
        assert outcome not in json.dumps(link.sent)


async def test_a_card_ends_only_after_the_last_try_of_its_outcome(link, phone_key, monkeypatch) -> None:
    monkeypatch.setattr(mobile_settings, "PUSH_BACKOFF_S", (0.0,))
    carry, offline = link._carry, [{"ok": False, "error": {"code": "LINK_OFFLINE", "message": "x"}}]

    async def flaky(msg_type: str, payload: dict) -> dict:
        reply = await carry(msg_type, payload)
        return offline.pop() if offline else reply

    monkeypatch.setattr(link, "_carry", flaky)
    await link._mobile_settings.clear(_open_card(link), "rejected")
    await link._mobile_settings.drain()
    result = "mobile.confirm.answer.result"
    assert [t for t, _ in link.sent] == [result, result, "mobile.confirm.cleared"]


async def test_what_a_phone_approves_waits_for_the_outcome_but_not_for_the_card_to_end(link, phone_key,
                                                                                    monkeypatch) -> None:
    monkeypatch.setattr(mobile_settings, "PUSH_BACKOFF_S", (0.0,))
    ms, carry, events = link._mobile_settings, link._carry, []
    ending, release = asyncio.Event(), asyncio.Event()

    async def stuck_ending(msg_type: str, payload: dict) -> dict:
        events.append(msg_type)
        if msg_type != "mobile.confirm.cleared":
            return await carry(msg_type, payload)
        ending.set()
        await release.wait()
        # Fails once more before it goes.
        if events.count(msg_type) == 1:
            return {"ok": False, "error": {"code": "LINK_OFFLINE", "message": "x"}}
        return await carry(msg_type, payload)

    async def run(_ctx: mobile_settings.ActionContext) -> tuple[str, str, str]:
        events.append("run")
        return "done", "", ""

    monkeypatch.setattr(link, "_carry", stuck_ending)
    card = _open_card(link)
    card.action = mobile_settings.Action("x", "", "b", run)
    card.context = mobile_settings.ActionContext(phone_id=PHONE, lang="en-US", row_id="", args={})
    shown = {"confirmId": card.confirm_id, "expiresAt": card.expires_at, **card.content()}
    result = "mobile.confirm.answer.result"
    # Done and answered while the card's end still hangs.
    await asyncio.wait_for(ms.on_confirm_answer(_answer_frame(phone_key, shown, "approve")), 5)
    await asyncio.wait_for(ending.wait(), 5)
    assert events[:2] == [result, "run"] and events.count("run") == 1
    assert [r["state"] for r in _sent(link, result)] == ["approved"]
    # The same card again, its end still on its way: nothing runs twice.
    await ms.on_confirm_answer(_answer_frame(phone_key, shown, "approve", req_id="c-2"))
    assert _sent(link, result)[-1]["state"] == "gone" and events.count("run") == 1
    release.set()
    await ms.drain()
    assert events.count("mobile.confirm.cleared") == 2 and events.count("run") == 1
    assert _raw(link, "mobile.confirm.cleared") == [{"confirmId": card.confirm_id}]


# ── too large to seal ─────────────────────────────────────────────────────


async def test_a_view_that_does_not_fit_says_so(link, phone_key, monkeypatch) -> None:
    async def long_values(*_args: Any) -> list[dict[str, Any]]:
        return [{"id": ALERTS, "value": "x" * 12_000, "writable": True}]

    monkeypatch.setattr(mobile_settings, "read_values", long_values)
    await link._mobile_settings.on_get(_get_frame(phone_key, [ALERTS]))
    assert _sent(link, "mobile.settings.values") == [
        {"phoneId": PHONE, "reqId": "g-1", "deviceId": DEVICE, "error": "too_large"}]
    assert "e2e" in _raw(link, "mobile.settings.values")[0]


async def test_a_result_that_does_not_fit_keeps_its_state(link, phone_key, monkeypatch) -> None:
    async def applied(*_args: Any) -> dict[str, Any]:
        return {"state": "applied", "value": "x" * 12_000}

    monkeypatch.setattr(link._mobile_settings, "_set", applied)
    await link._mobile_settings.on_set(_set_frame(phone_key, ALERTS, "false"))
    assert _sent(link, "mobile.settings.set.result") == [{"phoneId": PHONE, "reqId": "r-1", "state": "applied"}]


async def test_a_card_that_does_not_fit_stays_in_the_window(gate, link, phone_key, caplog) -> None:
    # A name is cut short on a card, so what is said under each name fills it up.
    await _request([], [{"id": f"job-{n}", "label": "每晚備份" * 40, "detail": {"text_lines": ["每晚備份" * 40]}}
                        for n in range(mobile_gate_cards.ITEMS_MAX)])
    assert _gate_cards(link) == [] and link._mobile_settings.cards == {}
    assert "mobile.confirm not sent to a phone: TOO_LARGE" in caplog.text
    assert len(change_gate.requests.pending()) == 1


async def test_each_part_of_a_long_change_has_a_higher_rev(link, phone_key, monkeypatch) -> None:
    ms = link._mobile_settings
    values = {"v": "a"}

    async def many(*_args: Any) -> list[dict[str, Any]]:
        return [{"id": f"s-{n}", "value": values["v"] * 4_000, "writable": True} for n in range(6)]

    monkeypatch.setattr(mobile_settings, "read_values", many)
    await ms.push_changes()  # baseline
    values["v"] = "b"
    await ms.push_changes()
    parts = _sent(link, "mobile.settings.changed")
    revs = [p["rev"] for p in parts]
    assert len(parts) > 1 and revs == sorted(set(revs)) and revs[-1] == ms.rev == mobile_settings._stored_rev()
    assert [i["id"] for p in parts for i in p["items"]] == [f"s-{n}" for n in range(6)]


@pytest.mark.parametrize("lang", sorted(prompt_skills.LANGUAGES))
async def test_a_catalog_with_long_lists_fits(link, phone_key, monkeypatch, lang: str) -> None:
    accounts = [{"id": f"p{n}", "agentKey": "claude", "name": f"團隊帳號 {n} " + "名" * 20} for n in range(40)]
    monkeypatch.setattr(app, "cli_profiles_store", SimpleNamespace(list=lambda: {
        "profiles": accounts, "defaults": {}, "defaultNames": {}, "paneDefaults": {}, "slotOrder": {},
        "homeOwners": {}}), raising=False)

    async def client() -> object:
        return object()

    async def list_links(_client: Any) -> list[dict]:
        return [{"linkId": f"link-{n}", "title": "上線計畫" * 10, "pane": "lead", "expiresAt": 4_102_444_800_000,
                 "active": True} for n in range(100)]

    monkeypatch.setattr(mobile_settings_lists, "_share_client", client)
    monkeypatch.setattr(share_links, "list_links", list_links)
    sections = await mobile_settings.build_catalog(lang)
    size = len(json.dumps({"rev": link._mobile_settings.rev, "sections": sections}, ensure_ascii=False,
                          separators=(",", ":")).encode("utf-8"))
    print(f"catalog {lang}: {size} bytes")
    rows = {i["id"]: len(i["rows"]) for s in sections for g in s["groups"] for i in g["items"] if "rows" in i}
    assert rows["cli_profiles"] >= 40 and rows["share.links"] == 100
    assert size <= mobile_e2e.INNER_MAX["settings.catalog"]
