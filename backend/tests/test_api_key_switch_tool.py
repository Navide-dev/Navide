"""cli_account_api_key_set (0.2.59, plan mcp_98adcf gap a): an agent changes
an API key account's switches the way its page in the account list does.

The user decided (2026-12-20) that agents do this directly: turning a switch
on or off and changing the budget note run at once, with no card and no
receipt needed; each change is recorded (agent_account_changes) and told in
the window and the main bot's chat. With that decision turned off
(agent_account_changes.DIRECT_APPLY), turning on a switch that lets the key
be billed is a card only the user's own press confirms. Nothing about the
key itself is ever shown, returned, recorded or told."""

from __future__ import annotations

from typing import Any

import pytest

from agent_team_backend import agent_account_changes, change_gate, change_gate_text, user_commands
from agent_team_backend.mcp_server import ui_parity_tools as tools

from .test_ui_parity_tools import _executed, _pending, _receipt, accounts, gate, told  # noqa: F401 - fixtures

#: The account's last four characters, built at run time (never a real key).
LAST4 = "q" + "7" * 3
USER_DM = {"channel": "telegram", "account": "bot", "chat_id": "42", "chat_kind": "direct"}


@pytest.fixture
def key(accounts) -> dict[str, Any]:
    profile = accounts["store"].create_api_key(agent_key="claude", name="Claude backup", last4=LAST4,
                                               monthly_reminder_usd=None)
    return {**accounts, "key": profile}


@pytest.fixture
def chats(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[Any]]:
    seen: dict[str, list[Any]] = {"asked": [], "posted": []}

    async def find_user_chat(actor: dict[str, Any], prefer: dict[str, Any] | None) -> dict[str, Any]:
        seen["asked"].append(prefer)
        return dict(USER_DM)

    async def post(ref: dict[str, Any], request: dict[str, Any]) -> bool:
        seen["posted"].append((request["kind"], dict(ref)))
        return True

    monkeypatch.setattr(change_gate, "find_user_chat", find_user_chat)
    monkeypatch.setattr(change_gate, "post_request_to_chat", post)
    return seen


def _row(key: dict[str, Any]) -> dict[str, Any]:
    return key["store"].get(key["key"]["id"])


async def _cards_sent() -> None:
    await change_gate.cards_sent()


def _recorded() -> list[tuple[Any, ...]]:
    return [(r["source"], r["requester"], r["kind"], r["field"], r["before"], r["after"])
            for r in agent_account_changes.change_log().recent()]


@pytest.fixture
def cards(monkeypatch: pytest.MonkeyPatch) -> None:
    """The user's decision turned off: the change gate decides again."""
    monkeypatch.setattr(agent_account_changes, "DIRECT_APPLY", False)


# ── direct (the user's decision) ────────────────────────────────────────────


@pytest.mark.parametrize("field,name,notice", [("auto_switch", "autoSwitch", "api_key_auto_switch"),
                                               ("allow_agents", "allowAgents", "api_key_allow_agents")])
async def test_turning_a_switch_on_and_off_runs_at_once_is_recorded_and_told(
        gate, key, told, field, name, notice) -> None:
    assert agent_account_changes.DIRECT_APPLY is True  # the user's decision today
    pid = key["key"]["id"]
    out = await tools.cli_account_api_key_set(profile_id=pid, ctx=None, **{field: True}, reason="backup")
    assert out["ok"] is True and out["status"] == "executed" and out[name] is True, out
    assert _row(key)[name] is True and key["sent"] == ["api-key"] and gate["seen"]["announced"] == []
    out = await tools.cli_account_api_key_set(profile_id=pid, ctx=None, **{field: False})
    assert out["status"] == "executed" and out[name] is False and _row(key)[name] is False
    assert _recorded() == [("agent", "lead", "api-key", name, True, False),
                           ("agent", "lead", "api-key", name, False, True)]
    assert told == [{"notice": f"{notice}_on", "pane": "lead", "name": "Claude backup"},
                    {"notice": f"{notice}_off", "pane": "lead", "name": "Claude backup"}]
    # The gate's own record is not involved.
    assert change_gate.audit().recent() == []


async def test_the_budget_note_is_set_and_cleared_at_once(gate, key, told) -> None:
    pid = key["key"]["id"]
    out = await tools.cli_account_api_key_set(profile_id=pid, ctx=None, monthly_reminder_usd=50)
    assert out["status"] == "executed" and _row(key)["monthlyReminderUsd"] == 50.0
    out = await tools.cli_account_api_key_set(profile_id=pid, ctx=None, monthly_reminder_usd=0)
    assert out["monthlyReminderUsd"] is None and _row(key)["monthlyReminderUsd"] is None
    assert [r[3:] for r in _recorded()] == [("monthlyReminderUsd", 50.0, None), ("monthlyReminderUsd", None, 50.0)]
    assert told == [{"notice": "api_key_reminder_set", "pane": "lead", "name": "Claude backup", "amount": "50"},
                    {"notice": "api_key_reminder_clear", "pane": "lead", "name": "Claude backup", "amount": ""}]


async def test_only_what_changed_is_recorded(gate, key, told) -> None:
    key["store"].update_api_key(key["key"]["id"], {"autoSwitch": True})
    out = await tools.cli_account_api_key_set(profile_id=key["key"]["id"], ctx=None, auto_switch=True,
                                              allow_agents=False)
    assert out["status"] == "executed"
    assert _recorded() == [] and told == []


async def test_a_chat_instruction_is_recorded_as_where_it_came_from(gate, key, told) -> None:
    receipt = user_commands.issue("p-1", "telegram", "turn on the key",
                                  chat_ref={"channel": "telegram", "account": "bot", "chat_id": "42"})
    await tools.cli_account_api_key_set(profile_id=key["key"]["id"], ctx=None, auto_switch=True,
                                        user_instruction=receipt)
    assert _recorded()[0][:2] == ("telegram", "lead")
    await tools.cli_account_api_key_set(profile_id=key["key"]["id"], ctx=None, allow_agents=True,
                                        user_instruction=_receipt())
    assert _recorded()[0][:2] == ("local", "lead")


async def test_a_failed_record_or_notice_never_undoes_the_change(gate, key, told, monkeypatch) -> None:
    def broken(*_a: Any, **_k: Any) -> None:
        raise OSError("disk")

    async def deaf(_payload: dict[str, Any]) -> None:
        raise RuntimeError("offline")

    monkeypatch.setattr(agent_account_changes.ChangeLog, "record", broken)
    monkeypatch.setattr(agent_account_changes, "_tell_chats", deaf)
    out = await tools.cli_account_api_key_set(profile_id=key["key"]["id"], ctx=None, auto_switch=True)
    assert out["status"] == "executed" and _row(key)["autoSwitch"] is True


# ── with the decision turned off: the change gate ──────────────────────────


@pytest.mark.parametrize("field", ["auto_switch", "allow_agents"])
async def test_cards_turning_on_asks_even_with_a_local_instruction(gate, key, chats, cards, told, field) -> None:
    out = await tools.cli_account_api_key_set(profile_id=key["key"]["id"], ctx=None, **{field: True},
                                              user_instruction=_receipt())
    _pending(out, gate)
    request = gate["seen"]["announced"][-1]
    assert request["kind"] == "account.api_key_spend_on" and request["button_only"] is True
    assert _row(key)["autoSwitch"] is False and _row(key)["allowAgents"] is False and key["sent"] == []
    # The card also reaches the user's own direct chat, where they can press it.
    await _cards_sent()
    assert chats["posted"] == [("account.api_key_spend_on", USER_DM)]
    done = await change_gate.decide(out["request_id"], True)
    assert done["status"] == "completed"
    name = {"auto_switch": "autoSwitch", "allow_agents": "allowAgents"}[field]
    assert _row(key)[name] is True and key["sent"] == ["api-key"]
    assert told == [] and _recorded() == []


async def test_cards_turning_off_and_the_note_follow_the_usual_rule(gate, key, cards) -> None:
    out = await tools.cli_account_api_key_set(profile_id=key["key"]["id"], ctx=None, monthly_reminder_usd=50)
    _pending(out, gate)
    assert gate["seen"]["announced"][-1]["kind"] == "account.api_key_update"
    assert _row(key)["monthlyReminderUsd"] is None
    key["store"].update_api_key(key["key"]["id"], {"autoSwitch": True, "allowAgents": True})
    out = await tools.cli_account_api_key_set(profile_id=key["key"]["id"], ctx=None, auto_switch=False,
                                              allow_agents=False, user_instruction=_receipt())
    _executed(out, "account.api_key_update")
    assert _row(key)["autoSwitch"] is False and _row(key)["allowAgents"] is False


async def test_refusals(gate, key, told) -> None:
    login = key["profile"]["id"]
    assert (await tools.cli_account_api_key_set(profile_id=login, ctx=None, auto_switch=False))["error_code"] == "NOT_FOUND"
    assert (await tools.cli_account_api_key_set(profile_id=key["key"]["id"], ctx=None))["error_code"] == "BAD_REQUEST"
    bad = await tools.cli_account_api_key_set(profile_id=key["key"]["id"], ctx=None, monthly_reminder_usd=-5)
    assert bad["error_code"] == "BAD_REQUEST"
    assert gate["seen"]["announced"] == [] and told == []


async def test_cards_name_the_account_and_the_billing_never_the_key(gate, key, cards) -> None:
    await tools.cli_account_api_key_set(profile_id=key["key"]["id"], ctx=None, auto_switch=True,
                                        monthly_reminder_usd=25)
    request = gate["seen"]["announced"][-1]
    for item in request["items"]:
        assert change_gate_text.unworded(item.get("detail") or {}, request["kind"]) == [], item
    words = {
        "zh-TW": ("讓下面這把金鑰開始計費", "額度用完時可自動切到這個帳號：開啟", "每月預算備註（USD）：25",
                  "之後的用量會計費到這把金鑰。"),
        "en": ("Switch to this account automatically when quota runs out: On", "Monthly budget note (USD): 25",
               "Usage from then on is billed to this key."),
    }
    for lang in change_gate_text.LOCALES:
        card = change_gate_text.card_text(request, lang)
        assert "Claude backup" in card, card
        for text in (LAST4, key["key"]["id"], "{", "autoSwitch"):
            assert text not in card, (lang, text, card)
        for text in words.get(lang, ()):
            assert text in card, (lang, text, card)


async def test_the_answer_record_and_notice_say_nothing_about_the_key(gate, key, told) -> None:
    out = await tools.cli_account_api_key_set(profile_id=key["key"]["id"], ctx=None, auto_switch=True,
                                              monthly_reminder_usd=40, user_instruction=_receipt())
    assert out["status"] == "executed"
    for seen in (out, agent_account_changes.change_log().recent(), told,
                 [agent_account_changes.chat_words(lang, p) for p in told for lang in ("zh-TW", "en-US")]):
        assert LAST4 not in repr(seen) and "last4" not in repr(seen), seen
