"""Agents' change requests (change_gate) as confirmation cards on the paired
phones, and the phone's Revoke All (protocol.md "Confirmation cards", "sharing")."""

from __future__ import annotations

import asyncio
import json
import secrets
import time
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from agent_team_backend import change_gate, change_gate_text, mobile_gate_cards, mobile_pairing, mobile_settings
from agent_team_backend import mobile_settings_lists, server_link, share_links, user_commands
from agent_team_backend import settings_changes as changes

from .test_mobile_settings import (  # noqa: F401 - env, link and phone_key are fixtures
    DEVICE, OTHER, PHONE, _action_frame, _answer_frame, _sent, _trust, _wording, env, link, phone_key,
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


def _pick_frame(key: Ed25519PrivateKey, card: dict[str, Any], selected: list[str], *,
                signed: list[str] | None = None) -> dict[str, Any]:
    sent_at = int(time.time() * 1000)
    digest = mobile_pairing.confirm_digest(card["title"], card["body"], card["items"], card["expiresAt"],
                                          _wording(card), card.get("destructive") is True)
    message = mobile_pairing.confirm_message(card["confirmId"], PHONE, DEVICE, "approve", sent_at, digest,
                                             selected if signed is None else signed or None)
    return {"reqId": "c-1", "phoneId": PHONE, "deviceId": DEVICE, "confirmId": card["confirmId"],
            "decision": "approve", "sentAt": sent_at, "selected": selected,
            "sig": mobile_pairing.b64url(key.sign(message))}


def _result(link) -> dict:
    return _sent(link, "mobile.confirm.answer.result")[-1]


# ── cards out ─────────────────────────────────────────────────────────────


async def test_a_pending_request_sends_the_window_card_to_every_phone(gate, link, phone_key) -> None:
    rid = await _request([])
    [card] = _gate_cards(link)
    words = change_gate_text.window_card(change_gate.requests.get(rid).public(), "en-US")
    assert card["confirmId"].startswith("gate:") and "phoneId" not in card
    assert card["title"] == words["title"]
    assert card["items"] == [{"id": "i0", "label": "\n".join(words["items"][0]["lines"])}]
    assert "selectable" not in card
    assert card["expiresAt"] == int(change_gate.requests.get(rid).expires_at * 1000)


async def test_the_card_follows_the_phones_language(gate, link, phone_key) -> None:
    mobile_settings.set_phone_locale(PHONE, "zh-Hant-TW")
    rid = await _request([])
    [card] = _gate_cards(link)
    assert card["title"] == change_gate_text.window_card(change_gate.requests.get(rid).public(), "zh-TW")["title"]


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
    [card] = _gate_cards(link)
    await link._mobile_settings.on_confirm_answer(_answer_frame(other, card, "approve", phone_id=OTHER))
    assert _result(link)["state"] == "approved"
    await link._mobile_settings.on_confirm_answer(_answer_frame(phone_key, card, "reject", req_id="c-2"))
    assert _result(link)["state"] == "gone" and applied == ["job-1"]


async def test_ticked_items_alone_are_carried_out(gate, link, phone_key) -> None:
    applied: list = []
    await _request(applied, [{"id": f"job-{n}", "label": f"Job {n}"} for n in range(3)])
    [card] = _gate_cards(link)
    assert card["selectable"] is True and [i["id"] for i in card["items"]] == ["i0", "i1", "i2"]
    await link._mobile_settings.on_confirm_answer(_pick_frame(phone_key, card, ["i0", "i2"]))
    assert _result(link)["state"] == "approved"
    assert applied == ["job-0", "job-2"]


@pytest.mark.parametrize("case", ["v1-signature", "unknown-id", "empty", "repeated"])
async def test_a_bad_selection_is_refused(gate, link, phone_key, case: str) -> None:
    applied: list = []
    rid = await _request(applied, [{"id": f"job-{n}"} for n in range(2)])
    [card] = _gate_cards(link)
    frame = {
        "v1-signature": lambda: _pick_frame(phone_key, card, ["i0"], signed=[]),
        "unknown-id": lambda: _pick_frame(phone_key, card, ["i9"]),
        "empty": lambda: _pick_frame(phone_key, card, []),
        "repeated": lambda: _pick_frame(phone_key, card, ["i0", "i0"]),
    }[case]()
    await link._mobile_settings.on_confirm_answer(frame)
    result = _result(link)
    assert result["state"] == "refused" and result["reason"] == (
        "bad_signature" if case == "v1-signature" else "bad_request")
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
    assert _result(link) == {"phoneId": "ph-x", "reqId": "c-1", "confirmId": card["confirmId"],
                             "state": "refused", "reason": "bad_signature"}
    forged = _answer_frame(Ed25519PrivateKey.generate(), card, "approve")
    await link._mobile_settings.on_confirm_answer(forged)
    assert _result(link)["reason"] == "bad_signature"
    unsigned = {k: v for k, v in _answer_frame(phone_key, card, "approve").items() if k != "sig"}
    await link._mobile_settings.on_confirm_answer(unsigned)
    assert _result(link)["reason"] == "bad_signature"
    assert applied == [] and change_gate.requests.get(rid).status == "pending"


# ── nothing leaks ─────────────────────────────────────────────────────────


async def test_a_share_link_never_reaches_the_phone(gate, link, phone_key) -> None:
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


async def test_only_destructive_actions_are_marked_in_the_signed_catalog(link, phone_key, shares) -> None:
    await link._mobile_settings.on_list({"reqId": "l-1", "phoneId": PHONE, "deviceId": DEVICE, "locale": "en-US"})
    # _sent checks the catalog's signature before opening it.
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


async def test_revoke_all_card_is_destructive_and_signed_without_it(link, phone_key, shares) -> None:
    await link._mobile_settings.on_action(_action_frame(phone_key, "share.revoke_all"))
    card = _sent(link, "mobile.confirm")[-1]
    assert card["destructive"] is True
    assert set(card) == {"confirmId", "title", "body", "items", "expiresAt", "phoneId", "destructive"}
    # _answer_frame signs the digest of title, body, items and expiresAt alone.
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
    return [p for t, p in link.sent[before:] if t == "mobile.confirm"]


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


async def test_a_commands_environment_goes_to_the_phone_by_name_only(gate, link, phone_key) -> None:
    """The window shows a value whose name and shape look harmless; a key can
    look like neither, so the phone gets the names."""
    from agent_team_backend.mcp_server import gated_admin_tools

    value = secrets.token_hex(6)
    detail = gated_admin_tools._server_detail(
        {"name": "x", "transport": "stdio", "command": "run-me", "args": [], "env": {"ACME_SEAT": value}},
        env_values=True)
    rid = await _request([], [{"id": "x", "label": "x", "detail": detail}], kind="mcp_server.command")
    window = change_gate_text.window_card(change_gate.requests.get(rid).public(), "en-US")
    assert value in json.dumps(window)
    [card] = _gate_cards(link)
    sent = json.dumps(card)
    assert value not in sent
    assert "ACME_SEAT" in sent and "values hidden" in sent and "run-me" in sent


def _mcp_detail(**row: Any) -> dict[str, Any]:
    from agent_team_backend.mcp_server import gated_admin_tools

    return gated_admin_tools._server_detail({"name": "x", **row}, env_values=True)


@pytest.mark.parametrize("make", [
    lambda k: {"transport": "stdio", "command": "run-me", "args": ["serve", k]},
    lambda k: {"transport": "stdio", "command": "run-me", "args": ["--seat=" + k]},
    lambda k: {"transport": "stdio", "command": "run-me", "args": ["https://mcp.example/s/" + k + "/sse"]},
    lambda k: {"transport": "stdio", "command": "run-me", "args": ["--proxy", "http://me:" + k + "@proxy.example:8080"]},
    lambda k: {"transport": "http", "url": "https://mcp.example/s/" + k},
    lambda k: {"transport": "http", "url": "https://mcp.example/s?seat=" + k},
    lambda k: {"transport": "http", "url": "https://me:" + k + "@mcp.example/s"},
], ids=["argument", "flag-value", "url-argument", "proxy-password", "url-path", "url-query", "url-password"])
def test_a_key_in_a_command_or_an_address_stays_on_this_computer(make) -> None:
    # No shape any pattern knows: letters and digits by turns.
    key = "".join(secrets.choice("abcdefgh") + secrets.choice("23456789") for _ in range(12))
    request = {"kind": "mcp_server.command", "items": [{"id": "x", "label": "x", "detail": _mcp_detail(**make(key))}]}
    words = json.dumps(mobile_gate_cards.card_words(request, "en-US"), ensure_ascii=False)
    assert key not in words
    assert "run-me" in words or "https://mcp.example" in words


def test_an_ordinary_command_still_reads_in_full() -> None:
    args = ["-y", "@modelcontextprotocol/server-filesystem", "/Users/me/Projects/web-app-2026", "--port", "8080"]
    request = {"kind": "mcp_server.command", "items": [
        {"id": "x", "label": "x", "detail": _mcp_detail(transport="stdio", command="npx", args=args)}]}
    _title, _body, items, _ids, _wording = mobile_gate_cards.card_words(request, "en-US")
    assert " ".join(["npx", *args]) in items[0]["label"]


def _command_words(kind: str = "mcp_server.command", label: str = "x", **detail: Any) -> str:
    request = {"kind": kind, "items": [{"id": "x", "label": label, "detail": detail}]}
    return json.dumps(mobile_gate_cards.card_words(request, "en-US"), ensure_ascii=False)


@pytest.mark.parametrize("alphabet", ["abcdefghijklmnopqrstuvwxyz0123456789", "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"],
                         ids=["base36", "base32"])
def test_a_random_key_is_never_taken_for_a_name(alphabet: str) -> None:
    for _ in range(200):
        key = "".join(secrets.choice(alphabet) for _ in range(31)) + "7x"
        assert key not in _command_words(command=f"run-me serve {key}")


@pytest.mark.parametrize("between", ["@", "/", "#", "?"])
def test_a_password_with_url_marks_in_it_stays_here(between: str) -> None:
    left, right = (secrets.token_hex(5) + "q" for _ in range(2))
    words = _command_words(command=f"run-me --proxy http://me:{left}{between}{right}@proxy.example:8080")
    assert left not in words and right not in words


def test_an_address_never_shows_a_host_it_does_not_connect_to() -> None:
    words = _command_words(url="https://real.example/@other.example/x")
    assert "https://real.example/" in words and "other.example" not in words


def test_an_entry_named_by_its_command_hides_the_key_in_its_name() -> None:
    key = "".join(secrets.choice("abcdefgh") + secrets.choice("23456789") for _ in range(12))
    command = f"/usr/local/bin/backup --seat={key}"
    words = _command_words("execution.disable", command, command=command)
    assert key not in words and "/usr/local/bin/backup" in words
