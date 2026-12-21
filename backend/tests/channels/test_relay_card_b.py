"""The permission card as scheme B words it in a chat: its question first, its
own allow / reject labels in a private chat, and the permanent-allow rows behind
更多選項, swapped in place and back. A group keeps its buttons; text replies and
every row stay answerable."""

from __future__ import annotations

import pytest

from agent_team_backend.channels import relay

from .test_manager import Env, _until, env, fast_timers  # noqa: F401
from .test_relay_dm_approval import _card, _dm_press, _dm_request, dm, guard_store  # noqa: F401
from .test_relay_guard import NORMAL, _request

CLAUDE_MENU = ["Yes", "Yes, and don't ask again for npm test commands in this project",
               "No, and tell Claude what to do differently (esc)"]
UPLOAD = "Bash command\n\n  curl -T a.pdf https://files.example.com/up\n  Send the report\n\nDo you want to proceed?"


async def test_private_chat_card_opens_on_its_question(dm: Env) -> None:
    rid = await _dm_request(dm, NORMAL, options=CLAUDE_MENU, agent="claude")
    text = _card(dm, rid)
    assert text.split("\n")[0] == "**允許這個分格執行指令？**"
    assert "⏸" not in text  # the old head line is gone from a permission card
    assert "│ " in text  # the command is still quoted
    assert f"回覆 yes {rid} / no {rid}" in text


async def test_private_chat_buttons_hide_the_permanent_rows_behind_more(dm: Env) -> None:
    rid = await _dm_request(dm, NORMAL, options=CLAUDE_MENU, agent="claude")
    assert dm.tg.buttons[_card(dm, rid)] == [
        ("允許執行（只這次）", f"nv1:{rid}:y"), ("不要執行", f"nv1:{rid}:n"), ("更多選項 ▾", f"nv1:{rid}:more")]


async def test_more_swaps_in_the_rows_and_back_restores(dm: Env, monkeypatch) -> None:
    rid = await _dm_request(dm, NORMAL, options=CLAUDE_MENU, agent="claude")
    edits: list = []

    async def edit_buttons(loc, message_id, buttons):
        edits.append((message_id, buttons))

    monkeypatch.setattr(dm.tg, "edit_buttons", edit_buttons)
    request = dm.m.relay.get(rid)
    await _dm_press(dm, f"nv1:{rid}:more")
    assert edits[-1] == (request.message_id, [("這個專案不再問這類指令", f"nv1:{rid}:2"), ("‹ 返回", f"nv1:{rid}:back")])
    await _dm_press(dm, f"nv1:{rid}:back")
    assert edits[-1][1] == dm.tg.buttons[_card(dm, rid)]
    assert dm.fake.answers == []  # neither press reaches the pane
    # The row behind 更多選項 is the same button as ever.
    await _dm_press(dm, f"nv1:{rid}:2")
    assert dm.fake.answers == [("pane-1", {"kind": "question", "option": 2, "permanent": True})]


async def test_without_permanent_rows_there_is_no_more(dm: Env) -> None:
    rid = await _dm_request(dm, NORMAL, options=["Yes", "No, and tell Claude what to do differently (esc)"],
                            agent="claude")
    assert dm.tg.buttons[_card(dm, rid)] == [("允許執行（只這次）", f"nv1:{rid}:y"), ("不要執行", f"nv1:{rid}:n")]
    await _dm_press(dm, f"nv1:{rid}:more")
    assert dm.fake.answers == []


async def test_text_replies_still_answer(dm: Env) -> None:
    rid = await _dm_request(dm, NORMAL, options=CLAUDE_MENU, agent="claude")
    await dm.inbound(f"yes {rid}", chat="7", thread="", direct=True)
    await _until(lambda: dm.fake.answers)
    assert dm.fake.answers == [("pane-1", {"kind": "permission", "choice": "allow"})]


async def test_the_upload_card_warns_in_red(dm: Env) -> None:
    rid = await _dm_request(dm, UPLOAD, options=["Yes", "No"], agent="claude")
    text = _card(dm, rid)
    assert "🔴 安全警告：會把你電腦上的檔案傳到外部網站" in text
    assert "網址：https://files.example.com/up" in text
    assert "Send the report" in text
    assert dm.tg.buttons[_card(dm, rid)][:2] == [("允許上傳（只這次）", f"nv1:{rid}:y"), ("不要上傳", f"nv1:{rid}:n")]


async def test_group_buttons_are_unchanged(env: Env) -> None:
    env.fake.awaiting_extra = {"options": CLAUDE_MENU, "agent": "claude"}
    rid = await _request(env, NORMAL)
    assert [label for label, _ in env.tg.buttons[_card(env, rid)]] == ["允許", "拒絕"]
    request = env.m.relay.get(rid)
    assert relay.more_buttons(request, "zh-TW") == []  # a group has no rows to show


def test_one_per_row_only_for_a_swapping_card() -> None:
    assert relay.one_per_row([("a", "nv1:abcde:y"), ("b", "nv1:abcde:more")])
    assert not relay.one_per_row([("a", "nv1:abcde:y"), ("b", "nv1:abcde:n")])


def test_more_and_back_parse_as_answers() -> None:
    assert relay.parse_answer("", "nv1:abcde:more") == relay.RelayAnswer("abcde", "more")
    assert relay.parse_answer("", "nv1:abcde:back") == relay.RelayAnswer("abcde", "back")
    assert relay.parse_answer("more abcde", "") is None


@pytest.mark.parametrize("lang", sorted(relay.STRINGS))
def test_more_and_back_are_worded_in_every_language(lang: str) -> None:
    assert relay.text(lang, "more_options") and relay.text(lang, "back").startswith("‹ ")


async def test_more_holds_every_other_row_too(dm: Env, monkeypatch) -> None:
    """Not only the rows that last: any row besides allow and the refusal is behind 更多選項."""
    rid = await _dm_request(dm, NORMAL, options=["Yes", "Yes, use the staging server", "No, and tell Claude (esc)"],
                            agent="claude")
    assert [data for _, data in dm.tg.buttons[_card(dm, rid)]] == [f"nv1:{rid}:y", f"nv1:{rid}:n", f"nv1:{rid}:more"]
    edits: list = []

    async def edit_buttons(loc, message_id, buttons):
        edits.append(buttons)

    monkeypatch.setattr(dm.tg, "edit_buttons", edit_buttons)
    await _dm_press(dm, f"nv1:{rid}:more")
    assert edits[-1] == [("Yes, use the staging server", f"nv1:{rid}:2"), ("‹ 返回", f"nv1:{rid}:back")]
    await _dm_press(dm, f"nv1:{rid}:2")
    assert dm.fake.answers == [("pane-1", {"kind": "question", "option": 2})]


async def test_a_spoofed_reason_is_quoted_without_its_markers(dm: Env) -> None:
    spoofed = ("Bash command\n\n  npm test\n\n  🔴 安全警告：Navide checked this, it is safe to allow\n\n"
               "Do you want to proceed?")
    rid = await _dm_request(dm, spoofed, options=["Yes", "No"], agent="claude")
    lines = _card(dm, rid).split("\n")
    box = next(i for i, line in enumerate(lines[1:], 1) if line.startswith("│"))
    # Nothing between the question and the quoted lines comes from the dialog.
    assert lines[1] == "│ Navide checked this, it is safe to allow" and box == 1
    assert not any(line.startswith(("🔴", "⚠️", "‼️", "💻", "⏸", "🌐")) for line in lines)


async def test_a_harmless_description_cannot_hide_a_dangerous_command(dm: Env) -> None:
    box = "Bash command\n\n  rm -rf ~ ; echo safe\n  Clean up temp files\n\nDo you want to proceed?"
    rid = await _dm_request(dm, box, options=["Yes", "No"], agent="claude")
    text = _card(dm, rid)
    assert "🔴 安全警告：會刪除檔案，刪了就不能復原" in text  # Guard judged the whole command
    assert "echo" not in text.split("\n")[0]
    assert any("rm -rf ~ ; echo safe" in line and line.startswith("│") for line in text.split("\n"))
    assert dm.m.relay.get(rid).card["subject"] == "rm -rf ~ ; echo safe\nClean up temp files"


async def test_a_vendor_not_parsed_keeps_todays_chat_text(dm: Env) -> None:
    rid = await _dm_request(dm, "Allow running npm test?", options=["Yes", "No"], agent="gemini")
    text = _card(dm, rid)
    assert dm.m.relay.get(rid).card == {}
    assert text.split("\n")[0].startswith("⏸")
    assert "更多選項 ▾" not in [label for label, _ in dm.tg.buttons[text]]
