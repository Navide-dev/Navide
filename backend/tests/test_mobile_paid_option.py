"""A phone cannot pick an option that spends the user's money, by its row or by
raw keys; it is shown with where to pick it, and the other options still work."""

from __future__ import annotations

import pytest

from .test_mobile_relay import (  # noqa: F401
    MULTI, UNMAPPED, _answer_results, _answer_v2, _clean, _open, link, phone_key, terminals,
)

PAID_MENU = {
    "kind": "question", "prompt": "What do you want to do?",
    "options": ["Stop and wait for limit to reset", "Wait here", "Switch to usage credits"],
    "answerable": True, "agent": "claude",
}


async def test_a_paid_option_is_shown_but_not_offered(link, phone_key) -> None:
    published = await _open(link, PAID_MENU)
    assert [o["id"] for o in published["options"]] == ["1", "2"]
    assert published["body"].startswith("3. Switch to usage credits\n")
    await link._on_mobile_prompt_answer(_answer_v2(phone_key, link, published["promptId"], "option", ["3"]))
    assert _answer_results(link)[-1] == {
        "promptId": published["promptId"], "state": "rejected", "reason": "needs_computer"}
    assert link._mobile_seams.answered == []


async def test_a_paid_box_is_not_offered(link, phone_key) -> None:
    published = await _open(link, dict(MULTI, options=["[ ] Lint", "[ ] Buy more credits"]))
    assert [o["id"] for o in published["options"]] == ["1"]


@pytest.mark.parametrize("keys", [["3"], ["Enter"], ["Down", "Enter"], ["Up"], ["1", "3"], ["1", "2"], ["Tab"], ["Space"], ["y"], ["j"], ["4"]])
async def test_raw_keys_that_could_pick_it_are_refused(link, phone_key, terminals, keys) -> None:
    published = await _open(link, dict(UNMAPPED, options=PAID_MENU["options"]), agent_key="gemini")
    assert "This screen has an option" in published["body"] or "畫面上有會另外收費的選項" in published["body"]
    await link._on_mobile_prompt_answer(_answer_v2(phone_key, link, published["promptId"], "keys", keys=keys))
    assert _answer_results(link)[-1] == {
        "promptId": published["promptId"], "state": "rejected", "reason": "needs_computer"}
    assert terminals.written == []


@pytest.mark.parametrize(("options", "keys", "written"), [
    (PAID_MENU["options"], ["1"], ["1"]),
    (PAID_MENU["options"], ["Escape"], ["\x1b"]),
    (["Update now", "Upgrade packages"], ["Down", "Enter"], ["\x1b[B", "\r"]),
])
async def test_other_raw_keys_still_go_in(link, phone_key, terminals, options, keys, written) -> None:
    published = await _open(link, dict(UNMAPPED, options=options), agent_key="gemini")
    await link._on_mobile_prompt_answer(_answer_v2(phone_key, link, published["promptId"], "keys", keys=keys))
    assert _answer_results(link)[-1]["state"] == "delivered"
    assert [data for _, data in terminals.written] == written
