"""A paired phone viewing and changing this computer's settings
(apps/docs/mobile/protocol.md, "Settings (v2)"): signatures (shared vectors),
the catalog and its labels, tiers, Guard refused, confirmation cards both
ways, the phone's language, and the phone's dispatch status.

Phone keys are generated per test or taken from the shared vectors' fake
seed; nothing here is a real credential.
"""

from __future__ import annotations

import asyncio
import json
import secrets
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from agent_team_backend import agent_messaging, app, change_gate_text, credentials_scan, mobile_pairing, mobile_settings
from agent_team_backend import mobile_settings_lists, prompt_skills, server_link, webhook_triggers, webhook_ws
from agent_team_backend import settings_changes as changes
from agent_team_backend import settings_registry as reg
from agent_team_backend.agent_message_log import AgentMessageLog
from agent_team_backend.db import Database
from agent_team_backend.guard import runtime as guard_runtime
from agent_team_backend.guard.store import GuardStore
from agent_team_backend.guard.terminal_policy import CATEGORY_IDS, DEFAULT_OFF
from agent_team_backend.mcp_server import auth as mcp_auth
from agent_team_backend.mcp_server import server as mcp
from agent_team_backend.ui_settings import UiSettingsStore

DEVICE = "dev-mine"
PHONE = "ph-1"
OTHER = "ph-2"
VECTORS = Path(__file__).resolve().parents[2] / "apps/android/app/src/test/resources/settings-signing-vectors.json"


# ── shared signing vectors ────────────────────────────────────────────────


def _vector_cases() -> list[dict[str, Any]]:
    return json.loads(VECTORS.read_text("utf-8"))["cases"]


@pytest.mark.parametrize("case", _vector_cases(), ids=lambda c: c["name"])
def test_every_shared_vector_verifies(case: dict[str, Any]) -> None:
    i = case["inputs"]
    if case["kind"] == "set":
        message = mobile_pairing.settings_set_message(
            i["reqId"], i["phoneId"], i["deviceId"], i["id"], i["rowId"], i["sentAt"], i["valueJson"])
    elif case["kind"] == "action":
        message = mobile_pairing.settings_action_message(
            i["reqId"], i["phoneId"], i["deviceId"], i["actionId"], i["rowId"], i["sentAt"], i["argsJson"])
    elif case["kind"] == "shareSeal":
        return  # opened in test_the_sealed_share_vector_opens_with_the_phones_key
    elif case["kind"] == "unpair":
        message = mobile_pairing.unpair_message(i["reqId"], i["phoneId"], i["deviceId"], i["pairingId"], i["sentAt"])
    elif case["kind"] == "view":
        message = mobile_pairing.settings_view_message(i["verb"], i["deviceId"], i["phoneId"], i["reqId"], i["body"])
        assert message.decode("utf-8") == case["message"]
        key = Ed25519PublicKey.from_public_bytes(mobile_pairing.from_b64url(case["publicKey"]))
        if case["valid"]:
            key.verify(mobile_pairing.from_b64url(case["signature"]), message)
        else:
            with pytest.raises(InvalidSignature):
                key.verify(mobile_pairing.from_b64url(case["signature"]), message)
        return
    else:
        digest = mobile_pairing.confirm_digest(i["title"], i["body"], i["items"], i["expiresAt"])
        assert digest == case["confirmDigest"]
        message = mobile_pairing.confirm_message(
            i["confirmId"], i["phoneId"], i["deviceId"], i["decision"], i["sentAt"], digest, i.get("selected"))
        assert case["kind"] == ("confirmPick" if "selected" in i else "confirm")
    assert message.decode("utf-8") == case["message"]
    key = Ed25519PublicKey.from_public_bytes(mobile_pairing.from_b64url(case["publicKey"]))
    key.verify(mobile_pairing.from_b64url(case["signature"]), message)


#: The shared vectors' bytes: the confirm card's display-only fields
#: (``destructive``, ``selectable``) never enter what is signed, so no new field
#: may need them changed (protocol.md "Confirmation cards").
VECTORS_SHA256 = "30493ee50c3e7ac3abbd6f6844a030463a80b4fe7bc890b1d00f80f91eb63320"


def test_the_shared_vectors_are_unchanged() -> None:
    import hashlib

    assert hashlib.sha256(VECTORS.read_bytes()).hexdigest() == VECTORS_SHA256


@pytest.mark.parametrize("case", [c for c in _vector_cases() if c["kind"] in ("confirm", "confirmPick")],
                         ids=lambda c: c["name"])
def test_a_destructive_card_signs_as_the_vectors(case: dict[str, Any]) -> None:
    i = case["inputs"]
    card = mobile_settings.Card(confirm_id=i["confirmId"], title=i["title"], body=i["body"], items=i["items"],
                                expires_at=i["expiresAt"], destructive=True)
    assert card.payload()["destructive"] is True
    assert card.digest() == case["confirmDigest"]
    message = mobile_pairing.confirm_message(
        i["confirmId"], i["phoneId"], i["deviceId"], i["decision"], i["sentAt"], card.digest(), i.get("selected"))
    assert message.decode("utf-8") == case["message"]
    key = Ed25519PublicKey.from_public_bytes(mobile_pairing.from_b64url(case["publicKey"]))
    key.verify(mobile_pairing.from_b64url(case["signature"]), message)


def test_a_card_says_destructive_only_when_it_is() -> None:
    card = mobile_settings.Card(confirm_id="c", title="t", body="b", items=[], expires_at=1)
    assert "destructive" not in card.payload()
    assert set(card.payload()) == {"confirmId", "title", "body", "items", "expiresAt"}


# ── fixtures ──────────────────────────────────────────────────────────────


@pytest.fixture
def env(tmp_path, monkeypatch):
    db = Database(tmp_path / "navide.db")
    ui = UiSettingsStore(path=tmp_path / "ui_settings.json", db=db)
    state = SimpleNamespace(main_window=True, window_events=[])

    async def broadcast_main_windows(event: dict) -> None:
        state.window_events.append(event)

    async def broadcast(event: dict, **_kwargs: Any) -> None:
        return None

    async def purge() -> None:
        return None

    policy = {"mode": "notify"}

    async def set_policy(mode: str) -> dict:
        policy["mode"] = mode
        return {}

    monkeypatch.setattr(app, "database", db)
    monkeypatch.setattr(app, "ui_settings_store", ui)
    monkeypatch.setattr(app, "agent_message_log", AgentMessageLog(db=db))
    monkeypatch.setattr(app, "purge_expired_messages", purge)
    monkeypatch.setattr(app, "broadcast_main_windows", broadcast_main_windows)
    monkeypatch.setattr(app, "broadcast", broadcast)
    monkeypatch.setattr(app, "has_main_window", lambda: state.main_window)
    monkeypatch.setattr(app, "quota_failover",
                        SimpleNamespace(policy_mode=lambda: policy["mode"], set_policy=set_policy), raising=False)
    monkeypatch.setattr(guard_runtime, "_store", GuardStore(db))

    async def no_scan(*, force: bool = False) -> dict:
        return {"ok": False}

    # The catalog's credentials count runs no real scan here.
    credentials_scan.set_service(SimpleNamespace(scan=no_scan, latest=no_scan))  # type: ignore[arg-type]
    changes._set_audit_for_test(changes.SettingsAudit(db))
    changes.requests._reset_for_test()
    mobile_pairing._reset_for_test()
    mobile_settings._reset_for_test()
    agent_messaging._reset_for_test()
    ui.set({"agent-team:language": "en-US"})
    yield state
    credentials_scan.set_service(None)
    changes._set_audit_for_test(None)
    changes.requests._reset_for_test()
    mobile_pairing._reset_for_test()
    mobile_settings._reset_for_test()
    agent_messaging._reset_for_test()


def _trust(phone_id: str, name: str = "Pixel") -> Ed25519PrivateKey:
    key = Ed25519PrivateKey.generate()
    raw = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    mobile_pairing.add_trusted(phone_id, name, mobile_pairing.b64url(raw), mobile_pairing.new_pairing_id())
    return key


@pytest.fixture
def phone_key(env) -> Ed25519PrivateKey:
    return _trust(PHONE)


@pytest.fixture
def link(env, monkeypatch):
    link = server_link.ServerLink(connect=lambda url: None, config_loader=lambda: None)
    link._device_id = DEVICE
    link._ws = object()
    link._authenticated = True
    link.sent = []  # type: ignore[attr-defined]
    link.replies = {}  # type: ignore[attr-defined]

    async def fake_carry(msg_type: str, payload: dict) -> dict:
        link.sent.append((msg_type, payload))  # type: ignore[attr-defined]
        return link.replies.get(msg_type, {"ok": True, "payload": {}})  # type: ignore[attr-defined]

    monkeypatch.setattr(link, "_carry", fake_carry)
    monkeypatch.setattr(server_link, "_link", link)
    async def settled_listener(event: str, record: dict) -> None:
        # The phones' pushes run in the background; most tests read what was
        # sent right after propose / decide, so they wait for them here.
        await server_link._on_settings_event(event, record)
        await link._mobile_settings.drain()

    monkeypatch.setattr(changes, "listeners", [settled_listener])
    yield link
    for card in list(link._mobile_settings.cards.values()):
        if card.timer is not None:
            card.timer.cancel()


VIEW_VERBS = ("mobile.settings.catalog", "mobile.settings.values", "mobile.settings.changed")


def _opened(verb: str, frame: dict) -> dict:
    """A signed view as the phone shows it: the signature checked against this
    computer's pairing key first, then the body opened over the envelope."""
    assert set(frame) == {"body", "sig", "deviceId", "phoneId", *(("reqId",) if verb != VIEW_VERBS[2] else ())}
    message = mobile_pairing.settings_view_message(verb, frame["deviceId"], frame["phoneId"], frame.get("reqId", ""),
                                                   frame["body"])
    desktop = Ed25519PublicKey.from_public_bytes(mobile_pairing.desktop_key_raw())
    desktop.verify(mobile_pairing.from_b64url(frame["sig"]), message)  # raises on mismatch
    return {**{k: v for k, v in frame.items() if k not in ("body", "sig")}, **json.loads(frame["body"])}


def _sent(link, verb: str) -> list[dict]:
    frames = [p for t, p in link.sent if t == verb]
    return [_opened(verb, f) for f in frames] if verb in VIEW_VERBS else frames


def _set_frame(key: Ed25519PrivateKey, item_id: str, value_json: str, *, req_id: str = "r-1",
               row_id: str = "", phone_id: str = PHONE, **overrides: Any) -> dict[str, Any]:
    frame = {"reqId": req_id, "phoneId": phone_id, "deviceId": DEVICE, "id": item_id, "rowId": row_id,
             "valueJson": value_json, "sentAt": int(time.time() * 1000)}
    frame.update(overrides)
    message = mobile_pairing.settings_set_message(
        frame["reqId"], frame["phoneId"], frame["deviceId"], frame["id"], frame["rowId"], frame["sentAt"],
        frame["valueJson"])
    frame.setdefault("sig", mobile_pairing.b64url(key.sign(message)))
    return frame


def _action_frame(key: Ed25519PrivateKey, action_id: str, *, req_id: str = "a-1", row_id: str = "",
                  args_json: str = "{}") -> dict[str, Any]:
    frame = {"reqId": req_id, "phoneId": PHONE, "deviceId": DEVICE, "actionId": action_id, "rowId": row_id,
             "argsJson": args_json, "sentAt": int(time.time() * 1000)}
    message = mobile_pairing.settings_action_message(
        req_id, PHONE, DEVICE, action_id, row_id, frame["sentAt"], args_json)
    frame["sig"] = mobile_pairing.b64url(key.sign(message))
    return frame


def _wording(card: dict[str, Any]) -> dict[str, Any]:
    """A confirm card's wording fields as the phone reads them (protocol.md "confirm-wording/v1")."""
    return {k: card[k] for k in mobile_pairing.CONFIRM_WORDING_KEYS if k in card}


def _answer_frame(key: Ed25519PrivateKey, card: dict[str, Any], decision: str, *, phone_id: str = PHONE,
                  req_id: str = "c-1") -> dict[str, Any]:
    sent_at = int(time.time() * 1000)
    digest = mobile_pairing.confirm_digest(card["title"], card["body"], card["items"], card["expiresAt"],
                                          _wording(card), card.get("destructive") is True)
    message = mobile_pairing.confirm_message(card["confirmId"], phone_id, DEVICE, decision, sent_at, digest)
    return {"reqId": req_id, "phoneId": phone_id, "deviceId": DEVICE, "confirmId": card["confirmId"],
            "decision": decision, "sentAt": sent_at, "sig": mobile_pairing.b64url(key.sign(message))}


async def _value(key: str) -> Any:
    spec = reg.lookup(key)
    assert spec is not None
    return await reg.read(spec)


# ── locale ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("tag", "lang"), [
    ("zh-Hant-TW", "zh-TW"), ("zh-TW", "zh-TW"), ("zh-HK", "zh-TW"), ("zh-Hant", "zh-TW"),
    ("zh-Hans-CN", "zh-CN"), ("zh-CN", "zh-CN"), ("zh-Hans", "zh-CN"),
    ("en-GB", "en-US"), ("ja", "ja-JP"), ("pt-PT", "pt-BR"), ("vi-VN", "vi-VN"),
    ("it-IT", ""), ("", ""), (None, ""), ("x" * 36, ""),
])
def test_a_phone_locale_maps_to_a_desktop_language(tag: Any, lang: str) -> None:
    assert mobile_settings.map_locale(tag) == lang


def test_prompts_follow_the_phones_only_when_they_agree() -> None:
    mobile_settings._reset_for_test()
    mobile_settings.set_phone_locale(PHONE, "zh-Hant-TW")
    assert mobile_settings.prompt_language([PHONE, OTHER], "en-US") == "zh-TW"  # OTHER never reported
    mobile_settings.set_phone_locale(OTHER, "zh-TW")
    assert mobile_settings.prompt_language([PHONE, OTHER], "en-US") == "zh-TW"
    mobile_settings.set_phone_locale(OTHER, "ja-JP")
    assert mobile_settings.prompt_language([PHONE, OTHER], "en-US") == "en-US"
    # A phone no longer trusted does not count.
    assert mobile_settings.prompt_language([PHONE], "en-US") == "zh-TW"
    mobile_settings._reset_for_test()


def test_the_labels_file_matches_the_renderer_locales() -> None:
    if not mobile_settings.LOCALES_DIR.is_dir():
        pytest.skip("no renderer locales in this checkout")
    stored = json.loads(mobile_settings.LABELS_PATH.read_text("utf-8"))
    assert stored == mobile_settings.build_labels(), (
        "regenerate: uv --project backend run python -m agent_team_backend.mobile_settings")


# ── catalog ───────────────────────────────────────────────────────────────


def _find(sections: list[dict], item_id: str) -> dict:
    for section in sections:
        for group in section["groups"]:
            for item in group["items"]:
                if item["id"] == item_id:
                    return item
    raise AssertionError(f"{item_id} not in the catalog")


async def test_the_catalog_is_worded_in_the_phones_language(link, phone_key) -> None:
    await link._mobile_settings.on_list({"reqId": "l-1", "phoneId": PHONE, "deviceId": DEVICE, "locale": "zh-Hant-TW"})
    zh = _sent(link, "mobile.settings.catalog")[-1]
    assert zh["phoneId"] == PHONE and zh["reqId"] == "l-1" and isinstance(zh["rev"], int)
    assert [s["id"] for s in zh["sections"]][0] == "general"
    policy = _find(zh["sections"], "quota_failover.policy")
    assert policy["label"] == "額度耗盡時的帳號切換" and policy["tier"] == "b" and policy["writable"]
    assert policy["options"][1] == {"value": "notify", "label": "通知我"}

    await link._mobile_settings.on_list({"reqId": "l-2", "phoneId": PHONE, "deviceId": DEVICE, "locale": "en-US"})
    en = _sent(link, "mobile.settings.catalog")[-1]
    assert _find(en["sections"], "quota_failover.policy")["label"] == "Account switch when quota runs out"
    alerts = _find(en["sections"], "agentTeam.resources.alerts")
    assert alerts["type"] == "bool" and alerts["tier"] == "a" and alerts["value"] is True
    guard = _find(en["sections"], "guard.enabled")
    assert guard == {"id": "guard.enabled", "label": "Guard master switch", "type": "state", "value": "On",
                     "writable": False, "tier": "c"}
    cap = _find(en["sections"], "agentTeam.resources.liveCliCap")
    assert cap["type"] == "limit" and cap["value"] == "auto" and [w["value"] for w in cap["words"]] == ["auto", "unlimited"]
    raw = [p for t, p in link.sent if t == "mobile.settings.catalog"][-1]
    # The frame as it travels, body escaped inside it, in the longest language.
    assert len(json.dumps(raw).encode()) < mobile_settings.CATALOG_MAX_BYTES


async def test_an_unknown_locale_falls_back_to_the_desktop_language(link, phone_key) -> None:
    app.ui_settings_store.set({"agent-team:language": "zh-TW"})
    await link._mobile_settings.on_list({"reqId": "l-1", "phoneId": PHONE, "deviceId": DEVICE, "locale": "it-IT"})
    sections = _sent(link, "mobile.settings.catalog")[-1]["sections"]
    assert _find(sections, "agentTeam.resources.alerts")["label"] == mobile_settings.text(
        "settings.limits.resource-alerts", "zh-TW")


async def test_an_untrusted_phone_gets_no_catalog(link) -> None:
    await link._mobile_settings.on_list({"reqId": "l-1", "phoneId": "stranger", "deviceId": DEVICE})
    assert _sent(link, "mobile.settings.catalog") == []


async def test_get_rereads_some_items(link, phone_key) -> None:
    await link._mobile_settings.on_get({"reqId": "g-1", "phoneId": PHONE, "deviceId": DEVICE,
                                        "ids": ["agentTeam.resources.alerts", "nope"]})
    values = _sent(link, "mobile.settings.values")[-1]
    assert values["items"] == [{"id": "agentTeam.resources.alerts", "value": True, "writable": True}]


async def test_a_change_anywhere_is_pushed(link, phone_key) -> None:
    ms = link._mobile_settings
    await ms.push_changes()  # baseline
    rev = ms.rev
    app.ui_settings_store.set({"agentTeam.resources.alerts": False})
    await ms.push_changes()
    changed = _sent(link, "mobile.settings.changed")
    assert changed[-1]["rev"] > rev
    assert changed[-1]["items"] == [{"id": "agentTeam.resources.alerts", "value": False, "writable": True}]
    assert changed[-1]["phoneId"] == PHONE


# ── set: checks and tiers ─────────────────────────────────────────────────


def _results(link) -> list[dict]:
    return _sent(link, "mobile.settings.set.result")


async def test_tier_a_is_applied(link, phone_key) -> None:
    await link._mobile_settings.on_set(_set_frame(phone_key, "agentTeam.resources.alerts", "false"))
    assert _results(link)[-1] == {"phoneId": PHONE, "reqId": "r-1", "state": "applied", "value": False}
    assert await _value("agentTeam.resources.alerts") is False
    row = changes.audit().recent()[0]
    assert row["actor"]["kind"] == "phone" and row["actor"]["phoneId"] == PHONE


async def test_the_same_value_is_unchanged(link, phone_key) -> None:
    await link._mobile_settings.on_set(_set_frame(phone_key, "agentTeam.resources.alerts", "true"))
    assert _results(link)[-1]["state"] == "unchanged"


@pytest.mark.parametrize("mutate", ["bad_signature", "stale", "replay", "wrong_device"])
async def test_a_bad_frame_is_refused(link, phone_key, mutate: str) -> None:
    ms = link._mobile_settings
    if mutate == "bad_signature":
        frame = _set_frame(phone_key, "agentTeam.resources.alerts", "false", sig=mobile_pairing.b64url(b"x" * 64))
        want = "bad_signature"
    elif mutate == "stale":
        frame = _set_frame(phone_key, "agentTeam.resources.alerts", "false", sentAt=int(time.time() * 1000) - 10 * 60_000)
        want = "stale"
    elif mutate == "wrong_device":
        frame = _set_frame(phone_key, "agentTeam.resources.alerts", "false", deviceId="someone-else")
        want = "bad_signature"
    else:
        await ms.on_set(_set_frame(phone_key, "agentTeam.resources.alerts", "true"))
        frame = _set_frame(phone_key, "agentTeam.resources.alerts", "false")  # same reqId
        want = "replay"
    await ms.on_set(frame)
    assert _results(link)[-1] == {"phoneId": PHONE, "reqId": "r-1", "state": "refused", "reason": want}
    assert await _value("agentTeam.resources.alerts") is True


async def test_guard_is_never_switched_from_a_phone(link, phone_key) -> None:
    await link._mobile_settings.on_set(_set_frame(phone_key, "guard.enabled", "false"))
    assert _results(link)[-1] == {"phoneId": PHONE, "reqId": "r-1", "state": "refused", "reason": "read_only"}
    assert await _value("guard.enabled") is True
    assert changes.requests.pending() == [] and _sent(link, "mobile.confirm") == []


async def test_settings_changes_refuses_guard_from_a_phone_actor_too(env) -> None:
    out = await changes.propose("guard.enabled", False, actor={"kind": "phone", "phoneId": PHONE}, reason="x")
    assert out["error_code"] == "settings_human_only"


@pytest.mark.parametrize(("item_id", "reason"), [
    ("agentTeam.yolo", "read_only"),       # a read-only state
    ("sync.connection", "read_only"),
    ("guard.rules", "read_only"),
    ("credentials.count", "read_only"),
    ("credentials", "unknown"),            # tier c, not on the phone at all
    ("ui.settings.set", "unknown"),
    ("agentTeam.voiceInputEnabled", "unknown"),  # a registry setting the phone does not show
])
async def test_read_only_and_unknown_items_are_refused(link, phone_key, item_id: str, reason: str) -> None:
    await link._mobile_settings.on_set(_set_frame(phone_key, item_id, "true"))
    assert _results(link)[-1]["reason"] == reason


async def test_an_invalid_value_is_refused(link, phone_key) -> None:
    await link._mobile_settings.on_set(_set_frame(phone_key, "agentTeam.resources.alerts", "\"yes\""))
    assert _results(link)[-1]["reason"] == "invalid_value"
    await link._mobile_settings.on_set(_set_frame(phone_key, "agentTeam.resources.alerts", "{", req_id="r-2"))
    assert _results(link)[-1]["reason"] == "invalid_value"


async def test_a_safer_tier_b_change_applies_directly(link, phone_key) -> None:
    await link._mobile_settings.on_set(_set_frame(phone_key, "agent_message_log.retention_days", "3650"))
    assert _results(link)[-1]["state"] == "applied"


# ── tier b: confirmation cards ────────────────────────────────────────────


async def _needs_confirm(link, key: Ed25519PrivateKey) -> dict[str, Any]:
    await link._mobile_settings.on_set(_set_frame(key, "quota_failover.policy", "\"auto\""))
    result = _results(link)[-1]
    assert result["state"] == "needs_confirm", result
    card = _sent(link, "mobile.confirm")[-1]
    assert card["confirmId"] == result["confirmId"] and card["phoneId"] == PHONE
    return card


async def test_tier_b_sends_a_card_and_approving_applies(link, phone_key, env) -> None:
    env.main_window = False  # the phone's own card needs no window
    card = await _needs_confirm(link, phone_key)
    assert card["items"][0]["label"] == "Account switch when quota runs out: Notify me → Switch automatically"
    assert card["expiresAt"] <= int(time.time() * 1000) + mobile_settings.CARD_TTL_MAX_MS
    assert await _value("quota_failover.policy") == "notify"
    await link._mobile_settings.on_confirm_answer(_answer_frame(phone_key, card, "approve"))
    assert _sent(link, "mobile.confirm.answer.result")[-1]["state"] == "approved"
    assert await _value("quota_failover.policy") == "auto"
    assert _sent(link, "mobile.confirm.cleared")[-1] == {"confirmId": card["confirmId"], "outcome": "approved"}
    # The window's card for the same request is settled too.
    assert changes.requests.pending() == []


async def test_rejecting_leaves_it(link, phone_key) -> None:
    card = await _needs_confirm(link, phone_key)
    await link._mobile_settings.on_confirm_answer(_answer_frame(phone_key, card, "reject"))
    assert _sent(link, "mobile.confirm.answer.result")[-1]["state"] == "rejected"
    assert await _value("quota_failover.policy") == "notify"
    assert _sent(link, "mobile.confirm.cleared")[-1]["outcome"] == "rejected"


async def test_the_window_deciding_first_clears_the_phone_card(link, phone_key) -> None:
    card = await _needs_confirm(link, phone_key)
    approval_id = changes.requests.pending()[0]["approval_id"]
    await changes.decide(approval_id, True)
    assert _sent(link, "mobile.confirm.cleared")[-1] == {"confirmId": card["confirmId"], "outcome": "decided_elsewhere"}
    await link._mobile_settings.on_confirm_answer(_answer_frame(phone_key, card, "reject"))
    assert _sent(link, "mobile.confirm.answer.result")[-1]["state"] == "gone"
    assert await _value("quota_failover.policy") == "auto"


async def test_an_answer_is_bound_to_the_card(link, phone_key) -> None:
    card = await _needs_confirm(link, phone_key)
    forged = _answer_frame(phone_key, {**card, "title": "something else"}, "approve")
    await link._mobile_settings.on_confirm_answer(forged)
    assert _sent(link, "mobile.confirm.answer.result")[-1] == {
        "phoneId": PHONE, "reqId": "c-1", "confirmId": card["confirmId"], "state": "refused", "reason": "bad_signature"}
    await link._mobile_settings.on_confirm_answer(_answer_frame(phone_key, card, "approve"))
    # One answer per card: a second one is a replay or gone.
    await link._mobile_settings.on_confirm_answer(_answer_frame(phone_key, card, "approve", req_id="c-2"))
    assert _sent(link, "mobile.confirm.answer.result")[-1]["state"] == "gone"


async def test_an_agents_request_goes_to_every_phone(link, phone_key, env) -> None:
    other_key = _trust(OTHER, "iPad")
    out = await changes.propose("quota_failover.policy", "auto", actor={"kind": "pane", "pane": "lead"}, reason="r")
    assert out["status"] == "needs-user"
    card = _sent(link, "mobile.confirm")[-1]
    assert "phoneId" not in card and "lead" in card["body"]
    await link._mobile_settings.on_confirm_answer(_answer_frame(other_key, card, "approve", phone_id=OTHER))
    assert await _value("quota_failover.policy") == "auto"
    assert _sent(link, "mobile.confirm.cleared")[-1]["outcome"] == "approved"


async def test_an_agents_card_follows_the_phones_language(link, phone_key) -> None:
    mobile_settings.set_phone_locale(PHONE, "zh-Hant-TW")
    await changes.propose("quota_failover.policy", "auto", actor={"kind": "pane", "pane": "lead"}, reason="r")
    card = _sent(link, "mobile.confirm")[-1]
    assert card["title"] == mobile_settings.text("settings-agent.title", "zh-TW")
    assert card["items"][0]["label"] == "額度耗盡時的帳號切換: 通知我 → 自動切換"


async def test_no_card_without_a_paired_phone(link, env) -> None:
    await changes.propose("quota_failover.policy", "auto", actor={"kind": "pane", "pane": "lead"}, reason="r")
    assert _sent(link, "mobile.confirm") == []


# ── actions ───────────────────────────────────────────────────────────────


async def test_an_unknown_action_is_refused(link, phone_key) -> None:
    await link._mobile_settings.on_action(_action_frame(phone_key, "guard.set_enabled"))
    assert _sent(link, "mobile.settings.action.result")[-1] == {
        "phoneId": PHONE, "reqId": "a-1", "state": "refused", "reason": "unknown"}


async def test_lock_now_goes_to_the_host(link, phone_key, monkeypatch) -> None:
    from agent_team_backend import app_lock_host

    async def request_lock() -> dict:
        return {"ok": True, "locked": True}

    monkeypatch.setattr(app_lock_host, "request_lock", request_lock)
    await link._mobile_settings.on_action(_action_frame(phone_key, "appLock.lockNow"))
    assert _sent(link, "mobile.settings.action.result")[-1]["state"] == "done"


async def test_an_action_without_a_host_answers_no_window(link, phone_key, monkeypatch) -> None:
    from agent_team_backend.channels import app_update

    async def no_host(action: str, patch: Any = None) -> dict:
        return {"ok": False, "error": "no-host"}

    monkeypatch.setattr(app_update, "request_updater", no_host)
    await link._mobile_settings.on_action(_action_frame(phone_key, "updates.check"))
    assert _sent(link, "mobile.settings.action.result")[-1]["reason"] == "no_window"


async def test_a_tier_b_action_with_confirm_text_asks_on_a_card(link, phone_key, monkeypatch) -> None:
    from agent_team_backend.channels import app_update

    installs: list[int] = []

    async def install() -> dict:
        installs.append(1)
        return {"ok": True}

    monkeypatch.setattr(app_update, "request_install", install)
    monkeypatch.setattr(app_update, "current_state", lambda: {"availableVersion": "9.9.9"})
    catalog_item = mobile_settings.action_by_id("updates.install")
    assert catalog_item is not None and catalog_item.confirm
    await link._mobile_settings.on_action(_action_frame(phone_key, "updates.install"))
    result = _sent(link, "mobile.settings.action.result")[-1]
    assert result["state"] == "needs_confirm" and installs == []
    card = _sent(link, "mobile.confirm")[-1]
    assert card["confirmId"] == result["confirmId"] and "9.9.9" in card["body"]
    await link._mobile_settings.on_confirm_answer(_answer_frame(phone_key, card, "approve"))
    assert installs == [1]


# ── prompts in the phones' language ───────────────────────────────────────


async def test_a_new_phone_language_republishes_open_prompts(link, phone_key, monkeypatch) -> None:
    from agent_team_backend.channels import relay

    monkeypatch.setattr(relay, "screen_approval", lambda *a, **k: SimpleNamespace(action="allow"))

    class Seams:
        async def awaiting_info(self, pane_id):
            return {"prompt": "Allow running ls?", "options": ["Yes", "Yes, and don't ask again", "No"],
                    "agent": "claude", "kind": "permission"}

        def ui_settings(self):
            return {"agent-team:language": "en-US"}

    link._mobile_seams = Seams()
    agent_messaging.register("p1", "worker", "/ws/alpha", agent_key="claude")
    monkeypatch.setattr(server_link, "_pane_status", lambda e: "awaiting")
    await link._sync_mobile_prompts()
    first = _sent(link, "mobile.prompt.publish")
    assert len(first) == 1
    await link._sync_mobile_prompts()
    assert len(_sent(link, "mobile.prompt.publish")) == 1  # nothing changed
    link._on_mobile_phone_locale({"phoneId": PHONE, "locale": "zh-Hant-TW"})
    await link._sync_mobile_prompts()
    published = _sent(link, "mobile.prompt.publish")
    assert len(published) == 2 and published[1]["promptId"] != published[0]["promptId"]
    assert _sent(link, "mobile.prompt.clear")[-1] == {"promptId": published[0]["promptId"]}
    assert link._mobile_prompts["p1"].lang == "zh-TW"


# ── dispatch status ───────────────────────────────────────────────────────


async def test_dispatch_status_reports_only_the_phones_own_messages(link, phone_key, monkeypatch) -> None:
    link._mobile_dispatches[(PHONE, "m-done")] = {"key": "k-done", "state": "pending", "reason": ""}
    link._mobile_dispatches[(PHONE, "m-wait")] = {"key": "k-wait", "state": "queued", "reason": ""}
    link._mobile_dispatches[(PHONE, "m-fail")] = {"key": "k-fail", "state": "pending", "reason": ""}
    link._mobile_dispatches[(PHONE, "m-rej")] = {"key": "", "state": "rejected", "reason": "not_found"}
    link._mobile_dispatches[(OTHER, "m-theirs")] = {"key": "k-theirs", "state": "delivered", "reason": ""}
    monkeypatch.setattr(mcp, "_mcp_message_status", {
        "k-done": {"status": "delivered"}, "k-wait": {"status": "queued"},
        "k-fail": {"status": "failed", "reason": "pane is gone"}, "k-theirs": {"status": "delivered"},
    })
    await link._on_mobile_dispatch_status({"reqId": "s-1", "phoneId": PHONE, "deviceId": DEVICE,
                                           "msgKeys": ["m-done", "m-wait", "m-fail", "m-rej", "m-theirs", "m-none"]})
    reply = _sent(link, "mobile.dispatch.statuses")[-1]
    assert reply["phoneId"] == PHONE and reply["reqId"] == "s-1"
    by_key = {i["msgKey"]: i for i in reply["items"]}
    assert by_key["m-done"] == {"msgKey": "m-done", "state": "delivered"}
    assert by_key["m-wait"] == {"msgKey": "m-wait", "state": "queued"}
    assert by_key["m-fail"]["state"] == "failed" and by_key["m-fail"]["reason"]
    assert by_key["m-rej"] == {"msgKey": "m-rej", "state": "rejected", "reason": "not_found"}
    assert by_key["m-theirs"] == {"msgKey": "m-theirs", "state": "unknown"}
    assert by_key["m-none"] == {"msgKey": "m-none", "state": "unknown"}


async def test_dispatch_status_with_too_many_keys_is_a_bad_request(link, phone_key) -> None:
    await link._on_mobile_dispatch_status({"reqId": "s-1", "phoneId": PHONE, "deviceId": DEVICE,
                                           "msgKeys": [f"m-{i}" for i in range(51)]})
    reply = _sent(link, "mobile.dispatch.statuses")[-1]
    assert reply["items"] == [] and reply["error"] == "bad_request"


async def test_a_dispatch_is_recorded_for_its_phone(link, phone_key, monkeypatch) -> None:
    class Seams:
        async def deliver(self, pane_id, text, sender, key=""):
            return {"ok": True, "msg_key": key}

        async def await_verdict(self, key, timeout):
            return {"status": "delivered"}

    link._mobile_seams = Seams()
    agent_messaging.register("p1", "worker", "/ws/alpha", agent_key="claude")
    sent_at = int(time.time() * 1000)
    message = mobile_pairing.dispatch_message("m-1", PHONE, DEVICE, "alpha", "worker", "queue", sent_at, "hi")
    await link._on_mobile_dispatch({"msgKey": "m-1", "phoneId": PHONE, "deviceId": DEVICE, "workspace": "alpha",
                                    "paneName": "worker", "text": "hi", "mode": "queue", "sentAt": sent_at,
                                    "sig": mobile_pairing.b64url(phone_key.sign(message))})
    assert link._mobile_dispatch_state(PHONE, "m-1") == {"msgKey": "m-1", "state": "delivered"}
    assert link._mobile_dispatch_state(OTHER, "m-1") == {"msgKey": "m-1", "state": "unknown"}


# ── what only the main window decides never reaches a phone ───────────────


async def test_an_agents_guard_request_sends_no_card(link, phone_key) -> None:
    out = await changes.propose("guard.enabled", False, actor={"kind": "pane", "pane": "lead"}, reason="r")
    assert out["status"] == "needs-user"
    # The permission bypass is tier b now; on the phone it is only shown.
    yolo = await changes.propose("agentTeam.yolo", False, actor={"kind": "pane", "pane": "lead"}, reason="r")
    assert yolo.get("status") in ("needs-user", "unchanged", "applied"), yolo
    assert _sent(link, "mobile.confirm") == []
    assert {r["key"] for r in changes.requests.pending()} <= {"guard.enabled", "agentTeam.yolo"}


async def test_a_forged_phone_answer_to_a_guard_request_is_refused(link, phone_key) -> None:
    await changes.propose("guard.enabled", False, actor={"kind": "pane", "pane": "lead"}, reason="r")
    approval_id = changes.requests.pending()[0]["approval_id"]
    # A card the computer never sent, bound to the Guard request.
    card = mobile_settings.Card(confirm_id="forged", title="t", body="b", items=[],
                                expires_at=int(time.time() * 1000) + 60_000, approval_id=approval_id)
    link._mobile_settings.cards[card.confirm_id] = card
    await link._mobile_settings.on_confirm_answer(_answer_frame(phone_key, card.payload(), "approve"))
    assert _sent(link, "mobile.confirm.answer.result")[-1]["state"] == "refused"
    assert changes.requests.get(approval_id)["status"] == "pending"
    assert await _value("guard.enabled") is True


@pytest.mark.parametrize("decider", [changes.DECIDER_PHONE, changes.DECIDER_CHAT])
async def test_only_the_main_window_decides_a_main_window_only_setting(env, decider: str) -> None:
    await changes.propose("guard.enabled", False, actor={"kind": "pane", "pane": "lead"}, reason="r")
    approval_id = changes.requests.pending()[0]["approval_id"]
    out = await changes.decide(approval_id, True, decider=decider)
    assert out["error_code"] == "main-window-only"
    assert changes.requests.get(approval_id)["status"] == "pending"
    assert (await changes.decide(approval_id, True))["status"] == "completed"


async def test_a_refused_card_withdraws_the_phones_own_request(link, phone_key, env) -> None:
    link.replies["mobile.confirm"] = {"ok": False, "error": {"code": "TOO_MANY", "message": "x"}}
    await link._mobile_settings.on_set(_set_frame(phone_key, "quota_failover.policy", "\"auto\""))
    result = _results(link)[-1]
    assert result["state"] == "refused" and result["reason"] == "failed"
    assert "too_many" in result["message"]
    assert changes.requests.pending() == []
    # The window was told the request is gone.
    settled = [e for e in env.window_events if e["type"] == changes.REQUEST_EVENT]
    assert settled[-1]["payload"]["status"] == "failed"
    assert await _value("quota_failover.policy") == "notify"


# ── background pushes ─────────────────────────────────────────────────────


async def test_a_hanging_relay_does_not_hold_up_propose_or_decide(link, phone_key, monkeypatch) -> None:
    monkeypatch.setattr(changes, "listeners", [server_link._on_settings_event])
    stuck = asyncio.Event()
    real_carry = link._carry

    async def hanging_carry(msg_type: str, payload: dict) -> dict:
        if msg_type.startswith("mobile.confirm"):
            await stuck.wait()
        return await real_carry(msg_type, payload)

    monkeypatch.setattr(link, "_carry", hanging_carry)
    out = await asyncio.wait_for(
        changes.propose("quota_failover.policy", "auto", actor={"kind": "pane", "pane": "lead"}, reason="r"), 1)
    assert out["status"] == "needs-user"
    out = await asyncio.wait_for(changes.decide(out["approval_id"], True), 1)
    assert out["status"] == "completed"
    assert await _value("quota_failover.policy") == "auto"
    # The card still goes out once the relay answers, and is then cleared.
    stuck.set()
    await link._mobile_settings.drain()
    card = _sent(link, "mobile.confirm")[-1]
    assert _sent(link, "mobile.confirm.cleared")[-1] == {"confirmId": card["confirmId"],
                                                         "outcome": "decided_elsewhere"}


async def test_a_card_push_is_retried_after_a_dropped_link(link, phone_key, monkeypatch) -> None:
    monkeypatch.setattr(mobile_settings, "PUSH_BACKOFF_S", (0.0,))
    replies = [{"ok": False, "error": {"code": "LINK_OFFLINE", "message": "x"}}]
    real_carry = link._carry

    async def flaky_carry(msg_type: str, payload: dict) -> dict:
        if msg_type == "mobile.confirm" and replies:
            link.sent.append((msg_type, payload))
            return replies.pop()
        return await real_carry(msg_type, payload)

    monkeypatch.setattr(link, "_carry", flaky_carry)
    await changes.propose("quota_failover.policy", "auto", actor={"kind": "pane", "pane": "lead"}, reason="r")
    assert len(_sent(link, "mobile.confirm")) == 2
    assert len(link._mobile_settings.cards) == 1


async def test_a_resend_retry_never_follows_the_cards_cleared(link, monkeypatch) -> None:
    # The resend's first try fails; clear runs during the backoff. The retry
    # must not put the card back on a phone that was already told it is gone.
    monkeypatch.setattr(mobile_settings, "PUSH_BACKOFF_S", (0.05,))
    ms = link._mobile_settings
    card = _held_card("c-race", PHONE)
    ms.cards[card.confirm_id] = card
    first_failed = asyncio.Event()
    real_carry = link._carry

    async def gated_carry(msg_type: str, payload: dict) -> dict:
        if msg_type == "mobile.confirm" and not first_failed.is_set():
            link.sent.append((msg_type, payload))
            first_failed.set()
            return {"ok": False, "error": {"code": "LINK_OFFLINE", "message": "x"}}
        return await real_carry(msg_type, payload)

    monkeypatch.setattr(link, "_carry", gated_carry)
    resend = asyncio.ensure_future(ms.resend_open())
    await asyncio.wait_for(first_failed.wait(), 1)
    await ms.clear(card, "expired")
    await asyncio.wait_for(resend, 1)
    verbs = [t for t, _ in link.sent if t.startswith("mobile.confirm")]
    assert verbs == ["mobile.confirm", "mobile.confirm.cleared"]


async def test_a_phone_that_loses_the_race_hears_gone_not_its_own_answer(link, phone_key, monkeypatch) -> None:
    card = await _needs_confirm(link, phone_key)
    approval_id = changes.requests.pending()[0]["approval_id"]
    real_decide = changes.decide

    async def window_first(approval: str, approve: bool, *, decider: str = changes.DECIDER_WINDOW) -> dict:
        # The window's rejection lands while the phone's approval is on its way.
        await real_decide(approval, False)
        return await real_decide(approval, approve, decider=decider)

    monkeypatch.setattr(changes, "decide", window_first)
    await link._mobile_settings.on_confirm_answer(_answer_frame(phone_key, card, "approve"))
    assert _sent(link, "mobile.confirm.answer.result")[-1]["state"] == "gone"
    assert _sent(link, "mobile.confirm.cleared")[-1] == {"confirmId": card["confirmId"],
                                                         "outcome": "decided_elsewhere"}
    assert changes.requests.get(approval_id)["status"] == "rejected"
    assert await _value("quota_failover.policy") == "notify"


# ── signed views ──────────────────────────────────────────────────────────


async def test_a_tampered_view_fails_verification(link, phone_key) -> None:
    await link._mobile_settings.on_list({"reqId": "l-1", "phoneId": PHONE, "deviceId": DEVICE})
    frame = dict([p for t, p in link.sent if t == "mobile.settings.catalog"][-1])
    frame["body"] = frame["body"].replace('"tier":"c"', '"tier":"a"', 1)
    with pytest.raises(Exception):
        _opened("mobile.settings.catalog", frame)
    # The same body under another verb or request is not the same view either.
    honest = [p for t, p in link.sent if t == "mobile.settings.catalog"][-1]
    with pytest.raises(Exception):
        _opened("mobile.settings.catalog", {**honest, "reqId": "l-2"})


@pytest.mark.parametrize("lang", sorted(prompt_skills.LANGUAGES))
async def test_the_signed_catalog_fits_the_relay(link, phone_key, lang: str) -> None:
    await link._mobile_settings.on_list({"reqId": "l-1", "phoneId": PHONE, "deviceId": DEVICE, "locale": lang})
    raw = [p for t, p in link.sent if t == "mobile.settings.catalog"][-1]
    # Measured with non-ASCII escaped too (\\uXXXX), the larger of the two.
    assert len(json.dumps(raw).encode()) < mobile_settings.CATALOG_MAX_BYTES


def test_this_computer_signs_a_view_as_the_vectors_do(monkeypatch) -> None:
    """The desktop's own signer, given the vectors' fake seed, produces the
    vectors' signatures byte for byte (Ed25519 is deterministic)."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey as Key

    from agent_team_backend import device_signing

    doc = json.loads(VECTORS.read_text("utf-8"))
    fake = Key.from_private_bytes(bytes(range(1, 33)))  # the vectors' test-only seed, built here
    monkeypatch.setattr(device_signing, "private_key", lambda: fake)
    for case in (c for c in doc["cases"] if c["kind"] == "view" and c["valid"]):
        i = case["inputs"]
        signed = mobile_pairing.sign_settings_view(i["verb"], i["deviceId"], i["phoneId"], i["reqId"], i["body"])
        assert signed == case["signature"]


async def test_each_phone_gets_its_own_signed_change(link, phone_key) -> None:
    _trust(OTHER, "iPad")
    ms = link._mobile_settings
    await ms.push_changes()  # baseline
    app.ui_settings_store.set({"agentTeam.resources.alerts": False})
    await ms.push_changes()
    raw = [p for t, p in link.sent if t == "mobile.settings.changed"]
    assert sorted(f["phoneId"] for f in raw) == sorted([PHONE, OTHER])
    assert raw[0]["body"] == raw[1]["body"] and raw[0]["sig"] != raw[1]["sig"]
    # A view replayed to the other phone does not verify there.
    with pytest.raises(InvalidSignature):
        _opened("mobile.settings.changed", {**raw[0], "phoneId": raw[1]["phoneId"]})


def test_rev_never_goes_back_across_a_restart(env, phone_key, monkeypatch) -> None:
    first = mobile_settings.MobileSettings(carry=None, device_id=lambda: DEVICE)  # type: ignore[arg-type]
    # The clock is set back a day before the next start.
    real = time.time()
    monkeypatch.setattr(mobile_settings.time, "time", lambda: real - 86400)
    second = mobile_settings.MobileSettings(carry=None, device_id=lambda: DEVICE)  # type: ignore[arg-type]
    assert second.rev > first.rev
    third = mobile_settings.MobileSettings(carry=None, device_id=lambda: DEVICE)  # type: ignore[arg-type]
    assert third.rev > second.rev


def test_no_rev_file_is_written_until_a_phone_is_trusted(env) -> None:
    mobile_settings.MobileSettings(carry=None, device_id=lambda: DEVICE)  # type: ignore[arg-type]
    assert not mobile_settings._rev_path().exists()
    _trust(PHONE)
    mobile_settings.MobileSettings(carry=None, device_id=lambda: DEVICE)  # type: ignore[arg-type]
    assert mobile_settings._rev_path().exists()


async def test_a_rev_is_kept_before_it_first_goes_to_a_phone_paired_later(env, link) -> None:
    assert not mobile_settings._rev_path().exists()
    _trust(PHONE)
    await link._mobile_settings.on_list({"reqId": "l-1", "phoneId": PHONE, "deviceId": DEVICE, "locale": "en-US"})
    assert mobile_settings._stored_rev() == link._mobile_settings.rev


# ── lists ─────────────────────────────────────────────────────────────────


async def _catalog(link, lang: str = "en-US") -> list[dict]:
    await link._mobile_settings.on_list({"reqId": "l-9", "phoneId": PHONE, "deviceId": DEVICE, "locale": lang})
    return _sent(link, "mobile.settings.catalog")[-1]["sections"]


def _badges() -> dict:
    return json.loads(app.ui_settings_store.get().get("agentTeam.statusBadges") or "{}")


async def test_a_list_has_rows_fields_and_row_actions(link, phone_key) -> None:
    app.ui_settings_store.set({"agentTeam.statusBadges": json.dumps({"running": {"color": "red"}})})
    badges = _find(await _catalog(link), "statusBadges")
    assert badges["type"] == "list" and badges["value"] is None and badges["reorder"] is False
    assert [f["id"] for f in badges["fields"]] == ["name", "color"]
    color = badges["fields"][1]
    assert color["type"] == "color" and {"value": "red", "label": "Red", "hex": "#c8352f"} in color["options"]
    running = next(r for r in badges["rows"] if r["rowId"] == "running")
    assert running["values"] == {"name": "", "color": "red"}
    assert running["actions"] == [{"actionId": "statusBadges.reset", "label": "Reset"}]
    idle = next(r for r in badges["rows"] if r["rowId"] == "idle")
    assert idle["actions"] == [] and idle["label"] == "idle"
    clis = _find(await _catalog(link), "cliAgents")
    assert clis["reorder"] is True and {"id": "shown", "label": "Show in menu", "type": "bool", "value": None,
                                        "writable": True, "tier": "a"} in clis["fields"]


async def test_list_labels_follow_the_phones_language(link, phone_key) -> None:
    zh = _find(await _catalog(link, "zh-Hant-TW"), "cliAgents")
    en = _find(await _catalog(link, "en-US"), "cliAgents")
    assert zh["fields"][0]["label"] == mobile_settings.text("settings.cliAgents.enabled", "zh-TW") != en["fields"][0]["label"]
    # Words the window has no key for come in the phone's language too.
    assert mobile_settings.text("share-create", "zh-TW") == "建立分享連結"
    assert mobile_settings.text("share-create", "en-US") == "Create share link"


async def test_a_list_field_is_set_by_list_and_row(link, phone_key) -> None:
    await link._mobile_settings.on_set(_set_frame(phone_key, "statusBadges.color", "\"purple\"", row_id="running"))
    assert _results(link)[-1] == {"phoneId": PHONE, "reqId": "r-1", "state": "applied", "value": "purple"}
    assert _badges()["running"]["color"] == "purple"
    await link._mobile_settings.on_set(_set_frame(phone_key, "statusBadges.name", "\"Busy\"", row_id="running",
                                                  req_id="r-2"))
    assert _badges()["running"]["labels"] == {"en-US": "Busy"}
    row = next(r for r in _find(await _catalog(link), "statusBadges")["rows"] if r["rowId"] == "running")
    assert row["label"] == "Busy"


@pytest.mark.parametrize(("item_id", "row_id", "value_json", "reason"), [
    ("statusBadges.nope", "running", "\"x\"", "unknown"),
    ("statusBadges.color", "no-such-row", "\"red\"", "stale"),
    ("statusBadges.color", "running", "\"chartreuse\"", "invalid_value"),
    ("statusBadges.name", "running", "\"" + "x" * 40 + "\"", "invalid_value"),
    ("statusBadges", "", "[\"running\"]", "read_only"),
])
async def test_a_bad_list_change_is_refused(link, phone_key, item_id, row_id, value_json, reason) -> None:
    await link._mobile_settings.on_set(_set_frame(phone_key, item_id, value_json, row_id=row_id))
    assert _results(link)[-1]["reason"] == reason
    assert _badges() == {}


async def test_a_list_is_reordered_with_its_own_id(link, phone_key) -> None:
    rows = [r["rowId"] for r in _find(await _catalog(link), "cliAgents")["rows"]]
    wanted = list(reversed(rows))
    await link._mobile_settings.on_set(_set_frame(phone_key, "cliAgents", json.dumps(wanted)))
    assert _results(link)[-1]["state"] == "applied"
    assert json.loads(app.ui_settings_store.get()["agentTeam.cliAgents.order"]) == wanted
    assert [r["rowId"] for r in _find(await _catalog(link), "cliAgents")["rows"]] == wanted
    # Not a permutation of the rows: refused, nothing written.
    await link._mobile_settings.on_set(_set_frame(phone_key, "cliAgents", json.dumps(wanted[:-1]), req_id="r-2"))
    assert _results(link)[-1]["reason"] == "invalid_value"
    await link._mobile_settings.on_set(_set_frame(phone_key, "cliAgents", json.dumps(wanted), req_id="r-3",
                                                  row_id=wanted[0]))
    assert _results(link)[-1]["reason"] == "invalid_value"


# ── task routing (all-projects layer) ──────────────────────────────────────


@pytest.fixture
def routing(env, monkeypatch):
    """Two categories in the all-projects table, two fake accounts, and a
    project layer that must never be written."""
    from agent_team_backend import cli_routing

    store = SimpleNamespace(list=lambda: {
        "profiles": [{"id": "p-claude", "agentKey": "claude", "name": "Work"},
                     {"id": "p-codex", "agentKey": "codex", "name": "Home"}],
        "defaults": {}, "defaultNames": {}, "paneDefaults": {}, "slotOrder": {}, "homeOwners": {}})
    monkeypatch.setattr(app, "cli_profiles_store", store, raising=False)

    def no_project(*_args: Any) -> None:
        raise AssertionError("a phone never writes a project's own table")

    monkeypatch.setattr(cli_routing, "save_project", no_project)
    cli_routing.save_global({"categories": [
        {"name": "Images", "hint": "pictures", "picks": [{"cli": "claude", "model": "m1", "effort": "high"},
                                                        {"cli": "codex"}]},
        {"name": "Code", "hint": "", "picks": [{"cli": "codex"}]},
    ]})
    return cli_routing


async def _approve_last_card(link, phone_key, req_id: str = "c-1") -> None:
    card = _sent(link, "mobile.confirm")[-1]
    await link._mobile_settings.on_confirm_answer(_answer_frame(phone_key, card, "approve", req_id=req_id))
    assert _sent(link, "mobile.confirm.answer.result")[-1]["state"] == "approved"


async def test_task_routing_is_its_own_section_of_picks(link, phone_key, routing) -> None:
    sections = await _catalog(link)
    ids = [s["id"] for s in sections]
    assert ids.index("taskRouting") == ids.index("agents") + 1
    section = sections[ids.index("taskRouting")]
    assert section["label"] == "Task assignment" and section["groups"][0]["label"] == "All projects"
    item = _find(sections, "taskRouting")
    assert (item["type"], item["tier"], item["reorder"], item["writable"]) == ("list", "b", True, True)
    assert [(f["id"], f["type"], f["tier"]) for f in item["fields"]] == [
        ("cli", "enum", "b"), ("account", "enum", "b"), ("model", "text", "b"), ("effort", "enum", "b")]
    fields = {f["id"]: f for f in item["fields"]}
    assert {"value": "claude", "label": "Claude Code"} in fields["cli"]["options"]
    assert [o["value"] for o in fields["account"]["options"]] == ["", "p-claude", "p-codex"]
    assert fields["account"]["options"][0]["label"] == "The CLI's default account"
    assert fields["effort"]["options"][0] == {"value": "", "label": "Vendor default"}
    assert fields["model"]["maxLength"] == 200
    rows = item["rows"]
    assert [(r["rowId"], r["label"], r.get("detail")) for r in rows] == [
        ("0:0", "Images · Choice 1", "pictures"), ("0:1", "Images · Choice 2", None), ("1:0", "Code · Choice 1", None)]
    assert rows[0]["values"] == {"cli": "claude", "account": "", "model": "m1", "effort": "high"}
    assert [[a["actionId"] for a in r["actions"]] for r in rows] == [
        ["taskRouting.addPick", "taskRouting.removePick"], ["taskRouting.addPick", "taskRouting.removePick"],
        ["taskRouting.addPick"]]
    assert not any(k.startswith("_") for r in rows for k in r)


async def test_a_task_routing_change_asks_and_saves_the_all_projects_table(link, phone_key, routing) -> None:
    await link._mobile_settings.on_set(_set_frame(phone_key, "taskRouting.account", "\"p-claude\"", row_id="0:0"))
    result = _results(link)[-1]
    assert result["state"] == "needs_confirm"
    card = _sent(link, "mobile.confirm")[-1]
    assert card["confirmId"] == result["confirmId"] and card["phoneId"] == PHONE
    assert card["items"] == [{"id": "taskRouting.account",
                              "label": "Images · Choice 1 · Account: The CLI's default account → Work · Claude Code"}]
    assert "account" not in routing.read_global()["categories"][0]["picks"][0]  # nothing until approved
    await _approve_last_card(link, phone_key)
    assert routing.read_global()["categories"][0]["picks"][0] == {
        "cli": "claude", "model": "m1", "effort": "high", "account": "p-claude"}
    # A new CLI starts from its own defaults, as in the window.
    await link._mobile_settings.on_set(_set_frame(phone_key, "taskRouting.cli", "\"codex\"", row_id="0:0",
                                                  req_id="r-2"))
    await _approve_last_card(link, phone_key, "c-2")
    assert routing.read_global()["categories"][0]["picks"][0] == {"cli": "codex"}
    await link._mobile_settings.on_set(_set_frame(phone_key, "taskRouting.model", "\"m2\"", row_id="1:0",
                                                  req_id="r-3"))
    await _approve_last_card(link, phone_key, "c-3")
    assert routing.read_global()["categories"][1]["picks"][0] == {"cli": "codex", "model": "m2"}


async def test_task_routing_picks_are_added_removed_and_reordered_on_cards(link, phone_key, routing) -> None:
    await link._mobile_settings.on_action(_action_frame(phone_key, "taskRouting.addPick", row_id="1:0"))
    assert _sent(link, "mobile.settings.action.result")[-1]["state"] == "needs_confirm"
    assert len(routing.read_global()["categories"][1]["picks"]) == 1
    await _approve_last_card(link, phone_key)
    assert len(routing.read_global()["categories"][1]["picks"]) == 2
    await link._mobile_settings.on_action(_action_frame(phone_key, "taskRouting.removePick", row_id="0:0",
                                                        req_id="a-2"))
    await _approve_last_card(link, phone_key, "c-2")
    assert routing.read_global()["categories"][0]["picks"] == [{"cli": "codex"}]
    # Code's two picks swapped, and Code moved above Images.
    await link._mobile_settings.on_set(_set_frame(phone_key, "taskRouting", json.dumps(["1:1", "1:0", "0:0"]),
                                                  req_id="r-3"))
    assert _results(link)[-1]["state"] == "needs_confirm"
    await _approve_last_card(link, phone_key, "c-3")
    table = routing.read_global()["categories"]
    assert [c["name"] for c in table] == ["Code", "Images"]
    assert table[0]["picks"] == [{"cli": "claude"}, {"cli": "codex"}]


async def test_only_a_removal_card_of_a_task_routing_pick_is_destructive(link, phone_key, routing) -> None:
    await link._mobile_settings.on_action(_action_frame(phone_key, "taskRouting.addPick", row_id="1:0"))
    assert "destructive" not in _sent(link, "mobile.confirm")[-1]
    await link._mobile_settings.on_action(_action_frame(phone_key, "taskRouting.removePick", row_id="0:0",
                                                        req_id="a-2"))
    card = _sent(link, "mobile.confirm")[-1]
    assert card["destructive"] is True
    # Signed as any other card: the field is not in the digest.
    await link._mobile_settings.on_confirm_answer(_answer_frame(phone_key, card, "approve", req_id="c-2"))
    assert _sent(link, "mobile.confirm.answer.result")[-1]["state"] == "approved"
    assert routing.read_global()["categories"][0]["picks"] == [{"cli": "codex"}]
    # A field change on a card is not a catalog action.
    await link._mobile_settings.on_set(_set_frame(phone_key, "taskRouting.model", "\"m9\"", row_id="1:0",
                                                  req_id="r-3"))
    assert "destructive" not in _sent(link, "mobile.confirm")[-1]


def _no_effort_cli() -> str:
    from agent_team_backend.cli_vendors import registry

    return next(k for k, v in registry.VENDORS.items() if not v.supports_effort and not v.supports_model)


@pytest.mark.parametrize(("item_id", "row_id", "value_json", "reason"), [
    ("taskRouting.cli", "0:0", "\"no-such-cli\"", "invalid_value"),
    ("taskRouting.account", "0:0", "\"p-codex\"", "invalid_value"),  # another CLI's account
    ("taskRouting.account", "0:0", "\"p-gone\"", "invalid_value"),
    ("taskRouting.effort", "0:0", "\"bogus\"", "invalid_value"),
    ("taskRouting.model", "0:0", "\"" + "m" * 201 + "\"", "invalid_value"),
    ("taskRouting.model", "9:0", "\"m\"", "stale"),
    ("taskRouting", "", json.dumps(["0:0", "1:0", "0:1"]), "invalid_value"),  # splits a category
])
async def test_a_bad_task_routing_change_is_refused(link, phone_key, routing, item_id, row_id, value_json,
                                                    reason) -> None:
    before = routing.read_global()
    await link._mobile_settings.on_set(_set_frame(phone_key, item_id, value_json, row_id=row_id))
    assert _results(link)[-1]["reason"] == reason
    assert _sent(link, "mobile.confirm") == []
    assert routing.read_global() == before


async def test_a_pick_takes_only_what_its_cli_supports(link, phone_key, routing) -> None:
    routing.save_global({"categories": [{"name": "Plain", "hint": "", "picks": [{"cli": _no_effort_cli()}]}]})
    for n, (field, value) in enumerate((("effort", "high"), ("model", "m1"))):
        await link._mobile_settings.on_set(_set_frame(phone_key, f"taskRouting.{field}", json.dumps(value),
                                                      row_id="0:0", req_id=f"r-{n}"))
        assert _results(link)[-1]["reason"] == "invalid_value"
    # The only pick of a category is not removable.
    await link._mobile_settings.on_action(_action_frame(phone_key, "taskRouting.removePick", row_id="0:0"))
    assert _sent(link, "mobile.settings.action.result")[-1]["reason"] == "stale"


async def test_a_task_routing_card_for_a_changed_table_is_stale(link, phone_key, routing) -> None:
    await link._mobile_settings.on_set(_set_frame(phone_key, "taskRouting.model", "\"m9\"", row_id="0:0"))
    routing.save_global({"categories": [{"name": "Other", "hint": "", "picks": [{"cli": "claude"}]}]})
    card = _sent(link, "mobile.confirm")[-1]
    await link._mobile_settings.on_confirm_answer(_answer_frame(phone_key, card, "approve"))
    assert routing.read_global()["categories"] == [{"name": "Other", "hint": "", "picks": [{"cli": "claude"}]}]


async def test_a_row_action_runs_on_its_row(link, phone_key) -> None:
    app.ui_settings_store.set({"agentTeam.statusBadges": json.dumps({"running": {"color": "red"},
                                                                     "idle": {"color": "blue"}})})
    await link._mobile_settings.on_action(_action_frame(phone_key, "statusBadges.reset", row_id="running"))
    assert _sent(link, "mobile.settings.action.result")[-1]["state"] == "done"
    assert _badges() == {"idle": {"color": "blue"}}
    # A row without the action (nothing to reset), or no row at all: stale.
    await link._mobile_settings.on_action(_action_frame(phone_key, "statusBadges.reset", row_id="running",
                                                        req_id="a-2"))
    assert _sent(link, "mobile.settings.action.result")[-1]["reason"] == "stale"


async def test_a_row_action_carries_its_confirm_text(link, phone_key, monkeypatch) -> None:
    store = SimpleNamespace(list=lambda: {
        "profiles": [{"id": "p1", "agentKey": "claude", "name": "Work"}], "defaults": {"claude": "p1"},
        "defaultNames": {}, "paneDefaults": {}, "slotOrder": {}, "homeOwners": {}})
    monkeypatch.setattr(app, "cli_profiles_store", store, raising=False)
    accounts = _find(await _catalog(link), "cli_profiles")
    work = next(r for r in accounts["rows"] if r["rowId"] == "claude/p1")
    delete = next(a for a in work["actions"] if a["actionId"] == "cli_profiles.delete")
    assert delete["confirmText"] == "Delete this account? Its saved sign-in will also be removed."
    default = next(r for r in accounts["rows"] if r["rowId"] == "claude/__default__")
    assert [a["actionId"] for a in default["actions"]] == ["cli_profiles.switch", "cli_profiles.refreshQuota"]


# ── share links ───────────────────────────────────────────────────────────


def _seal_case() -> dict[str, Any]:
    return next(c for c in _vector_cases() if c["kind"] == "shareSeal")


def test_the_sealed_share_vector_opens_with_the_phones_key() -> None:
    case = _seal_case()
    i = case["inputs"]
    private = bytes(range(i["replyPrivateFirstByte"], i["replyPrivateFirstByte"] + 32))  # fake key, built here
    computer = mobile_pairing.from_b64url(case["publicKey"])
    assert mobile_pairing.share_url_info(i["reqId"], i["phoneId"], i["deviceId"]).decode() == case["info"]
    message = mobile_pairing.sealed_share_message(
        i["deviceId"], i["phoneId"], i["reqId"], i["replyPublic"], case["sealed"]["epk"], case["sealed"]["nonce"],
        mobile_pairing.from_b64url(case["sealed"]["ct"]))
    assert message.decode() == case["sealedMessage"]
    ids = {"req_id": i["reqId"], "phone_id": i["phoneId"], "device_id": i["deviceId"]}
    assert mobile_pairing.open_share_url(case["sealed"], private, computer_key=computer, **ids) == case["url"]
    for wrong in ({"req_id": "other"}, {"phone_id": "phone-test-2"}, {"device_id": "device-test-2"}):
        assert mobile_pairing.open_share_url(case["sealed"], private, computer_key=computer, **{**ids, **wrong}) is None
    sig = case["sealed"]["sig"]
    bad = {**case["sealed"], "sig": ("B" if sig[0] == "A" else "A") + sig[1:]}
    assert mobile_pairing.open_share_url(bad, private, computer_key=computer, **ids) is None


def test_this_computer_signs_the_sealed_vector(monkeypatch) -> None:
    """The desktop's signer, given the vectors' fake seed, signs the sealed
    vector byte for byte (Ed25519 is deterministic)."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey as Key

    from agent_team_backend import device_signing

    case = _seal_case()
    fake = Key.from_private_bytes(bytes(range(1, 33)))  # the vectors' test-only seed, built here
    monkeypatch.setattr(device_signing, "private_key", lambda: fake)
    signed = mobile_pairing.b64url(fake.sign(case["sealedMessage"].encode()))
    assert signed == case["sealed"]["sig"]


def _phone_pair() -> tuple[str, bytes]:
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, PublicFormat

    phone = X25519PrivateKey.generate()
    return (mobile_pairing.b64url(phone.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)),
            phone.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption()))


def test_this_computer_seals_and_signs_what_the_phone_opens() -> None:
    reply, raw = _phone_pair()
    computer = mobile_pairing.desktop_key_raw()
    url = "https://share.navide.dev/s/" + "x" * 8 + "#k=" + "y" * 8  # built here, never a real link
    sealed = mobile_pairing.seal_share_url(url, reply, "a-1", PHONE, DEVICE)
    assert set(sealed) == {"epk", "nonce", "ct", "sig"} and url not in json.dumps(sealed)
    assert mobile_pairing.open_share_url(sealed, raw, "a-1", PHONE, DEVICE, computer) == url
    assert mobile_pairing.open_share_url(sealed, raw, "a-2", PHONE, DEVICE, computer) is None
    assert mobile_pairing.open_share_url(sealed, raw, "a-1", OTHER, DEVICE, computer) is None
    # Sealed for this phone by someone without the pairing key (a relay knows replyKey).
    stranger = Ed25519PrivateKey.generate()
    forged = {**sealed, "sig": mobile_pairing.b64url(stranger.sign(b"anything"))}
    assert mobile_pairing.open_share_url(forged, raw, "a-1", PHONE, DEVICE, computer) is None


@pytest.mark.parametrize("url", [
    "https://evil.test/s/abc", "http://share.navide.dev/s/abc", "https://share.navide.dev.evil.test/s/abc",
    "https://share.navide.dev:8443/s/abc", "https://user@share.navide.dev/s/abc", "https://share.navide.dev/x/abc",
])
def test_a_sealed_link_off_the_share_site_is_dropped(url: str) -> None:
    reply, raw = _phone_pair()
    sealed = mobile_pairing.seal_share_url(url, reply, "a-1", PHONE, DEVICE)
    assert mobile_pairing.open_share_url(sealed, raw, "a-1", PHONE, DEVICE, mobile_pairing.desktop_key_raw()) is None


@pytest.fixture
def share_env(env, tmp_path, monkeypatch):
    """A recent workspace with a plan, Navide Cloud reachable, and a fake link service."""
    from agent_team_backend import share_links

    plans = tmp_path / "ws" / ".agent-team" / "plans"
    plans.mkdir(parents=True)
    (plans / "rollout_abc123.html").write_text(
        '<script type="application/json" id="plan-meta">{"name":"Rollout plan"}</script><p>body</p>', "utf-8")
    (plans / "_template.html").write_text("<p>template</p>", "utf-8")
    monkeypatch.setattr(app, "recent_workspaces_store",
                        SimpleNamespace(list=lambda: [{"path": str(tmp_path / "ws"), "exists": True}]), raising=False)
    monkeypatch.setattr(app, "plans_plugin_disabled", lambda: False)
    monkeypatch.setattr(server_link, "link_state", lambda: server_link.STATE_CONNECTED)
    made: list[tuple] = []
    url = "https://share.navide.dev/s/" + "q" * 6 + "#k=" + "z" * 6

    async def create_share(client, path, kind, **kwargs):
        made.append((path, kind, kwargs))
        return SimpleNamespace(link_id="L1", url=url, expires_at=1, findings=[])

    monkeypatch.setattr(share_links, "create_share", create_share)
    return SimpleNamespace(made=made, url=url, plan=str(plans / "rollout_abc123.html"))


def _reply_key():
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, PublicFormat

    key = X25519PrivateKey.generate()
    return (mobile_pairing.b64url(key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)),
            key.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption()))


async def test_share_create_offers_recent_files_without_paths(link, phone_key, share_env) -> None:
    create = _find(await _catalog(link), "share.create")
    assert create["tier"] == "b"
    [choice] = create["choices"]
    assert set(choice) == {"value", "label", "kind", "modifiedAt"}
    assert choice["label"] == "Rollout plan" and choice["kind"] == "plan"
    assert "ws" not in choice["value"] and "/" not in json.dumps(create["choices"])


async def test_a_share_link_comes_back_sealed_after_its_card(link, phone_key, share_env) -> None:
    create = _find(await _catalog(link), "share.create")
    reply, private = _reply_key()
    args = json.dumps({"target": create["choices"][0]["value"], "replyKey": reply})
    await link._mobile_settings.on_action(_action_frame(phone_key, "share.create", args_json=args))
    result = _sent(link, "mobile.settings.action.result")[-1]
    assert result["state"] == "needs_confirm" and share_env.made == []
    card = _sent(link, "mobile.confirm")[-1]
    assert "Rollout plan" in card["items"][0]["label"] and "ws" in card["items"][0]["label"]
    assert "view it, not change it" in card["body"] and "Expires" in card["body"]
    await link._mobile_settings.on_confirm_answer(_answer_frame(phone_key, card, "approve"))
    answer = _sent(link, "mobile.confirm.answer.result")[-1]
    assert answer["state"] == "approved" and share_env.made[0][:2] == (share_env.plan, "plan")
    assert share_env.url not in json.dumps(link.sent)
    assert mobile_pairing.open_share_url(answer["sealed"], private, "a-1", PHONE, DEVICE,
                                         mobile_pairing.desktop_key_raw()) == share_env.url


@pytest.mark.parametrize("args", [
    {"target": "nope", "replyKey": "x"},
    {"target": "PLACEHOLDER", "replyKey": "short"},
    {"target": "PLACEHOLDER", "replyKey": "GOOD", "_choice": {"path": "/etc/hosts", "kind": "plan"}},
])
async def test_a_bad_share_request_is_refused(link, phone_key, share_env, args) -> None:
    create = _find(await _catalog(link), "share.create")
    reply, _private = _reply_key()
    args = {k: (create["choices"][0]["value"] if v == "PLACEHOLDER" else reply if v == "GOOD" else v)
            for k, v in args.items()}
    await link._mobile_settings.on_action(_action_frame(phone_key, "share.create", args_json=json.dumps(args)))
    result = _sent(link, "mobile.settings.action.result")[-1]
    if "_choice" in args:
        # A path the phone slips in is never used: the card names the chosen file.
        card = _sent(link, "mobile.confirm")[-1]
        await link._mobile_settings.on_confirm_answer(_answer_frame(phone_key, card, "approve"))
        assert share_env.made[0][0] == share_env.plan
        return
    assert result == {"phoneId": PHONE, "reqId": "a-1", "state": "refused", "reason": "invalid_value"}
    assert share_env.made == []


async def test_reclaim_now_runs_the_chat_buttons_call(link, phone_key, monkeypatch) -> None:
    from agent_team_backend import resource_monitor

    calls: list[str] = []

    async def reclaim(source: str) -> dict:
        calls.append(source)
        return {"ok": True, "reclaimed": 2, "names": ["a", "b"], "skipped": [{"reason": "background", "count": 1}]}

    monkeypatch.setattr(resource_monitor, "_reclaim_idle", reclaim)
    assert _find(await _catalog(link), "resources.reclaimNow")["tier"] == "a"
    await link._mobile_settings.on_action(_action_frame(phone_key, "resources.reclaimNow"))
    assert calls == ["phone"]
    assert _sent(link, "mobile.settings.action.result")[-1] == {
        "phoneId": PHONE, "reqId": "a-1", "state": "done",
        "message": "Reclaimed 2 panes\nSkipped 1: 1 still running something"}


# ── one decision wins (requests.claim) ────────────────────────────────────


def _slow_apply(monkeypatch) -> None:
    """Writing the setting takes a while, so a second decider arrives mid-apply."""
    real = changes._apply

    async def slow(*args: Any, **kwargs: Any) -> Any:
        await asyncio.sleep(0.05)
        return await real(*args, **kwargs)

    monkeypatch.setattr(changes, "_apply", slow)


async def test_a_phone_approving_while_the_window_rejects_one_wins(link, phone_key, monkeypatch) -> None:
    _slow_apply(monkeypatch)
    await changes.propose("quota_failover.policy", "auto", actor={"kind": "pane", "pane": "lead"}, reason="r")
    approval_id = changes.requests.pending()[0]["approval_id"]
    card = _sent(link, "mobile.confirm")[-1]
    phone, window = await asyncio.gather(
        link._mobile_settings.on_confirm_answer(_answer_frame(phone_key, card, "approve")),
        changes.decide(approval_id, False),
    )
    await link._mobile_settings.drain()
    status = changes.requests.get(approval_id)["status"]
    answer = _sent(link, "mobile.confirm.answer.result")[-1]["state"]
    cleared = _sent(link, "mobile.confirm.cleared")
    assert len(cleared) == 1
    if status == "completed":  # the phone claimed it first
        assert window["error_code"] == "not-pending"
        assert answer == "approved" and cleared[0]["outcome"] == "approved"
        assert await _value("quota_failover.policy") == "auto"
    else:
        assert status == "rejected" and window["status"] == "rejected"
        assert answer == "gone" and cleared[0]["outcome"] == "decided_elsewhere"
        assert await _value("quota_failover.policy") == "notify"


async def test_the_window_rejecting_first_beats_a_phone_mid_answer(link, phone_key, monkeypatch) -> None:
    # The window's turn-down is claimed while the phone's answer is still
    # being checked: the phone loses whole, nothing is applied.
    await changes.propose("quota_failover.policy", "auto", actor={"kind": "pane", "pane": "lead"}, reason="r")
    approval_id = changes.requests.pending()[0]["approval_id"]
    card = _sent(link, "mobile.confirm")[-1]
    real_check = link._mobile_settings._check

    async def window_meanwhile(*args: Any, **kwargs: Any) -> str:
        assert (await changes.decide(approval_id, False))["status"] == "rejected"
        return await real_check(*args, **kwargs)

    monkeypatch.setattr(link._mobile_settings, "_check", window_meanwhile)
    await link._mobile_settings.on_confirm_answer(_answer_frame(phone_key, card, "approve"))
    assert _sent(link, "mobile.confirm.answer.result")[-1]["state"] == "gone"
    assert _sent(link, "mobile.confirm.cleared") == [{"confirmId": card["confirmId"], "outcome": "decided_elsewhere"}]
    assert await _value("quota_failover.policy") == "notify"


async def test_two_phones_answering_one_card_at_once_one_wins(link, phone_key, monkeypatch) -> None:
    _slow_apply(monkeypatch)
    other_key = _trust(OTHER, "iPad")
    await changes.propose("quota_failover.policy", "auto", actor={"kind": "pane", "pane": "lead"}, reason="r")
    approval_id = changes.requests.pending()[0]["approval_id"]
    card = _sent(link, "mobile.confirm")[-1]
    await asyncio.gather(
        link._mobile_settings.on_confirm_answer(_answer_frame(phone_key, card, "approve")),
        link._mobile_settings.on_confirm_answer(_answer_frame(other_key, card, "reject", phone_id=OTHER)),
    )
    await link._mobile_settings.drain()
    status = changes.requests.get(approval_id)["status"]
    answers = {r["phoneId"]: r["state"] for r in _sent(link, "mobile.confirm.answer.result")}
    cleared = _sent(link, "mobile.confirm.cleared")
    assert len(cleared) == 1
    if status == "completed":
        assert answers == {PHONE: "approved", OTHER: "gone"}
        assert cleared[0]["outcome"] == "approved" and await _value("quota_failover.policy") == "auto"
    else:
        assert status == "rejected"
        assert answers == {PHONE: "gone", OTHER: "rejected"}
        assert cleared[0]["outcome"] == "rejected" and await _value("quota_failover.policy") == "notify"


async def test_a_claimed_request_is_not_withdrawn(env) -> None:
    await changes.propose("quota_failover.policy", "auto", actor={"kind": "pane", "pane": "lead"}, reason="r")
    approval_id = changes.requests.pending()[0]["approval_id"]
    assert changes.requests.claim(approval_id) is not None
    assert await changes.withdraw(approval_id, "x") is False
    assert changes.requests.get(approval_id)["status"] == "applying"


async def test_a_phone_cannot_set_or_decide_the_permission_bypass(link, phone_key) -> None:
    await link._mobile_settings.on_set(_set_frame(phone_key, "agentTeam.yolo", "false"))
    assert _results(link)[-1]["reason"] == "read_only"
    assert not mobile_settings.phone_decidable("agentTeam.yolo")


# ── unpairing on the phone ────────────────────────────────────────────────


def _unpair_frame(key: Ed25519PrivateKey, *, req_id: str = "u-1", phone_id: str = PHONE, device_id: str = DEVICE,
                  pairing_id: str | None = None, sent_at: int | None = None) -> dict[str, Any]:
    """Signed for the phone's current pairing here unless ``pairing_id`` says otherwise."""
    if pairing_id is None:
        pairing_id = (mobile_pairing.trusted_phone(phone_id) or {}).get("pairingId") or "no-pairing"
    sent_at = int(time.time() * 1000) if sent_at is None else sent_at
    message = mobile_pairing.unpair_message(req_id, phone_id, device_id, pairing_id, sent_at)
    return {"reqId": req_id, "phoneId": phone_id, "deviceId": device_id, "pairingId": pairing_id,
            "sentAt": sent_at, "sig": mobile_pairing.b64url(key.sign(message))}


@pytest.fixture
def announced(link, monkeypatch) -> list[dict]:
    events: list[dict] = []

    async def broadcast(event: dict, **_kwargs: Any) -> None:
        events.append(event)

    monkeypatch.setattr(app, "broadcast", broadcast)
    return events


def _held_card(confirm_id: str, phone_id: str) -> mobile_settings.Card:
    return mobile_settings.Card(confirm_id=confirm_id, title="t", body="b", items=[],
                                expires_at=int(time.time() * 1000) + 60_000, phone_id=phone_id)


async def test_a_signed_unpair_removes_the_phone_like_the_window_does(link, phone_key, announced) -> None:
    _trust(OTHER)
    mobile_pairing._write_senders({"mobile:a": {"phoneId": PHONE, "lastMsgKeys": {}},
                                   "mobile:b": {"phoneId": OTHER, "lastMsgKeys": {}}})
    for card in (_held_card("mine", PHONE), _held_card("theirs", OTHER), _held_card("all", "")):
        link._mobile_settings.cards[card.confirm_id] = card
    await link._on_mobile_unpair(_unpair_frame(phone_key))
    assert [p["phoneId"] for p in mobile_pairing.load_trusted()] == [OTHER]
    assert list(mobile_pairing.load_senders()) == ["mobile:b"]
    assert sorted(link._mobile_settings.cards) == ["all", "theirs"]
    assert link.sent == [("mobile.devices.revoke", {"phoneId": PHONE}), ("mobile.unpair.ack", {"phoneId": PHONE})]
    assert [e.get("type") for e in announced] == ["p2p.mobile.changed"]


@pytest.mark.parametrize("offset_ms", [-365 * 86400_000, 365 * 86400_000], ids=["clock-far-behind", "clock-far-ahead"])
async def test_no_clock_is_compared(link, phone_key, announced, offset_ms: int) -> None:
    await link._on_mobile_unpair(_unpair_frame(phone_key, sent_at=int(time.time() * 1000) + offset_ms))
    assert mobile_pairing.load_trusted() == []


async def test_the_phone_is_removed_even_when_the_server_does_not_confirm(link, phone_key, announced) -> None:
    link.replies["mobile.devices.revoke"] = {"ok": False, "error": {"code": "NOT_FOUND", "message": "gone"}}
    await link._on_mobile_unpair(_unpair_frame(phone_key))
    assert mobile_pairing.load_trusted() == []


def _bad_sig(key: Ed25519PrivateKey) -> dict[str, Any]:
    frame = _unpair_frame(key)
    frame["sentAt"] += 1  # signed over another time
    return frame


@pytest.mark.parametrize("make", [
    pytest.param(_bad_sig, id="bad-signature"),
    pytest.param(lambda key: _unpair_frame(key, device_id="dev-other"), id="other-device"),
    pytest.param(lambda key: _unpair_frame(Ed25519PrivateKey.generate()), id="another-key"),
    pytest.param(lambda key: {**_unpair_frame(key), "sig": "not-a-signature"}, id="malformed-signature"),
    pytest.param(lambda key: {**_unpair_frame(key), "sentAt": "1"}, id="sent-at-not-a-number"),
    pytest.param(lambda key: _unpair_frame(key, pairing_id=mobile_pairing.new_pairing_id()), id="another-pairing-id"),
    pytest.param(lambda key: {**_unpair_frame(key), "pairingId": mobile_pairing.new_pairing_id()},
                 id="pairing-id-not-the-signed-one"),
    pytest.param(lambda key: {k: v for k, v in _unpair_frame(key).items() if k != "pairingId"}, id="no-pairing-id"),
])
async def test_an_unpair_that_does_not_check_out_changes_nothing(link, phone_key, announced, make) -> None:
    card = _held_card("mine", PHONE)
    link._mobile_settings.cards[card.confirm_id] = card
    mobile_pairing._write_senders({"mobile:a": {"phoneId": PHONE, "lastMsgKeys": {}}})
    await link._on_mobile_unpair(make(phone_key))
    assert link.sent == [("mobile.unpair.ack", {"phoneId": PHONE})] and announced == []
    assert [p["phoneId"] for p in mobile_pairing.load_trusted()] == [PHONE]
    assert list(mobile_pairing.load_senders()) == ["mobile:a"]
    assert list(link._mobile_settings.cards) == ["mine"]


async def test_an_unpair_from_an_untrusted_phone_changes_nothing(link, phone_key, announced) -> None:
    stranger = Ed25519PrivateKey.generate()
    await link._on_mobile_unpair(_unpair_frame(stranger, phone_id="ph-stranger"))
    assert [p["phoneId"] for p in mobile_pairing.load_trusted()] == [PHONE]
    assert link.sent == [("mobile.unpair.ack", {"phoneId": "ph-stranger"})] and announced == []


async def test_the_old_pairings_unpair_does_not_remove_the_phone_once_it_paired_again(link, announced) -> None:
    key = _trust(PHONE)
    frame = _unpair_frame(key)
    await link._on_mobile_unpair(frame)
    assert mobile_pairing.load_trusted() == []
    # Paired again with the same phoneId and the same key: a new pairing id.
    raw = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    mobile_pairing.add_trusted(PHONE, "Pixel", mobile_pairing.b64url(raw), mobile_pairing.new_pairing_id())
    link.sent.clear()
    for again in (frame, _unpair_frame(key, req_id="u-2", pairing_id=frame["pairingId"])):
        await link._on_mobile_unpair(again)
    assert [p["phoneId"] for p in mobile_pairing.load_trusted()] == [PHONE]
    assert link.sent == [("mobile.unpair.ack", {"phoneId": PHONE})] * 2


async def test_the_same_unpair_twice_is_handled_once(link, phone_key, announced) -> None:
    f = _unpair_frame(phone_key)
    args = (PHONE, DEVICE, DEVICE, f["reqId"], f["pairingId"], f["sentAt"], f["sig"])
    assert mobile_pairing.check_unpair(*args) == ""
    assert mobile_pairing.check_unpair(*args) == "replay"


async def test_a_replayed_unpair_is_acknowledged_again(link, phone_key, announced, monkeypatch) -> None:
    frame = _unpair_frame(phone_key)
    real = mobile_pairing.remove_trusted
    monkeypatch.setattr(mobile_pairing, "remove_trusted", lambda _phone_id: False)  # still trusted: a true replay
    await link._on_mobile_unpair(frame)
    link.sent.clear()
    await link._on_mobile_unpair(frame)
    assert link.sent == [("mobile.unpair.ack", {"phoneId": PHONE})]
    monkeypatch.setattr(mobile_pairing, "remove_trusted", real)


async def test_an_unpair_without_a_usable_req_id_is_acknowledged(link, phone_key, announced) -> None:
    await link._on_mobile_unpair({**_unpair_frame(phone_key), "reqId": ""})
    assert [p["phoneId"] for p in mobile_pairing.load_trusted()] == [PHONE]
    assert link.sent == [("mobile.unpair.ack", {"phoneId": PHONE})]


async def test_the_ack_is_sent_even_when_handling_fails(link, phone_key, announced, monkeypatch) -> None:
    def broken(*_args: Any) -> str:
        raise OSError("disk")

    monkeypatch.setattr(mobile_pairing, "check_unpair", broken)
    with pytest.raises(OSError):
        await link._on_mobile_unpair(_unpair_frame(phone_key))
    assert link.sent == [("mobile.unpair.ack", {"phoneId": PHONE})]


async def test_a_phone_paired_before_pairing_ids_is_never_matched(link, announced) -> None:
    key = Ed25519PrivateKey.generate()
    raw = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    mobile_pairing.add_trusted(PHONE, "Pixel", mobile_pairing.b64url(raw))  # no pairing id stored
    for pairing_id in ("", "no-pairing"):
        await link._on_mobile_unpair(_unpair_frame(key, pairing_id=pairing_id))
    assert [p["phoneId"] for p in mobile_pairing.load_trusted()] == [PHONE]
    assert link.sent == [("mobile.unpair.ack", {"phoneId": PHONE})] * 2 and announced == []


async def test_an_unpair_frame_reaches_its_handler(link, phone_key, announced) -> None:
    await link._handle(json.dumps({"type": "mobile.unpair", "payload": _unpair_frame(phone_key)}))
    for _ in range(100):
        if not mobile_pairing.load_trusted():
            break
        await asyncio.sleep(0.01)
    assert mobile_pairing.load_trusted() == []
    for _ in range(100):
        if ("mobile.unpair.ack", {"phoneId": PHONE}) in link.sent:
            break
        await asyncio.sleep(0.01)
    assert link.sent[-1] == ("mobile.unpair.ack", {"phoneId": PHONE})


async def test_removing_a_phone_in_the_window_drops_its_held_cards(link, phone_key, announced) -> None:
    for card in (_held_card("mine", PHONE), _held_card("all", "")):
        link._mobile_settings.cards[card.confirm_id] = card
    assert (await link.revoke_mobile_device(PHONE))["ok"] is True
    assert list(link._mobile_settings.cards) == ["all"]


# ── read-only states ──────────────────────────────────────────────────────


async def test_the_read_only_states_send_only_a_state_or_a_count(link, phone_key, monkeypatch) -> None:
    app.ui_settings_store.set({"agentTeam.yolo": "1", "agentTeam.cliPermission.codex": "force-off",
                               "sync-scopes": {"prompts": True, "mcp": False}})
    guard_runtime.store().rules_add("deny", "rm -rf fake-rule-text", "fake rule note")

    async def scan(*, force: bool = False) -> dict:
        return {"ok": True, "items": [{"id": "a", "kind": "ssh-key", "label": "fake-key-name", "detail": {}},
                                      {"id": "b", "kind": "env", "label": "FAKE_TOKEN_NAME", "detail": {}}]}

    async def snapshot() -> dict:
        return {"devices": [{"deviceId": "d1", "deviceName": "Fake Mac", "trustState": "trusted"},
                            {"deviceId": "d2", "deviceName": "Fake PC", "trustState": "pending"}]}

    credentials_scan.set_service(SimpleNamespace(scan=scan, latest=scan))  # type: ignore[arg-type]
    monkeypatch.setattr(server_link, "network_snapshot", snapshot)
    monkeypatch.setattr(mcp_auth, "external_enabled", lambda: True)
    monkeypatch.setattr(mobile_settings_lists, "_manager", lambda: SimpleNamespace(
        allow_list=lambda platform: {"ok": True, "entries": [{"platform": "telegram", "sender_id": "fake-sender-42"}]},
        pairing_list=lambda platform: {"ok": True, "requests": []},
    ))
    monkeypatch.setattr(webhook_triggers, "listener_settings", lambda db: {"enabled": False, "port": 1})
    monkeypatch.setattr(webhook_ws, "_service", lambda: SimpleNamespace(store=SimpleNamespace(list=lambda: [
        {"id": "t1", "name": "fake-trigger", "kind": "json", "enabled": True, "unattended": True},
        {"id": "t2", "name": "other", "kind": "json", "enabled": True, "unattended": False},
    ])))

    sections = await _catalog(link)
    terminal_on = len(CATEGORY_IDS) - len(DEFAULT_OFF)
    expected = {
        "agentTeam.yolo": "On", "agentTeam.cliPermission": "Codex CLI (OpenAI): Never bypass",
        "guard.rules": "1", "guard.terminal": f"{terminal_on}/{len(CATEGORY_IDS)}",
        "webhooks.accept": "Off", "webhooks.unattended": "1", "channels.allowed": "1", "channels.pairing": "0",
        "mcp.external": "On", "credentials.count": "2", "sync.scope": "Prompts", "devices.trusted": "1",
    }
    for item_id, value in expected.items():
        item = _find(sections, item_id)
        assert isinstance(item["value"], str) and item["label"] and item["label"] != item_id
        assert item == {"id": item_id, "label": item["label"], "type": "state", "value": value,
                        "writable": False, "tier": "c"}
    sent = json.dumps(sections)
    for secret in ("fake-rule-text", "fake rule note", "fake-key-name", "FAKE_TOKEN_NAME", "fake-sender-42",
                   "Fake Mac", "Fake PC"):
        assert secret not in sent
    # The window's sidebar order; credentials appears with its state only.
    order = ["general", "statusBadges", "appLock", "accounts", "cliAgents", "agents", "taskRouting", "security",
             "webhooks", "channels", "mcp", "credentials", "sharing", "cross-device", "extensions", "updates"]
    ids = [s["id"] for s in sections]
    assert ids == [i for i in order if i in ids] and {"security", "mcp", "credentials"} <= set(ids)


def _host_answers(monkeypatch, answer: dict) -> None:
    from agent_team_backend import host_settings_state

    async def request_state() -> dict:
        return answer

    monkeypatch.setattr(host_settings_state, "request_state", request_state)


async def test_browser_control_and_plugin_permissions_send_only_switches_and_counts(link, phone_key,
                                                                                     monkeypatch) -> None:
    _host_answers(monkeypatch, {
        "ok": True,
        "browser": {"firstPartyTools": True, "installed": True, "disabled": False},
        "plugins": {"installed": 4, "withGrants": 2, "shellFull": 1, "nativeBackendsEnabled": False},
    })
    sections = await _catalog(link)
    expected = {
        "extensions.browserControl": "On",
        "extensions.permissions": "4 installed · 2 with permissions · 1 with full shell access",
        "extensions.nativeBackends": "Off",
    }
    for item_id, value in expected.items():
        item = _find(sections, item_id)
        assert item == {"id": item_id, "label": item["label"], "type": "state", "value": value,
                        "writable": False, "tier": "c"}
    assert [s["id"] for s in sections][-2:] == ["extensions", "updates"]


@pytest.mark.parametrize("browser", [
    {"firstPartyTools": False, "installed": True, "disabled": False},
    {"firstPartyTools": True, "installed": False, "disabled": False},
    {"firstPartyTools": True, "installed": True, "disabled": True},
])
async def test_browser_control_is_off_unless_every_switch_allows_it(link, phone_key, monkeypatch,
                                                                    browser: dict) -> None:
    _host_answers(monkeypatch, {"ok": True, "browser": browser, "plugins": {}})
    assert _find(await _catalog(link), "extensions.browserControl")["value"] == "Off"


async def test_without_the_hosts_answer_the_rows_say_unavailable_never_off(link, phone_key, monkeypatch) -> None:
    from agent_team_backend import app_lock_host, host_settings_state

    async def no_answer(event: dict) -> bool:
        return True  # sent, but the Host never answers

    monkeypatch.setattr(app, "unicast_host", no_answer)
    monkeypatch.setattr(host_settings_state, "ANSWER_TIMEOUT_S", 0.01)
    monkeypatch.setattr(app_lock_host, "ANSWER_TIMEOUT_S", 0.01)
    sections = await _catalog(link)
    for item_id in ("extensions.browserControl", "extensions.permissions", "extensions.nativeBackends"):
        assert _find(sections, item_id)["value"] == "Unavailable"
    zh = await _catalog(link, "zh-TW")
    assert _find(zh, "extensions.browserControl")["value"] == "無法使用"


async def test_permission_bypass_reads_as_the_window_stores_it(link, phone_key) -> None:
    assert _find(await _catalog(link), "agentTeam.yolo")["value"] == "On"  # unset is on
    app.ui_settings_store.set({"agentTeam.yolo": "0"})
    assert _find(await _catalog(link), "agentTeam.yolo")["value"] == "Off"
    assert _find(await _catalog(link), "agentTeam.cliPermission")["value"] == "Follow global"


# ── no key leaves in a setting ────────────────────────────────────────────


def _fake_key() -> str:
    """Shaped like a key, made for one test and never written down."""
    return "sk" + "-" + secrets.token_hex(24)


def _leaves(link, key: str) -> bool:
    """Whether ``key`` is in anything sent, signed bodies included."""
    return any(key in json.dumps([f, _opened(verb, f)], ensure_ascii=False) for verb, f in link.sent)


def test_every_setting_in_the_catalog_is_of_a_type_that_holds_no_key() -> None:
    specs = [reg.lookup(i.key) for i in mobile_settings._all_items() if isinstance(i, mobile_settings.Setting)]
    assert specs and {s.type for s in specs} <= set(mobile_settings.SENT_TYPES)


def test_the_free_text_a_phone_sees_is_the_reviewed_list() -> None:
    """A new text field is a decision, not a side effect: check it can hold no
    credential, then add it here."""
    assert {f"{i.id}.{f.id}" for i in mobile_settings._all_items() if isinstance(i, mobile_settings.ListItem)
            for f in i.fields if f.type == "text"} == {
        "statusBadges.name", "cli_profiles.label", "cliAgents.model", "cliAgents.effort", "agents.name",
        "taskRouting.model", "chatBots.name"}


async def test_a_setting_of_another_type_is_not_sent(link, phone_key, monkeypatch) -> None:
    key = _fake_key()
    lookup = reg.lookup

    async def stored() -> str:
        return key

    def as_text(name: str) -> Any:
        spec = lookup(name)
        if name != "agentTeam.loopFailoverResume":
            return spec
        return SimpleNamespace(**{**vars(spec), "type": "text", "store": SimpleNamespace(read=stored)})

    async def read(spec: Any) -> Any:
        return await spec.store.read()

    monkeypatch.setattr(reg, "lookup", as_text)
    monkeypatch.setattr(reg, "read", read)
    item = mobile_settings.item_by_id("agentTeam.loopFailoverResume")
    assert await mobile_settings._describe(item, "en-US") is None


async def test_a_row_sends_only_what_its_list_declares(monkeypatch) -> None:
    key = _fake_key()

    async def rows(_lang: str) -> list[dict[str, Any]]:
        return [{"rowId": "r", "label": "L", "detail": "D", "url": key, "actions": [], "_x": key,
                 "values": {"enabled": True, "token": key}}]

    item = mobile_settings.ListItem("x", "webhooks.triggers", "b", rows, fields=(
        mobile_settings.Field("enabled", "settings.cliAgents.filter-enabled", "bool", None),))
    described = await mobile_settings._describe_list(item, "en-US")
    assert described["rows"] == [{"rowId": "r", "label": "L", "detail": "D", "values": {"enabled": True},
                                  "actions": []}]


async def test_a_key_typed_as_a_name_is_masked_in_every_list(link, phone_key, routing, monkeypatch) -> None:
    key = _fake_key()
    profiles = [{"id": "p-claude", "agentKey": "claude", "name": key}]
    monkeypatch.setattr(app, "cli_profiles_store", SimpleNamespace(list=lambda: {
        "profiles": profiles, "defaults": {}, "defaultNames": {}, "paneDefaults": {}, "slotOrder": {},
        "homeOwners": {}}), raising=False)
    routing.save_global({"categories": [{"name": "Images", "hint": key, "picks": [{"cli": "claude", "model": key}]}]})
    app.ui_settings_store.set({
        "agentTeam.statusBadges": json.dumps({"running": {"labels": {"en-US": key}}}),
        "agentTeam.cliModel.claude": {"model": key},
        "agent-team:agent-identities": [{"id": "a-1", "agentKey": "claude", "name": key}]})
    sections = await _catalog(link)
    await link._mobile_settings.on_get({"phoneId": PHONE, "reqId": "g-1"})
    assert not _leaves(link, key)
    for item_id, row_id, field in (("cli_profiles", "claude/p-claude", "label"), ("agents", "a-1", "name"),
                                   ("cliAgents", "claude", "model"), ("taskRouting", "0:0", "model"),
                                   ("statusBadges", "running", "name")):
        row = next(r for r in _find(sections, item_id)["rows"] if r["rowId"] == row_id)
        assert mobile_settings.mobile_mask.MASK in row["values"][field], item_id
    accounts = next(f for f in _find(sections, "taskRouting")["fields"] if f["id"] == "account")["options"]
    assert accounts[1]["value"] == "p-claude" and mobile_settings.mobile_mask.MASK in accounts[1]["label"]


async def test_a_masked_name_sent_back_is_no_change(link, phone_key) -> None:
    key = _fake_key()
    app.ui_settings_store.set({"agentTeam.cliModel.claude": {"model": key}})
    row = next(r for r in _find(await _catalog(link), "cliAgents")["rows"] if r["rowId"] == "claude")
    masked = row["values"]["model"]

    async def put(value: str, req_id: str) -> dict:
        await link._mobile_settings.on_set(_set_frame(phone_key, "cliAgents.model", json.dumps(value),
                                                      row_id="claude", req_id=req_id))
        return _results(link)[-1]

    assert (await put(masked, "r-1"))["state"] == "unchanged"
    # Edited around the mask: the key it stands for must not be overwritten by it.
    assert (await put(masked + "x", "r-2"))["reason"] == "invalid_value"
    assert app.ui_settings_store.get()["agentTeam.cliModel.claude"] == {"model": key}
    assert (await put("opus", "r-3"))["state"] == "applied"
    assert app.ui_settings_store.get()["agentTeam.cliModel.claude"] == {"model": "opus"}
    assert not _leaves(link, key)


async def test_the_phones_own_change_and_action_cards_show_no_key(link, phone_key, routing) -> None:
    key = _fake_key()
    routing.save_global({"categories": [{"name": key, "hint": "", "picks": [
        {"cli": "claude", "model": key}, {"cli": "codex"}]}]})
    await link._mobile_settings.on_set(_set_frame(phone_key, "taskRouting.model", "\"m2\"", row_id="0:0"))
    assert _results(link)[-1]["state"] == "needs_confirm"
    await link._mobile_settings.on_action(_action_frame(phone_key, "taskRouting.removePick", row_id="0:0"))
    assert len(_sent(link, "mobile.confirm")) == 2
    assert not _leaves(link, key)


async def test_an_agents_settings_card_shows_no_key_in_the_askers_name(link, phone_key) -> None:
    key = _fake_key()
    await changes.propose("quota_failover.policy", "auto", actor={"kind": "pane", "pane": key}, reason="r")
    assert len(_sent(link, "mobile.confirm")) == 1
    assert not _leaves(link, key)


async def test_a_masked_account_name_sent_back_does_not_rename_it(link, phone_key, monkeypatch) -> None:
    key, renamed = _fake_key(), []
    monkeypatch.setattr(app, "cli_profiles_store", SimpleNamespace(
        list=lambda: {"profiles": [{"id": "p1", "agentKey": "claude", "name": key}], "defaults": {}, "defaultNames": {},
                      "paneDefaults": {}, "slotOrder": {}, "homeOwners": {}},
        rename=lambda slot, name: renamed.append((slot, name))), raising=False)
    row = next(r for r in _find(await _catalog(link), "cli_profiles")["rows"] if r["rowId"] == "claude/p1")
    for n, value in enumerate((row["values"]["label"], row["values"]["label"] + " 2")):
        await link._mobile_settings.on_set(_set_frame(phone_key, "cli_profiles.label", json.dumps(value),
                                                      row_id="claude/p1", req_id=f"r-{n}"))
    assert [r["state"] for r in _results(link)] == ["unchanged", "refused"] and renamed == []


async def test_a_masked_model_sent_back_asks_nothing(link, phone_key, routing) -> None:
    key = _fake_key()
    routing.save_global({"categories": [{"name": "Images", "hint": "", "picks": [{"cli": "claude", "model": key}]}]})
    masked = _find(await _catalog(link), "taskRouting")["rows"][0]["values"]["model"]
    await link._mobile_settings.on_set(_set_frame(phone_key, "taskRouting.model", json.dumps(masked), row_id="0:0"))
    assert _results(link)[-1]["state"] == "unchanged" and _sent(link, "mobile.confirm") == []
    assert routing.read_global()["categories"][0]["picks"][0]["model"] == key


async def test_webhook_and_bot_rows_mask_a_key_and_keep_every_field(monkeypatch) -> None:
    key = _fake_key()
    monkeypatch.setattr(webhook_ws, "_service", lambda: SimpleNamespace(store=SimpleNamespace(list=lambda: [
        {"id": "w1", "name": key, "kind": "github", "enabled": True}])))
    bots = SimpleNamespace(list=lambda: {"platforms": [
        {"platform": "telegram", "accounts": [{"account": "default", "name": key, "enabled": True}]}]})
    monkeypatch.setattr(mobile_settings_lists, "_manager", lambda: bots)
    hook, bot = [(await mobile_settings._describe_list(mobile_settings.list_by_id(i)[0], "en-US"))["rows"][0]
                 for i in ("webhooks", "chatBots")]
    assert key not in json.dumps([hook, bot])
    assert (hook["rowId"], hook["detail"], hook["values"]) == ("w1", "github", {"enabled": True})
    assert (bot["rowId"], bot["detail"], set(bot["values"])) == ("telegram/default", "telegram", {"enabled", "name"})


def test_a_settings_card_says_when_a_name_on_it_is_masked() -> None:
    note = change_gate_text.s("hidden_content", "en-US")
    for label, hides in (("Work", False), (_fake_key(), True)):
        items = [{"id": "x", "label": mobile_settings.shown(label)}]
        assert (mobile_settings._told("Rename", items, "en-US") == f"Rename\n{note}") is hides
