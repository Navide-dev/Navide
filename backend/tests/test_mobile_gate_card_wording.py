"""Permission card B on a change card: the window card's wording on the
phone (protocol.md "confirm-wording/v1"), kept per card and phone as sent.
Keys are generated per test; nothing here is a credential."""

from __future__ import annotations

import pytest

from agent_team_backend import change_gate, change_gate_text, mobile_pairing, mobile_settings
from agent_team_backend.mobile_mask import MASK

from .test_mobile_gate_cards import _gate_cards, _request, _result, gate  # noqa: F401 - gate is a fixture
from .test_mobile_settings import (  # noqa: F401 - env, link and phone_key are fixtures
    OTHER, PHONE, _answer_frame, _sent, _trust, _wording, env, link, phone_key,
)


async def test_the_card_carries_the_window_cards_wording(gate, link, phone_key) -> None:
    rid = await _request([])
    [card] = _gate_cards(link)
    words = change_gate_text.window_card(change_gate.requests.get(rid).public(), "en-US")
    assert card["approveLabel"] == words["approve_label"] and card["rejectLabel"] == words["reject_label"]
    assert card["requestedBy"] == words["requested_by"] and card["requestedBy"]
    assert "destination" not in card  # only a plugin action confirm has one
    assert mobile_pairing.confirm_wording_suffix(_wording(card), False).startswith("\nconfirm-wording/v1\n")
    held = link._mobile_settings.cards[card["confirmId"]]
    assert held.digest() == mobile_pairing.confirm_digest(
        card["title"], card["body"], card["items"], card["expiresAt"], _wording(card),
        card.get("destructive") is True)


async def test_the_wording_is_masked(gate, link, phone_key) -> None:
    # The card's other words' masker (mobile_gate_cards._shown); made up here, not a credential.
    key = "aB3dE5gH7j" * 2
    window_card = change_gate_text.window_card

    def worded(request, lang=""):
        return dict(window_card(request, lang), warning={"tone": "danger", "text": "Uses X-Api-" + f"Key: {key}"},
                    requested_by="lead https://x.test/?tok" + f"en={key}")

    from unittest import mock

    with mock.patch.object(change_gate_text, "window_card", worded):
        await _request([])
    [card] = _gate_cards(link)
    assert key not in repr(card)
    assert card["warning"]["tone"] == "danger" and card["warning"]["text"].startswith("Uses ")


async def test_a_mismatched_digest_is_refused(gate, link, phone_key) -> None:
    applied: list = []
    rid = await _request(applied)
    [card] = _gate_cards(link)
    # A phone that answered the card without its wording (or other words) is refused.
    stripped = {k: v for k, v in card.items() if k not in mobile_pairing.CONFIRM_WORDING_KEYS}
    await link._mobile_settings.on_confirm_answer(_answer_frame(phone_key, stripped, "approve"))
    assert _result(link)["state"] == "refused" and _result(link)["reason"] == "changed"
    other_words = dict(card, approveLabel="Approve everything")
    await link._mobile_settings.on_confirm_answer(_answer_frame(phone_key, other_words, "approve", req_id="c-2"))
    assert _result(link)["reason"] == "changed"
    assert applied == [] and change_gate.requests.get(rid).status == "pending"


async def test_phones_in_different_languages_each_get_their_own_words(gate, link, phone_key) -> None:
    other = _trust(OTHER, "iPad")
    mobile_settings.set_phone_locale(PHONE, "zh-Hant-TW")
    mobile_settings.set_phone_locale(OTHER, "en-US")
    applied: list = []
    rid = await _request(applied)
    cards = {c["phoneId"]: c for c in _gate_cards(link)}
    assert set(cards) == {PHONE, OTHER}
    public = change_gate.requests.get(rid).public()
    assert cards[PHONE]["title"] == change_gate_text.window_card(public, "zh-TW")["title"]
    assert cards[OTHER]["title"] == change_gate_text.window_card(public, "en-US")["title"]
    assert cards[PHONE]["approveLabel"] != cards[OTHER]["approveLabel"]
    assert cards[PHONE]["confirmId"] != cards[OTHER]["confirmId"]
    # Each phone's answer is checked against what that phone was sent.
    await link._mobile_settings.on_confirm_answer(_answer_frame(other, cards[PHONE], "approve", phone_id=OTHER))
    assert _result(link)["reason"] == "bad_signature"
    await link._mobile_settings.on_confirm_answer(
        _answer_frame(other, cards[OTHER], "approve", phone_id=OTHER, req_id="c-2"))
    assert _result(link)["state"] == "approved" and applied == ["job-1"]
    # The other phone's card is cleared as decided elsewhere.
    cleared = {c["confirmId"]: c["outcome"] for c in _sent(link, "mobile.confirm.cleared")}
    assert cleared == {cards[OTHER]["confirmId"]: "approved", cards[PHONE]["confirmId"]: "decided_elsewhere"}


async def test_a_resend_keeps_what_the_phone_last_received(gate, link, phone_key) -> None:
    mobile_settings.set_phone_locale(PHONE, "en-US")
    applied: list = []
    await _request(applied)
    [first] = _gate_cards(link)
    # The phone's language changes; the open card is not worded again.
    mobile_settings.set_phone_locale(PHONE, "zh-Hant-TW")
    await link._mobile_settings.resend_open()
    first_again, *rest = [c for c in _gate_cards(link) if c["confirmId"] == first["confirmId"]][1:] or [None]
    assert first_again == first and rest == []
    held = link._mobile_settings.cards[first["confirmId"]]
    assert held.digest() == mobile_pairing.confirm_digest(
        first["title"], first["body"], first["items"], first["expiresAt"], _wording(first),
        first.get("destructive") is True)
    await link._mobile_settings.on_confirm_answer(_answer_frame(phone_key, first, "approve"))
    assert _result(link)["state"] == "approved" and applied == ["job-1"]


async def test_a_phone_the_relay_does_not_know_loses_only_its_own_card(gate, link, phone_key) -> None:
    _trust(OTHER, "iPad")
    mobile_settings.set_phone_locale(PHONE, "zh-Hant-TW")
    mobile_settings.set_phone_locale(OTHER, "en-US")
    carry = link._mobile_settings._carry
    gone: set[str] = {OTHER}

    async def relay(verb: str, payload: dict) -> dict:
        reply = await carry(verb, payload)
        if verb == "mobile.confirm" and payload.get("phoneId") in gone:
            return {"ok": False, "error": {"code": "NOT_FOUND", "message": "no such phone paired with this computer"}}
        return reply

    link._mobile_settings._carry = relay
    await _request([])
    held = {c.phone_id for c in link._mobile_settings.cards.values()}
    assert held == {PHONE}
    tries = [c for c in _gate_cards(link) if c.get("phoneId") == OTHER]
    assert len(tries) == 1  # not retried
    # On a resend, a phone the relay stopped knowing loses its card too.
    gone.add(PHONE)
    await link._mobile_settings.resend_open()
    await link._mobile_settings.drain()
    assert link._mobile_settings.cards == {}


async def test_the_window_cards_destructive_mark_counts_too(gate, link, phone_key) -> None:
    from agent_team_backend import mobile_gate_cards

    # No destructive phone action behind it, but the window card's button is red.
    assert mobile_gate_cards.destructive({"kind": "scheduler.delete"}) is False
    assert change_gate_text.destructive("scheduler.delete") is True
    applied: list = []
    await _request(applied, kind="scheduler.delete")
    [card] = _gate_cards(link)
    assert card["destructive"] is True
    held = link._mobile_settings.cards[card["confirmId"]]
    assert held.digest() == mobile_pairing.confirm_digest(
        card["title"], card["body"], card["items"], card["expiresAt"], _wording(card), True)
    assert mobile_pairing.confirm_wording_suffix(_wording(card), True).endswith("1")
    await link._mobile_settings.on_confirm_answer(_answer_frame(phone_key, card, "approve"))
    assert _result(link)["state"] == "approved" and applied == ["job-1"]


# Keys known only by their shape, made up at run time; none is a credential.
_TAIL = "a1B2c3D4" * 3
_SHAPED = [p + _TAIL for p in ["sk-" + "ant-", "sk-", "gh" + "p_", "gh" + "o_", "gh" + "u_", "gh" + "s_", "gh" + "r_",
                               "github" + "_pat_", "xo" + "xb-", "xo" + "xp-", "xo" + "xa-", "xo" + "xr-",
                               "xo" + "xs-", "gl" + "pat-", "nv" + "m_"]] + [
    "AK" + "IA" + "ABCDEFGH23456789", "AI" + "za" + ("x1Y2" * 9)[:35]]


def _raw(token: str) -> str:
    return token[:-len(_TAIL) + 6] if token.endswith(_TAIL) else token[:10]


def _worded(**fields):
    window_card = change_gate_text.window_card

    def worded(request, lang=""):
        return dict(window_card(request, lang), **fields)
    return worded


@pytest.mark.parametrize("token", _SHAPED)
async def test_a_shaped_key_is_masked_in_the_confirm_wording(gate, link, phone_key, token) -> None:
    from unittest import mock

    with mock.patch.object(change_gate_text, "window_card", _worded(
            title=f"Delete {token}?", warning={"tone": "danger", "text": f"Removes {token}"},
            approve_label=f"Delete {token}", reject_label=f"Keep {token}", requested_by=f"lead {token}")):
        await _request([])
    [card] = _gate_cards(link)
    assert _raw(token) not in repr(card)
    assert MASK in card["title"] and MASK in card["warning"]["text"]
    assert all(MASK in card[k] for k in ("approveLabel", "rejectLabel", "requestedBy"))
    held = link._mobile_settings.cards[card["confirmId"]]
    assert held.digest() == mobile_pairing.confirm_digest(
        card["title"], card["body"], card["items"], card["expiresAt"], _wording(card),
        card.get("destructive") is True)


async def test_a_key_across_the_cards_cut_is_masked_before_the_cut(gate, link, phone_key) -> None:
    from unittest import mock

    from agent_team_backend import mobile_gate_cards

    limit = mobile_gate_cards.LABEL_MAX
    for token in _SHAPED:
        with mock.patch.object(change_gate_text, "window_card", _worded(
                title=("word " * limit)[:limit - 8] + " " + token + " " + "z" * 20,
                requested_by=("also " * limit)[:limit - 8] + " " + token + " " + "z" * 20)):
            await _request([], targets=[{"id": f"job-{token[:6]}", "label": "Nightly build"}])
    cards = _gate_cards(link)
    assert len(cards) == len(_SHAPED)
    for card, token in zip(cards, _SHAPED, strict=True):
        for sent in (card["title"], card["requestedBy"]):
            assert len(sent) <= limit and token[:4] not in sent, (token[:6], sent[-12:])
            assert sent.endswith("…") and f" {MASK}" in sent
