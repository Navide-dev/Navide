"""Agents' change requests (change_gate) as confirmation cards on the paired
phones, and the phone's Revoke All (protocol.md "Confirmation cards", "sharing")."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from agent_team_backend import change_gate, change_gate_text, mobile_gate_cards, mobile_pairing, mobile_settings
from agent_team_backend import mobile_settings_lists, server_link, settings_registry, share_links, user_commands
from agent_team_backend import settings_changes as changes
from agent_team_backend.guard import runtime as guard
from agent_team_backend.guard import runtime as guard_runtime

from . import mobile_sealed_phone
from .test_mobile_settings import (  # noqa: F401 - env, link and phone_key are fixtures
    DEVICE, OTHER, PHONE, _action_frame, _answer_frame, _sent, _trust, env, link, phone_key,
)

TG = {"channel": "telegram", "chat_id": "42", "lang": "en"}


@pytest.fixture
def gate(env, link, monkeypatch):
    from agent_team_backend import app

    change_gate._reset_for_test()
    user_commands._reset_for_test()
    change_gate._set_audit_for_test(change_gate.ChangeAudit(app.database))
    seen: dict[str, list[Any]] = {"announced": [], "chat": []}

    async def announce(req: dict) -> None:
        seen["announced"].append(req)

    async def to_chat(ref: dict, req: dict) -> bool:
        seen["chat"].append((ref, req))
        return True

    change_gate.announce_request = announce
    change_gate.post_request_to_chat = to_chat

    async def listener(request: dict) -> None:
        # The phones' pushes run in the background; wait for them here.
        await server_link._on_gate_request(request)
        await link._mobile_settings.drain()

    monkeypatch.setattr(change_gate, "request_listeners", [listener])
    yield seen
    change_gate._reset_for_test()
    change_gate._set_audit_for_test(None)
    user_commands._reset_for_test()


def _actor() -> dict[str, Any]:
    return {"kind": "pane", "pane_id": "p-1", "pane_name": "lead", "workspace": "/ws"}


def _applier(applied: list):
    async def apply(items: list[dict]) -> list[dict]:
        applied.extend(i["id"] for i in items)
        return [{"id": i["id"], "ok": True} for i in items]
    return apply


async def _request(applied: list, targets: list[dict] | None = None, kind: str = "scheduler.delete",
                   **kwargs: Any) -> str:
    out = await change_gate.run(_actor(), kind, "x", targets or [{"id": "job-1", "label": "Nightly build"}],
                                "/ws", "", _applier(applied), **kwargs)
    assert out["status"] == "pending_confirmation", out
    return out["request_id"]


def _gate_cards(link) -> list[dict]:
    return [c for c in _sent(link, "mobile.confirm") if c["confirmId"].startswith(mobile_gate_cards.ID_PREFIX)]


def _pick_frame(key: Ed25519PrivateKey, card: dict[str, Any], selected: list[str]) -> dict[str, Any]:
    return _answer_frame(key, card, "approve", selected=selected)


def _result(link) -> dict:
    return _sent(link, "mobile.confirm.answer.result")[-1]


# ── cards out ─────────────────────────────────────────────────────────────


async def test_a_pending_request_sends_the_window_card_to_every_phone(gate, link, phone_key) -> None:
    rid = await _request([])
    [card] = _gate_cards(link)
    words = change_gate_text.window_card(change_gate.requests.get(rid).public(), "en-US")
    assert card["confirmId"].startswith("gate:") and card["phoneId"] == PHONE
    assert card["title"] == words["title"]
    assert card["items"] == [{"id": "i0", "label": "\n".join(words["items"][0]["lines"])}]
    assert "selectable" not in card
    assert card["expiresAt"] == int(change_gate.requests.get(rid).expires_at * 1000)


async def test_the_card_follows_the_phones_language(gate, link, phone_key) -> None:
    mobile_settings.set_phone_locale(PHONE, "zh-Hant-TW")
    rid = await _request([])
    [card] = _gate_cards(link)
    assert card["title"] == change_gate_text.window_card(change_gate.requests.get(rid).public(), "zh-TW")["title"]


async def test_the_phone_is_told_the_pane_was_instructed_before_too(gate, link, phone_key, monkeypatch) -> None:
    monkeypatch.setattr(guard, "master_cached", lambda: True)
    mobile_settings.set_phone_locale(PHONE, "zh-Hant-TW")
    user_commands.note_typed("p-1", "tidy the schedule\r")
    user_commands.injected("p-1", "[Navide MSG] from: peer\nhello", "i-1")
    out = await change_gate.run(_actor(), "scheduler.delete", "x", [{"id": "job-1", "label": "Nightly build"}],
                                "/ws", "local", _applier([]))
    assert out["status"] == "pending_confirmation", out
    [card] = _gate_cards(link)
    assert card["body"].split("\n")[0] == change_gate_text.s("instructed_before", "zh-TW")


async def test_no_card_without_a_paired_phone(gate, link, env) -> None:
    await _request([])
    assert _gate_cards(link) == []


@pytest.mark.parametrize("kind", ["pairing.remove", "plugin.network_off", "developer.apply", "channel.bind_group",
                                  "plugin.web_credential_use_high"])
async def test_trust_window_only_and_direct_chat_only_kinds_send_no_card(gate, link, phone_key, kind) -> None:
    await _request([], kind=kind)
    assert _gate_cards(link) == []


async def test_a_request_the_window_does_not_show_sends_no_card(gate, link, phone_key) -> None:
    await _request([], window=False)
    assert _gate_cards(link) == []


# ── decided elsewhere ─────────────────────────────────────────────────────


async def test_the_window_deciding_clears_the_phone_card(gate, link, phone_key) -> None:
    applied: list = []
    rid = await _request(applied)
    [card] = _gate_cards(link)
    await change_gate.decide(rid, True)
    assert applied == ["job-1"]
    assert _sent(link, "mobile.confirm.cleared")[-1] == {"confirmId": card["confirmId"], "outcome": "decided_elsewhere"}
    await link._mobile_settings.on_confirm_answer(_answer_frame(phone_key, card, "reject"))
    assert _result(link)["state"] == "gone"


async def test_a_chat_button_clears_the_phone_card(gate, link, phone_key) -> None:
    applied: list = []
    rid = await _request(applied)
    [card] = _gate_cards(link)
    rec = change_gate.requests.get(rid)
    rec.chat_ref = dict(TG)
    assert await change_gate.resend_in_chat(lambda ref: ref is rec.chat_ref) == 1
    await change_gate.cards_sent()
    token = next(t for t, d in rec.button_tokens.items() if d == "reject")
    out = await change_gate.decide_by_button(token, presser_is_allowed=True, pressed_in=TG)
    assert out["status"] == "rejected" and applied == []
    assert _sent(link, "mobile.confirm.cleared")[-1] == {"confirmId": card["confirmId"], "outcome": "decided_elsewhere"}


async def test_an_expired_request_clears_the_card_as_expired(gate, link, phone_key) -> None:
    decision = await change_gate.authorize(_actor(), "scheduler.delete", "x", [{"id": "job-1"}], "/ws",
                                           apply=_applier([]), ttl_s=0.3)
    assert decision.decision == "request"
    await link._mobile_settings.drain()
    [card] = _gate_cards(link)
    await asyncio.sleep(0.6)
    assert _sent(link, "mobile.confirm.cleared")[-1] == {"confirmId": card["confirmId"], "outcome": "expired"}
    assert link._mobile_settings.cards == {}


async def test_a_request_settled_as_expired_elsewhere_clears_as_expired(gate, link, phone_key) -> None:
    rid = await _request([])
    [card] = _gate_cards(link)
    assert await change_gate.settle(rid, "expired")
    assert _sent(link, "mobile.confirm.cleared")[-1] == {"confirmId": card["confirmId"], "outcome": "expired"}


# ── the phone's answer ────────────────────────────────────────────────────


async def test_a_phone_approval_carries_it_out_and_clears_the_window_and_chat(gate, link, phone_key) -> None:
    applied: list = []
    rid = await _request(applied)
    rec = change_gate.requests.get(rid)
    rec.chat_ref = dict(TG)
    await change_gate.resend_in_chat(lambda ref: ref is rec.chat_ref)
    await change_gate.cards_sent()
    tokens = list(rec.button_tokens)
    [card] = _gate_cards(link)
    await link._mobile_settings.on_confirm_answer(_answer_frame(phone_key, card, "approve"))
    assert _result(link)["state"] == "approved" and applied == ["job-1"]
    assert rec.status == "completed"
    # The window hears it settled, as for its own decision; the chat's buttons answer nothing now.
    assert gate["announced"][-1]["status"] == "completed"
    out = await change_gate.decide_by_button(tokens[0], presser_is_allowed=True, pressed_in=TG)
    assert out["error_code"] == "spent"
    assert _sent(link, "mobile.confirm.cleared")[-1] == {"confirmId": card["confirmId"], "outcome": "approved"}


async def test_a_phone_rejection_turns_it_down(gate, link, phone_key) -> None:
    applied: list = []
    rid = await _request(applied)
    [card] = _gate_cards(link)
    await link._mobile_settings.on_confirm_answer(_answer_frame(phone_key, card, "reject"))
    assert _result(link)["state"] == "rejected" and applied == []
    assert change_gate.requests.get(rid).status == "rejected"
    assert gate["announced"][-1]["status"] == "rejected"
    assert _sent(link, "mobile.confirm.cleared")[-1]["outcome"] == "rejected"


@pytest.mark.parametrize("decision", ["approve", "reject"])
async def test_a_phone_never_answers_a_notice_only_card(gate, link, phone_key, monkeypatch, decision) -> None:
    # A notice-only kind is also kept to a direct chat, so no card goes out
    # today; however one came to be on a phone, it is a notice and its
    # answer is refused, as a chat button's is (change_gate.decide_by_button).
    kind = "plugin.web_credential_use_high"
    assert kind in change_gate.NOTICE_ONLY_KINDS
    monkeypatch.setattr(mobile_gate_cards, "phone_may_decide", lambda request: request.get("status") == "pending")
    applied: list = []
    rid = await _request(applied, [{"id": "s1", "label": "https://example.com"},
                                   {"id": "s2", "label": "https://example.org"}], kind=kind)
    [card] = _gate_cards(link)
    assert card["noticeOnly"] is True and "selectable" not in card
    # One answer per card and phone (a second is a replay), so each decision gets its own card.
    await link._mobile_settings.on_confirm_answer(_answer_frame(phone_key, card, decision))
    result = _result(link)
    assert (result["state"], result["reason"]) == ("refused", "read_only")
    assert change_gate.requests.get(rid).status == "pending" and applied == []
    assert _sent(link, "mobile.confirm.cleared") == []


async def test_only_a_notice_only_card_says_so(gate, link, phone_key) -> None:
    await _request([])
    [card] = _gate_cards(link)
    assert "noticeOnly" not in card


async def test_any_trusted_phone_may_answer_the_first_wins(gate, link, phone_key) -> None:
    other = _trust(OTHER, "iPad")
    applied: list = []
    await _request(applied)
    cards = {c["phoneId"]: c for c in _gate_cards(link)}
    assert set(cards) == {PHONE, OTHER}
    await link._mobile_settings.on_confirm_answer(_answer_frame(other, cards[OTHER], "approve", phone_id=OTHER))
    assert _result(link)["state"] == "approved"
    await link._mobile_settings.on_confirm_answer(_answer_frame(phone_key, cards[PHONE], "reject", req_id="c-2"))
    assert _result(link)["state"] == "gone" and applied == ["job-1"]


async def test_ticked_items_alone_are_carried_out(gate, link, phone_key) -> None:
    applied: list = []
    await _request(applied, [{"id": f"job-{n}", "label": f"Job {n}"} for n in range(3)])
    [card] = _gate_cards(link)
    assert card["selectable"] is True and [i["id"] for i in card["items"]] == ["i0", "i1", "i2"]
    await link._mobile_settings.on_confirm_answer(_pick_frame(phone_key, card, ["i0", "i2"]))
    assert _result(link)["state"] == "approved"
    assert applied == ["job-0", "job-2"]


@pytest.mark.parametrize("case", ["unknown-id", "empty", "repeated"])
async def test_a_bad_selection_is_refused(gate, link, phone_key, case: str) -> None:
    applied: list = []
    rid = await _request(applied, [{"id": f"job-{n}"} for n in range(2)])
    [card] = _gate_cards(link)
    frame = {
        "unknown-id": lambda: _pick_frame(phone_key, card, ["i9"]),
        "empty": lambda: _pick_frame(phone_key, card, []),
        "repeated": lambda: _pick_frame(phone_key, card, ["i0", "i0"]),
    }[case]()
    await link._mobile_settings.on_confirm_answer(frame)
    result = _result(link)
    assert (result["state"], result["reason"]) == ("refused", "bad_request")
    assert applied == [] and change_gate.requests.get(rid).status == "pending"


async def test_a_selection_on_a_one_item_card_is_refused(gate, link, phone_key) -> None:
    await _request([])
    [card] = _gate_cards(link)
    await link._mobile_settings.on_confirm_answer(_pick_frame(phone_key, card, ["i0"]))
    assert _result(link)["reason"] == "bad_request"


async def test_untrusted_and_unsigned_answers_are_refused(gate, link, phone_key) -> None:
    applied: list = []
    rid = await _request(applied)
    [card] = _gate_cards(link)
    stranger = Ed25519PrivateKey.generate()
    await link._mobile_settings.on_confirm_answer(_answer_frame(stranger, card, "approve", phone_id="ph-x"))
    assert _result(link) == {"phoneId": "ph-x", "reqId": "c-1", "state": "refused", "reason": "e2e_required"}
    forged = _answer_frame(Ed25519PrivateKey.generate(), card, "approve")
    await link._mobile_settings.on_confirm_answer(forged)
    assert _result(link)["reason"] == "bad_signature"
    unsigned = {k: v for k, v in _answer_frame(phone_key, card, "approve").items() if k != "sig"}
    await link._mobile_settings.on_confirm_answer(unsigned)
    assert _result(link)["reason"] == "bad_signature"
    assert applied == [] and change_gate.requests.get(rid).status == "pending"


# ── nothing leaks ─────────────────────────────────────────────────────────


async def test_a_share_link_never_reaches_the_phone_while_guard_is_on(gate, link, phone_key) -> None:
    # Built at runtime: a link of the real shape, with a made-up key.
    url = f"{share_links.SHARE_BASE}/s/{'L' * 22}#k={'q' * 43}"
    path = "/Users/someone/ws/.agent-team/plans/secret-plan_abc123.html"
    targets = [{"id": path, "label": f"Plan {url}", "detail": {"url": url}},
               {"id": "lnk-2", "label": f"Old link {url}"}]
    await change_gate.run(_actor(), "share.create", f"Share {url}", targets, "/ws", "", _applier([]))
    await change_gate.run(_actor(), "share.revoke", f"Revoke {url}", targets[1:], "/ws", "", _applier([]))
    cards = _gate_cards(link)
    assert len(cards) == 2
    sent = json.dumps(cards, ensure_ascii=False)
    assert url not in sent and "#k=" not in sent and "q" * 43 not in sent and "L" * 22 not in sent
    assert path not in sent  # item ids stay on the computer


@pytest.mark.parametrize("on", [True, False], ids=["guard on", "guard off"])
async def test_a_phones_card_is_masked_by_guards_switch(gate, link, phone_key, monkeypatch, on) -> None:
    from agent_team_backend.channels import secret_values

    monkeypatch.setattr(secret_values, "on", lambda: on)
    value = "Ab3x" + "Y7qLm2Zp9Wd4"  # made up here, not a credential
    url = f"{share_links.SHARE_BASE}/s/{'L' * 22}"
    # Apart, as one label with both is longer than a card shows.
    await _request([], [{"id": "job-1", "label": f'Nightly {{"password": "{value}"}}'}, {"id": "job-2", "label": url}])
    [card] = _gate_cards(link)
    sent = json.dumps(card, ensure_ascii=False)
    assert "Nightly" in sent and (value in sent) is not on and (url in sent) is not on


async def test_a_rule_that_reads_as_a_secret_is_masked_on_a_phones_card(gate, link, phone_key) -> None:
    guard_runtime.store().set_enabled(True)
    key = "a1B2" * 10  # made up here
    await _request([], [{"id": "job-1", "label": f"Nightly curl -H 'Authorization: Bearer {key}'"}])
    [card] = _gate_cards(link)
    assert "Nightly" in json.dumps(card) and key not in json.dumps(card)


@pytest.mark.parametrize("guard_on", [True, False])
async def test_a_setting_no_phone_decides_sends_no_card_and_no_value(gate, link, phone_key, guard_on: bool) -> None:
    key = "a1B2" * 10  # made up here
    rule = "curl -H 'Authorization: " + f"Bearer {key}'"
    guard_runtime.store().set_enabled(guard_on)
    await settings_registry.lookup("guard.allow_prefixes").store.write(["ls"])
    change = changes.audit().add(key="guard.allow_prefixes", old=["ls", "git status", rule], new=["ls"], tier="b", actor=_actor(),
                                 reason="r", status="applied")
    out = await changes.reset(change_id=change["id"], actor=_actor(), reason="r", gate_actor=_actor())
    assert out["status"] == "needs-user", out
    await link._mobile_settings.drain()
    # It waits for the user in the window and in their chat; the phone's settings do not list it.
    assert [rec.kind for rec in change_gate.requests.pending()] == ["setting.set"]
    assert _sent(link, "mobile.confirm") == []
    read = [_sent(link, verb) for verb in {verb for verb, _ in link.sent}]  # opened, as the phone reads it
    assert key not in json.dumps(read, default=str)


# ── settings cards are unchanged ──────────────────────────────────────────


async def test_settings_cards_keep_their_own_ids_and_flow(gate, link, phone_key) -> None:
    await _request([])
    out = await changes.propose("quota_failover.policy", "auto", actor={"kind": "pane", "pane": "lead"}, reason="r")
    assert out["status"] == "needs-user"
    settings_card = [c for c in _sent(link, "mobile.confirm") if not c["confirmId"].startswith("gate:")][-1]
    assert ":" not in settings_card["confirmId"] and "selectable" not in settings_card
    await link._mobile_settings.on_confirm_answer(_answer_frame(phone_key, settings_card, "approve"))
    assert _result(link)["state"] == "approved"
    assert changes.requests.pending() == []
    assert len(change_gate.requests.pending()) == 1  # the agent's change request still waits


# ── Revoke All from the phone ─────────────────────────────────────────────


@pytest.fixture
def shares(monkeypatch):
    state: dict[str, Any] = {"links": [{"linkId": "a", "title": "Plan A", "active": True},
                                       {"linkId": "b", "title": "Plan B", "active": True}], "revoked_all": 0}

    async def client() -> object:
        return object()

    async def list_links(_client: Any) -> list[dict]:
        return list(state["links"])

    async def revoke_all(_client: Any, device_id: str = "") -> dict:
        state["revoked_all"] += 1
        return {"ok": True}

    monkeypatch.setattr(mobile_settings_lists, "_share_client", client)
    monkeypatch.setattr(share_links, "list_links", list_links)
    monkeypatch.setattr(share_links, "revoke_all", revoke_all)
    return state


async def test_revoke_all_only_asks_on_a_card(link, phone_key, shares) -> None:
    await link._mobile_settings.on_action(_action_frame(phone_key, "share.revoke_all"))
    result = _sent(link, "mobile.settings.action.result")[-1]
    assert result["state"] == "needs_confirm" and shares["revoked_all"] == 0
    card = _sent(link, "mobile.confirm")[-1]
    assert card["confirmId"] == result["confirmId"] and card["phoneId"] == PHONE
    assert card["title"] == mobile_settings.text("settings.cloud.share.revoke-all", "en-US")
    assert card["body"] == "Revoke all 2 active share links? This can't be undone."
    assert card["items"] == []
    await link._mobile_settings.on_confirm_answer(_answer_frame(phone_key, card, "approve"))
    assert _sent(link, "mobile.confirm.answer.result")[-1]["state"] == "approved"
    assert shares["revoked_all"] == 1


async def test_revoke_all_turned_down_revokes_nothing(link, phone_key, shares) -> None:
    await link._mobile_settings.on_action(_action_frame(phone_key, "share.revoke_all"))
    card = _sent(link, "mobile.confirm")[-1]
    await link._mobile_settings.on_confirm_answer(_answer_frame(phone_key, card, "reject"))
    assert shares["revoked_all"] == 0


async def test_revoke_all_with_no_link_is_refused(link, phone_key, shares) -> None:
    shares["links"] = []
    await link._mobile_settings.on_action(_action_frame(phone_key, "share.revoke_all"))
    assert _sent(link, "mobile.settings.action.result")[-1]["reason"] == "invalid_value"
    assert _sent(link, "mobile.confirm") == []


async def test_revoke_all_is_a_tier_b_action_in_the_share_group(link, phone_key) -> None:
    action = mobile_settings.action_by_id("share.revoke_all")
    assert action is not None and action.tier == "b" and action.card is not None


DESTRUCTIVE_ACTIONS = {"share.revoke_all", "cli_profiles.delete", "channels.bot.remove",
                       "channels.binding.unbind", "share.revoke", "taskRouting.removePick"}


def test_exactly_these_actions_are_destructive() -> None:
    declared = [*mobile_settings._all_items(), *mobile_settings_lists.row_actions()]
    marked = {a.id for a in declared if isinstance(a, mobile_settings.Action) and a.destructive}
    assert marked == DESTRUCTIVE_ACTIONS


async def test_only_destructive_actions_are_marked_in_the_catalog(link, phone_key, shares) -> None:
    await link._mobile_settings.on_list({"reqId": "l-1", "phoneId": PHONE, "deviceId": DEVICE, "locale": "en-US"})
    catalog = _sent(link, "mobile.settings.catalog")[-1]
    items = [i for s in catalog["sections"] for g in s["groups"] for i in g["items"]]
    marked = [i["id"] for i in items if "destructive" in i]
    assert marked == ["share.revoke_all"]
    revoke_all = next(i for i in items if i["id"] == "share.revoke_all")
    assert revoke_all["destructive"] is True
    assert set(revoke_all) == {"id", "label", "type", "value", "writable", "tier", "actionId", "destructive"}
    row_actions = [a for i in items for r in i.get("rows", []) for a in r["actions"]]
    assert any(a["actionId"] == "share.revoke" for a in row_actions)
    for a in row_actions:
        if a["actionId"] in DESTRUCTIVE_ACTIONS:
            assert a["destructive"] is True
        else:
            assert "destructive" not in a


async def test_revoke_all_card_is_destructive_and_answered_without_it(link, phone_key, shares) -> None:
    await link._mobile_settings.on_action(_action_frame(phone_key, "share.revoke_all"))
    card = _sent(link, "mobile.confirm")[-1]
    assert card["destructive"] is True
    assert set(card) == {"confirmId", "title", "body", "items", "expiresAt", "phoneId", "destructive"}
    # _answer_frame sends the digest of title, body, items and expiresAt alone.
    await link._mobile_settings.on_confirm_answer(_answer_frame(phone_key, card, "approve"))
    assert _result(link)["state"] == "approved" and shares["revoked_all"] == 1


def test_the_gate_kinds_map_to_destructive_catalog_actions() -> None:
    for kind, action_id in mobile_gate_cards.KIND_ACTIONS.items():
        action = mobile_settings.action_by_id(action_id)
        assert action is not None and action.destructive, kind
        assert mobile_gate_cards.destructive({"kind": kind}) is True
    assert mobile_gate_cards.destructive({"kind": "scheduler.delete"}) is False
    assert mobile_gate_cards.destructive({}) is False


async def test_a_gate_card_is_destructive_only_for_a_destructive_kind(gate, link, phone_key) -> None:
    await _request([], kind="scheduler.disable")
    assert "destructive" not in _gate_cards(link)[-1]
    await _request([], [{"id": "a", "label": "Plan A"}, {"id": "b", "label": "Plan B"}], kind="share.revoke")
    card = _gate_cards(link)[-1]
    assert card["destructive"] is True and card["selectable"] is True
    await link._mobile_settings.on_confirm_answer(_pick_frame(phone_key, card, ["i1"]))
    assert _result(link)["state"] == "approved"


async def test_a_reconnect_sends_the_destructive_mark_again(gate, link, phone_key) -> None:
    await _request([], kind="share.revoke")
    [again] = await _reconnect(link)
    assert again["destructive"] is True


# ── a new connection sends the open cards again ───────────────────────────


async def _reconnect(link) -> list[dict]:
    """The link comes back: what mobile.confirm frames it sends."""
    before = len(link.sent)
    link._mobile_settings.on_connected()
    await link._mobile_settings.drain()
    return [mobile_sealed_phone.opened_settings("confirm", p) for t, p in link.sent[before:] if t == "mobile.confirm"]


async def test_a_reconnect_sends_the_pending_cards_again_only(gate, link, phone_key) -> None:
    kept = await _request([])
    decided = await _request([])
    first = {c["confirmId"]: c for c in _gate_cards(link)}
    await change_gate.decide(decided, True)
    again = await _reconnect(link)
    assert len(again) == 1
    [card] = again
    assert card in first.values()  # the same card, under the same confirmId
    assert link._mobile_settings.cards[card["confirmId"]].gate_id == kept


async def test_repeated_reconnects_make_no_new_cards(gate, link, phone_key) -> None:
    await _request([])
    [card] = _gate_cards(link)
    for _ in range(3):
        again = await _reconnect(link)
        assert again == [card]
    assert len(link._mobile_settings.cards) == 1


async def test_a_request_filed_while_away_gets_its_card_on_reconnect(gate, link, phone_key) -> None:
    link._ws = None
    await _request([])
    assert _gate_cards(link) == []
    link._ws = object()
    [card] = await _reconnect(link)
    assert card["confirmId"].startswith("gate:")
    assert (await _reconnect(link)) == [card]


async def test_a_request_expired_while_away_gets_no_card(gate, link, phone_key) -> None:
    link._ws = None
    await change_gate.authorize(_actor(), "scheduler.delete", "x", [{"id": "job-1"}], "/ws",
                                apply=_applier([]), ttl_s=0.2)
    await asyncio.sleep(0.4)
    link._ws = object()
    assert await _reconnect(link) == []


async def test_settings_cards_are_sent_again_too(gate, link, phone_key) -> None:
    await changes.propose("quota_failover.policy", "auto", actor={"kind": "pane", "pane": "lead"}, reason="r")
    [card] = _sent(link, "mobile.confirm")
    assert await _reconnect(link) == [card]
    # A settings request filed while away gets its card on reconnect.
    link._ws = None
    await changes.propose("agentTeam.loopFailoverResume", True, actor={"kind": "pane", "pane": "lead"}, reason="r")
    link._ws = object()
    again = await _reconnect(link)
    assert len(again) == 2 and card in again
    assert len({c["confirmId"] for c in again}) == 2


# ── who decided, in the audit ─────────────────────────────────────────────


def _audit_rows(rid: str) -> list[dict]:
    return [r for r in change_gate.audit().recent(50) if r["request_id"] == rid]


async def test_the_window_records_desktop(gate, link, phone_key, monkeypatch) -> None:
    from agent_team_backend import app, change_gate_ws

    monkeypatch.setattr(app, "is_main_window", lambda _s: True)
    sent: list[dict] = []

    class Session:
        async def send_json(self, msg: dict) -> None:
            sent.append(msg)

    applied: list = []
    rid = await _request(applied)
    await change_gate_ws.ws_request_decide(Session(), "m-1", "change_gate.request.decide",
                                           {"request_id": rid, "approve": True})
    assert applied == ["job-1"]
    assert [r["decided_by"] for r in _audit_rows(rid)] == ["desktop"]


async def test_a_chat_button_records_its_chat(gate, link, phone_key) -> None:
    rid = await _request([], [{"id": "a"}, {"id": "b"}])
    rec = change_gate.requests.get(rid)
    rec.chat_ref = dict(TG)
    await change_gate.resend_in_chat(lambda ref: ref is rec.chat_ref)
    await change_gate.cards_sent()
    token = next(t for t, d in rec.button_tokens.items() if d == "reject")
    await change_gate.decide_by_button(token, presser_is_allowed=True, pressed_in=TG)
    rows = _audit_rows(rid)
    assert len(rows) == 2 and {r["decided_by"] for r in rows} == {"telegram:42"}


async def test_the_phone_records_itself(gate, link, phone_key) -> None:
    rid = await _request([], [{"id": f"job-{n}"} for n in range(2)])
    [card] = _gate_cards(link)
    await link._mobile_settings.on_confirm_answer(_pick_frame(phone_key, card, ["i1"]))
    rows = {r["target_id"]: r for r in _audit_rows(rid)}
    assert rows["job-1"]["status"] == "confirmed" and rows["job-0"]["status"] == "rejected"
    assert {r["decided_by"] for r in rows.values()} == {f"mobile:{PHONE}"}


async def test_without_a_decider_the_audit_row_is_as_before(gate, link) -> None:
    rid = await _request([])
    await change_gate.decide(rid, True)
    [row] = _audit_rows(rid)
    assert "decided_by" not in row and set(row) == {
        "id", "ts", "kind", "target_id", "label", "before", "after", "actor", "instruction", "status",
        "request_id"}


def test_an_audit_kept_before_decided_by_is_upgraded(tmp_path) -> None:
    from agent_team_backend.db import Database

    db = Database(tmp_path / "old.db")
    db.migrate(change_gate._COMPONENT, 1, change_gate._create_schema)
    audit = change_gate.ChangeAudit(db)
    audit.add(kind="k", target_id="t", label="", before=None, after=None, actor={}, instruction={},
              status="confirmed", request_id="r", decided_by="desktop")
    assert audit.recent(1)[0]["decided_by"] == "desktop"


def test_shown_text_masks_credentials_before_cutting() -> None:
    from agent_team_backend import mobile_gate_cards, mobile_mask

    key = "sk-" + "ant-" + "a1B2" * 6  # made up here, not a credential
    assert mobile_gate_cards._shown(f"use {key} now", 200) == f"use {mobile_mask.MASK} now"
    # Cut after masking, and never inside the mask.
    assert mobile_gate_cards._shown(f"use {key} now", 8) == "use …"


@pytest.mark.parametrize("written", ['"password": "{}" and more', "password={} and more", "see https://h.example/?token={}"])
@pytest.mark.parametrize("before", [50, 60, 66, 70, 78])
async def test_a_name_is_masked_before_it_is_cut(gate, link, phone_key, written: str, before: int) -> None:
    """The 80 characters a name has end somewhere in the value, and what is left of it is not sent."""
    value = "Ab3x" + "Y7qLm2Zp9Wd4"  # made up here, not a credential
    name = ("Nightly build " * 6)[:before - 1] + " " + written.format(value) + " tail" * 6
    await _request([], [{"id": "job-1", "label": name}])
    [card] = _gate_cards(link)
    sent = card["items"][0]["label"]
    assert "Nightly" in sent and not any(value[i:i + 3] in sent for i in range(len(value) - 2))


@pytest.mark.parametrize("name", ["ab-" * 20_000, "Nightly " + "token-" * 10_000, "Nightly build " * 5_000, "n" * 4_000 + " x"])
def test_only_the_beginning_of_a_very_long_name_is_read(monkeypatch, name: str) -> None:
    from agent_team_backend import mobile_words

    read: list[int] = []
    mask = mobile_words.mobile_mask.mask_secrets
    monkeypatch.setattr(mobile_words.mobile_mask, "mask_secrets", lambda text: (read.append(len(text)), mask(text))[1])
    with mobile_words.for_a_phone():
        shown = mobile_words.cut(name, 80)
    assert read and max(read) <= mobile_words._READ_MAX + 1
    assert shown is not None and len(shown) <= 80 and shown.endswith("\u2026")


@pytest.mark.parametrize("over", [1, 6, 12, 17, 18, 20, 24])
@pytest.mark.parametrize("written", ["{0}{1}", "token={0}{1}", "password: {0}{1}", '{{"password": "{0} {1}"}}', '{{"password": "{0}\\" {1}"}}',
                                     "{{'password': '{0} {1}'}}", "https://h.example/?token={0}{1}",
                                     '5" {{"password": "{0} {1}"}}', '"a" 5" {{"password": "{0} {1}"}}'])
async def test_no_half_of_a_key_a_very_long_name_is_cut_in_is_on_the_card(gate, link, phone_key, written: str, over: int) -> None:
    from agent_team_backend import mobile_words

    first, second = "Ab3x" + "Y7qLm2Zp", "Kd8v" + "R5tNc6Hj"  # made up here, not a credential
    said = written.format(first, second)
    # What is before it is masked as one, and so the cut is within what the card has room for.
    filler = "sk-" + "a1B2" * 240 + " "
    name = filler + "n" * (mobile_words._READ_MAX - len(filler) - over - 1) + " " + said + " tail" * 6
    assert len(name) > mobile_words._READ_MAX
    with mobile_words.for_a_phone():
        shown = mobile_words.cut(name, mobile_words._READ_MAX * 2)
    await _request([], [{"id": "job-1", "label": name}])
    for sent in (shown, _gate_cards(link)[0]["items"][0]["label"]):
        assert first[:3] not in sent and second[:3] not in sent


@pytest.mark.parametrize("said", ["ab-" * 20_000, "note " + "token-" * 10_000, "some words " * 5_000, "a line\n" * 5_000])
@pytest.mark.parametrize("limit", [mobile_gate_cards.LABEL_MAX, mobile_gate_cards.BODY_MAX])
def test_only_the_beginning_of_a_very_long_card_text_is_read(monkeypatch, said: str, limit: int) -> None:
    from agent_team_backend import mobile_words

    read: list[int] = []
    mask = mobile_words.mobile_mask.mask_secrets
    monkeypatch.setattr(mobile_words.mobile_mask, "mask_secrets", lambda text: (read.append(len(text)), mask(text))[1])
    shown = mobile_gate_cards._shown(said, limit)
    assert read and max(read) <= (mobile_words._READ_MAX if limit == mobile_gate_cards.LABEL_MAX else mobile_words._BODY_READ_MAX) + 1
    assert len(shown) <= limit and shown.endswith("\u2026")


@pytest.mark.parametrize("over", [1, 6, 12, 17, 18, 20, 24])
@pytest.mark.parametrize("written", ["{0}{1}", "token={0}{1}", "--token {0}{1}", "https://me:{0}{1}@h.example/", '{{"password": "{0} {1}"}}',
                                     '5" {{"password": "{0} {1}"}}', "it's {{'password': '{0} {1}'}}"])
def test_no_half_of_a_key_a_very_long_text_is_cut_in_is_on_the_card(written: str, over: int) -> None:
    from agent_team_backend import mobile_words

    first, second = "Ab3x" + "Y7qLm2Zp", "Kd8v" + "R5tNc6Hj"  # made up here, not a credential
    filler = "sk-" + "a1B2" * 3_990 + " "  # masked as one: the cut is within what the card has room for
    text = filler + "n" * (mobile_words._BODY_READ_MAX - len(filler) - over - 1) + " " + written.format(first, second) + " tail" * 6
    assert len(text) > mobile_words._BODY_READ_MAX
    shown = mobile_gate_cards._shown(text, mobile_gate_cards.BODY_MAX)
    assert first[:3] not in shown and second[:3] not in shown and shown.endswith("\u2026")


@pytest.mark.parametrize("limit", [mobile_gate_cards.LABEL_MAX, mobile_gate_cards.BODY_MAX])
@pytest.mark.parametrize("cut_at", [60, 150, 300, -30, -12, -3])
@pytest.mark.parametrize("before", ["", "another"])
def test_nothing_of_a_private_key_a_long_text_is_cut_in_is_on_the_card(limit: int, cut_at: int, before: str) -> None:
    from agent_team_backend import mobile_words

    lines = [f"{n}Zq" + "Ab3xY7qLm2Zp" * 5 for n in range(6)]  # made up here, not a key
    begins, ends = ("-----" + word + " RSA PRIVATE" + " KEY-----" for word in ("BEGIN", "END"))
    key = "\n".join([begins, "Proc-Type: 4,ENCRYPTED", "DEK-Info: AES-128-CBC,0A1B", "", *lines, ends])
    said = f"{begins}\nProc-Type: 4\n{lines[0]}\n{ends if before == 'another' else ''}\n{key}" if before else key
    at = len(said) - len(key) + cut_at % len(key)  # how much of it is read
    most = mobile_words.read_max(limit)
    text = ("a1B2" * 5_000)[:most - at - 1] + " " + said + " tail" * 5_000  # what is before it is masked as one
    shown = mobile_gate_cards._shown(text, limit)
    assert shown.endswith("\u2026") and "Zq" not in shown and "DEK" not in shown


@pytest.mark.parametrize("limit", [mobile_gate_cards.LABEL_MAX, mobile_gate_cards.BODY_MAX])
@pytest.mark.parametrize("last", ["", " deploy --api-key {}", " deploy --auth-token={}"])
def test_a_text_cut_behind_a_masked_word_still_says_it_goes_on(limit: int, last: str) -> None:
    from agent_team_backend import mobile_words
    from agent_team_backend.mobile_mask import MASK

    most = mobile_words.read_max(limit)
    for times in (1, 3):  # what is shown is the same however long the value is
        value = ("Ab3x" + "Y7qLm2Zp9Wd4") * times  # made up here, not a credential
        text = ("ab-" * most)[:most - 100] + last.format(value) + " " + "t" * 200  # what is before it is masked as one
        assert len(text) > most
        assert mobile_gate_cards._shown(text, limit) == MASK + last.format(MASK) + "\u2026"


def test_only_a_text_that_was_cut_says_it_goes_on() -> None:
    from agent_team_backend.mobile_mask import MASK

    value = "Ab3x" + "Y7qLm2Zp9Wd4"  # made up here, not a credential
    # Whole, and its value's own last letter is not shown.
    assert mobile_gate_cards._shown(f"deploy --api-key {value}", 300) == f"deploy --api-key {MASK}"
    assert mobile_gate_cards._shown(f"deploy --api-key {value}\u2026", 300) == f"deploy --api-key {MASK}"
    # Cut and masked before: masked again as it is.
    assert mobile_gate_cards._shown(f"deploy --api-key {MASK}\u2026", 300) == f"deploy --api-key {MASK}\u2026"


@pytest.mark.parametrize("said", ["He said \"yes.\" " + "word " * 5_000, "don't " + "word " * 5_000,
                                  'bash -c "' + "one step && " * 200 + '"', "sh -c '" + "one step; " * 200 + "'"])
def test_a_quote_that_ends_or_an_apostrophe_takes_nothing_away(said: str) -> None:
    assert mobile_gate_cards._shown(said, 300) == said[:299] + "\u2026"


#: What a word is made of, and what it is followed by: as many names as there may be is the slowest to look at.
WORST = [(unit, after) for unit in ("a-", "ab-", "token-", "pwd-", "1-", "eyJ-") for after in ("words", "spaces")]


def _worst_card(monkeypatch, unit: str, after: str) -> None:
    """Builds a phone's card with every field as full as it is read, of words as long as they may be:
    40 items, whose names are masked once before that, the body, and the title, warning and labels."""
    from agent_team_backend import mobile_words

    word = (unit * 256)[:256] + " "
    row, body = ((word * 70)[:most] if after == "words" else word.ljust(most)
                 for most in (mobile_words._READ_MAX, mobile_words._BODY_READ_MAX))

    def window_card(request: dict, lang: str) -> dict:
        for _ in range(mobile_gate_cards.ITEMS_MAX):
            change_gate_text.clean(row)
        labels = ("approve_label", "reject_label", "approve_label_template", "requested_by", "destination", "title")
        return {"lines": [body], "items": [{"id": str(n), "lines": [row]} for n in range(mobile_gate_cards.ITEMS_MAX)],
                "warning": {"tone": "danger", "text": row}, **dict.fromkeys(labels, row)}

    monkeypatch.setattr(change_gate_text, "window_card", window_card)
    mobile_gate_cards.card_words({}, "en")


@pytest.mark.parametrize(("unit", "after"), WORST)
def test_the_worst_card_is_read_in_short_words(monkeypatch, unit: str, after: str) -> None:
    """What the time goes by: how much is read in all, and how long its longest word is."""
    import re

    from agent_team_backend import mobile_words

    read: list[str] = []
    mask = mobile_words.mobile_mask.mask_secrets
    monkeypatch.setattr(mobile_words.mobile_mask, "mask_secrets", lambda text: (read.append(text), mask(text))[1])
    _worst_card(monkeypatch, unit, after)
    assert len(read) == 2 * mobile_gate_cards.ITEMS_MAX + 8
    assert sum(map(len, read)) <= 87 * (mobile_words._READ_MAX + 1) + mobile_words._BODY_READ_MAX + 1
    assert max(len(run) for text in read for run in re.findall(r"[A-Za-z0-9_.-]+", text)) == 256


@pytest.mark.parametrize(("unit", "after"), WORST)
def test_time_the_worst_card_takes_under_two_seconds(monkeypatch, unit: str, after: str) -> None:
    """By the clock: on a busy computer this one may fail while the one above passes."""
    started, cpu = time.perf_counter(), time.process_time()
    _worst_card(monkeypatch, unit, after)
    took, cpu = time.perf_counter() - started, time.process_time() - cpu
    print(f"{unit} {after}: {took:.3f} s, cpu {cpu:.3f} s")
    assert took < 2


def test_a_very_long_run_on_a_card_is_masked_with_its_value() -> None:
    value = "Ab3x" + "Y7qLm2Zp9Wd4"  # made up here, not a credential
    assert mobile_gate_cards._shown(f"run {'ab-' * 86}={value} now", 300) == "run •••••• now"
    assert mobile_gate_cards._shown(f"run {'a' * 200} now", 300) == f"run {'a' * 200} now"


def test_a_long_chinese_text_with_no_space_shows_its_beginning() -> None:
    said = "\u5148\u8b80\u9019\u4e00\u6bb5\uff0c\u518d\u57f7\u884cnpm\u6307\u4ee4\u3002" * 2_000
    assert mobile_gate_cards._shown(said, 300) == said[:299] + "\u2026"
    # Never in the middle of a value a mark stands in.
    value = "Ab3x" + "\uff0c" + "Y7qLm2Zp9Wd4"  # made up here, not a credential
    for written in ("token={}", "https://me:{}@example.com/x", '{{"password": "{}"}}', "token = {}", "--token {}"):
        shown = mobile_gate_cards._shown(("a1B2" * 300)[:980] + " " + written.format(value * 20) + " tail" * 50, 300)
        assert "Ab3x" not in shown and "Y7qL" not in shown


def test_a_name_in_a_window_is_cut_as_before() -> None:
    from agent_team_backend.change_gate_text import NAME_MAX, clean

    name = "n" * 60 + " password=" + "Ab3x" + "Y7qLm2Zp9Wd4" * 2 + " x"  # made up here
    assert clean(name) == name[:NAME_MAX - 1] + "\u2026"


@pytest.mark.parametrize("said", ["deploy --api-key {} now", "clone https://me:{}@git.example.com/x now", "tool -k {} now"])
async def test_a_value_a_command_gives_is_masked_on_the_card(gate, link, phone_key, said: str) -> None:
    value = "Ab3x" + "Y7qLm2Zp9Wd4"  # made up here, not a credential
    assert mobile_gate_cards._shown(said.format(value), 300) == said.format("••••••")
    await _request([], [{"id": "job-1", "label": said.format(value), "detail": said.format(value)}])
    [card] = _gate_cards(link)
    sent = json.dumps(card, ensure_ascii=False)
    assert "now" in sent and value[:3] not in sent


async def test_an_addresss_port_stays_on_the_card(gate, link, phone_key) -> None:
    said = "開http://localhost:3000，有問題寄信到me@example.com"
    await _request([], [{"id": "job-1", "label": said}])
    [card] = _gate_cards(link)
    assert card["items"][0]["label"].endswith(said)
