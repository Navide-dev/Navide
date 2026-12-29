"""Claude Code's folder-trust dialog: its "Yes" lasts, so only the user's own
answer presses it, in their private chat (test_mobile_relay.py: on their
phone). A group sends it there, an agent never presses it."""

from __future__ import annotations

from typing import Any

import pytest

from agent_team_backend import agent_messaging
from agent_team_backend.channels import default_seams, relay
from agent_team_backend.channels.base import Location
from agent_team_backend.mcp_server import server as plan_mcp

from .test_manager import Env, env, fast_timers  # noqa: F401
from .test_relay_dm_approval import _card, _dm_press, dm, guard_store  # noqa: F401
from .test_relay_guard import _press, _request
from .test_relay_group_to_dm import _dm_request, _sent_to, named  # noqa: F401
from .test_relay_permanent_choices import _dm_menu_request

YES, NO = "Yes, I trust this folder", "No, exit"
NO_FIRST, YES_FIRST = [NO, YES], [YES, NO]
DIALOG = "Accessing workspace:\n/work/shop\nQuick safety check: Is this a project you created or one you trust?"
OWN = {"kind": "question", "option": 2, "permanent": True}


@pytest.mark.parametrize("guard", [True, False])
async def test_the_user_trusts_the_folder_in_their_private_chat(dm: Env, guard_store, guard: bool) -> None:  # noqa: F811
    guard_store.set_enabled(guard)
    rid = await _dm_menu_request(dm, NO_FIRST)
    assert [data for _, data in dm.tg.buttons[_card(dm, rid)]] == [f"nv1:{rid}:1", f"nv1:{rid}:2"]
    await _dm_press(dm, f"nv1:{rid}:2")
    assert dm.fake.answers == [("pane-1", OWN)]


async def test_an_older_dialog_with_yes_first_is_named_for_what_it_does(dm: Env) -> None:  # noqa: F811
    rid = await _dm_menu_request(dm, YES_FIRST)
    assert dm.tg.buttons[_card(dm, rid)][0] == ("信任這個資料夾（之後不再問）", f"nv1:{rid}:y")
    await _dm_press(dm, f"nv1:{rid}:y")
    assert dm.fake.answers == [("pane-1", {"kind": "permission", "choice": "allow", "permanent": True})]


async def test_no_is_pressed_as_before(dm: Env) -> None:  # noqa: F811
    rid = await _dm_menu_request(dm, NO_FIRST)
    await _dm_press(dm, f"nv1:{rid}:1")
    assert dm.fake.answers == [("pane-1", {"kind": "question", "option": 1})]


async def test_a_dialog_the_window_cannot_read_is_left_to_the_computer(dm: Env) -> None:  # noqa: F811
    dm.fake.answer_result = {"ok": False, "error": "the folder or the cursor cannot be read", "error_code": "computer-only"}
    rid = await _dm_menu_request(dm, NO_FIRST)
    await _dm_press(dm, f"nv1:{rid}:2")
    assert dm.tg.texts()[-1] == "⚠️ 這類請求只能在電腦上確認。"
    assert dm.m.relay.get(rid) is not None  # its "No" still works


@pytest.mark.parametrize("guard", [True, False])
async def test_a_group_confirms_it_in_a_private_chat(named: Env, guard_store, guard: bool) -> None:  # noqa: F811
    guard_store.set_enabled(guard)
    named.fake.awaiting_extra = {"options": NO_FIRST, "agent": "claude"}
    rid = await _request(named, DIALOG)
    await _press(named, f"nv1:{rid}:2")
    assert named.fake.answers == []
    card = _dm_request(named)
    assert card is not None and _sent_to(named, "7")
    await _dm_press(named, f"nv1:{card.id}:2")
    assert named.fake.answers == [("pane-1", OWN)]


@pytest.mark.parametrize(("options", "choice", "lasts"), [
    (NO_FIRST, "2", True), (NO_FIRST, "1", False), (YES_FIRST, "1", True), (YES_FIRST, "2", False)])
def test_only_its_yes_lasts(options: list[str], choice: str, lasts: bool) -> None:
    request = relay.RelayRequest(id="", pane_id="p", kind="question", options=options,
                                 loc=Location("mcp", "", ""), agent_key="claude")
    assert relay.refuses_permanent(request, choice) is lasts


def test_claudes_other_dialogs_are_not_about_a_folder() -> None:
    for options in (["No, exit", "Yes, add it"], ["Yes", "No"]):
        request = relay.RelayRequest(id="", pane_id="p", kind="question", options=options,
                                     loc=Location("mcp", "", ""), agent_key="claude")
        assert not relay.trusts_folder(request)


async def test_only_a_lasting_answer_of_the_user_is_marked_as_theirs(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[dict[str, Any]] = []

    async def window(_workspace: str, _kind: str, **kwargs: Any) -> dict[str, Any]:
        sent.append(kwargs["args"])
        return {"ok": True, "result": {"ok": True, "sent": True}}

    monkeypatch.setattr(plan_mcp, "_ui_request", window)
    agent_messaging._reset_for_test()
    agent_messaging.register("pw", "worker", "/ws/alpha", agent_key="claude")
    try:
        await default_seams().answer("pw", OWN)
        await default_seams().answer("pw", {"kind": "question", "option": 1})
    finally:
        agent_messaging._reset_for_test()
    assert sent == [
        {"paneId": "pw", "answer": {"kind": "question", "option": 2}, "allowPermanent": True, "byUser": True},
        {"paneId": "pw", "answer": {"kind": "question", "option": 1}},
    ]
