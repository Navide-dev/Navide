"""An option that spends the user's money is picked at the computer only: the chat
shows it and says so, but offers no button for it and refuses its typed number,
in a private chat too and with Navide Guard off. The other options stay."""

from __future__ import annotations

import pytest

from agent_team_backend.channels import prompt_action, relay
from agent_team_backend.channels.base import Location

from .test_manager import Env, env, fast_timers  # noqa: F401
from .test_relay_dm_approval import _dm_press, _dm_request, dm, guard_store  # noqa: F401

LIMIT_MENU = ["Stop and wait for limit to reset", "Wait here, then continue automatically", "Switch to usage credits"]
YES_PAID = ["Yes, switch to usage credits", "Wait for the reset", "No"]
NOTE = "這個選項會另外收費，請到電腦上操作。"


def _req(options: list[str], kind: str = "question", *, direct: bool = True, multi: bool = False) -> relay.RelayRequest:
    return relay.RelayRequest("r1", "p1", kind, options, Location("telegram", "default", "7", ""),
                              prompt="What do you want to do?", agent_key="claude", multi=multi, direct=direct)


def _choices(request: relay.RelayRequest) -> list[str]:
    return [data.rsplit(":", 1)[1] for _, data in relay.buttons_for(request, "zh-TW")]


def _decide(request: relay.RelayRequest, choice: str):
    return relay.decide_answer(request, choice, "", direct=True, plugin_blocked=False, vetoes=lambda typed: False)


def test_a_paid_option_is_shown_without_a_button() -> None:
    request = _req(LIMIT_MENU)
    assert _choices(request) == ["1", "2"]
    lines = relay.prompt_text(request, request.prompt, "zh-TW").splitlines()
    assert "3. Switch to usage credits" in lines and lines.count(NOTE) == 1


def test_its_typed_number_is_refused_and_the_others_are_not() -> None:
    request = _req(LIMIT_MENU)
    assert _decide(request, "3") == (None, "paid")
    assert _decide(request, "1") == ({"kind": "question", "option": 1}, "")


@pytest.mark.parametrize("question", ["What do you want to do?", "Turn on extra usage?"])
def test_a_limit_menu_keeps_a_button_for_every_row_that_spends_nothing(question: str) -> None:
    request = _req([*LIMIT_MENU, "No, keep my current plan"])
    request.prompt = f"You've hit your weekly limit.\n{question}"
    assert _choices(request) == ["1", "2", "4"]
    assert [_decide(request, n)[1] for n in "1234"] == ["", "", "paid", ""]


def test_a_paid_yes_leaves_the_other_rows() -> None:
    request = _req(YES_PAID, "permission")
    assert _choices(request) == ["2", "n"]
    assert _decide(request, "y") == (None, "paid")
    assert _decide(request, "n") == ({"kind": "permission", "choice": "deny"}, "")
    lines = relay.prompt_text(request, request.prompt, "zh-TW").splitlines()
    assert "1. Yes, switch to usage credits" in lines and NOTE in lines


def test_yes_is_judged_on_the_row_it_presses() -> None:
    # Some CLIs' "allow" is the first "Yes" row, wherever it sits.
    request = _req(["Wait", "Yes, buy more credits", "No"], "permission")
    assert _decide(request, "y") == (None, "paid")


def test_a_row_wrapped_by_a_narrow_pane_is_recognised() -> None:
    request = _req(["Wait here", "Yes, switch to usage", "No"])
    request.prompt = "What now?\n❯ 1. Wait here\n  2. Yes, switch to usage\n     credits\n  3. No"
    assert relay.paid_rows(request) == [2]


def test_a_yes_to_a_paid_question_is_recognised_in_the_box() -> None:
    request = _req(["Yes", "No"], "permission")
    request.prompt = "Turn on extra usage?"
    request.command = "│ You have hit your limit. │\n│ Turn on extra usage?     │\n│ ❯ 1. Yes                 │\n│   2. No                  │"
    assert relay.paid_rows(request) == [1]
    assert _decide(request, "y") == (None, "paid")
    assert _decide(request, "n") == ({"kind": "permission", "choice": "deny"}, "")


@pytest.mark.parametrize("row", ["[1] Yes", "1) Yes", "❯ Yes", "● Yes", "1 Yes"])
def test_the_question_is_found_above_any_kind_of_row(row: str) -> None:
    request = _req(["Yes", "No"], "permission")
    request.prompt = f"Turn on extra usage?\n{row}\n  No\nUse the arrows\nEnter to select\nEsc to cancel"
    assert relay.paid_rows(request) == [1]


def test_a_menu_whose_rows_are_not_shown_is_read_whole() -> None:
    request = _req(["Yes", "No"], "permission")
    request.prompt = "Turn on extra usage?\na\nb\nc\nd"
    assert relay.paid_rows(request) == [1]


def test_what_a_command_says_does_not_make_its_yes_paid() -> None:
    request = _req(["Yes", "Yes, and don't ask again", "No"], "permission")
    request.command = "Bash command\n  git commit -m 'buy credits page'\nDo you want to proceed?\n❯ 1. Yes\n  2. Yes, and don't ask again\n  3. No"
    assert relay.paid_rows(request) == []


def test_a_paid_row_is_not_behind_more_options() -> None:
    request = _req(["Yes", "Yes, and buy more credits", "No"], "permission")
    request.card = {"title": "t"}
    assert [data for _, data in relay.buttons_for(request, "zh-TW", stacked=True)] == ["nv1:r1:y", "nv1:r1:n"]
    assert relay.more_buttons(request, "zh-TW") == []


def test_a_paid_box_cannot_be_ticked() -> None:
    table = relay.RelayTable()
    request = table.create("p1", "question", ["[ ] Wait", "[✔] Buy more credits"], Location("telegram", "default", "7", ""),
                           prompt="Pick", agent_key="claude", multi=True)
    assert request.ticked == set()
    assert not relay.toggle(request, 2) and relay.toggle(request, 1)
    assert [data for _, data in relay.toggle_buttons(request, "zh-TW")] == [f"nv1:{request.id}:t1", f"nv1:{request.id}:s"]


@pytest.mark.parametrize("option", ["Update now", "Upgrade packages", "升級套件", "升級版本"])
def test_other_upgrades_keep_their_button(option: str) -> None:
    request = _req([option, "Skip"])
    assert _choices(request) == ["1", "2"]
    assert NOTE not in relay.prompt_text(request, request.prompt, "zh-TW")


def test_the_computers_own_card_keeps_the_row() -> None:
    rows = prompt_action.more_options(["Yes", "Yes, and buy more credits", "No"], [], "zh-TW", masked=False)
    assert [row["option"] for row in rows] == [2]


def test_every_language_has_the_note() -> None:
    assert all(strings["paid_option"].strip() for strings in relay.STRINGS.values())


@pytest.mark.parametrize("guard_on", [True, False])
@pytest.mark.parametrize("how", ["button", "typed"])
async def test_a_private_chat_cannot_press_it(dm: Env, guard_store, guard_on, how) -> None:
    guard_store.set_enabled(guard_on)
    rid = await _dm_request(dm, "Run it?", options=YES_PAID, agent="claude")
    if how == "button":
        await _dm_press(dm, f"nv1:{rid}:y")
    else:
        await dm.inbound(f"1 {rid}", chat="7", thread="", direct=True)
        await dm.m.wait_idle()
    assert dm.fake.answers == []
    assert dm.tg.texts()[-1] == f"⚠️ {NOTE}"
