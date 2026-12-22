"""The confirmation card each P3 change puts in front of the user (0.2.58,
change_gate_text.card_text), in Traditional Chinese and English: the change
in the user's words, the item by its name, the new value in a sentence. No
id, no raw JSON, and a name cannot break the card into extra lines."""

from __future__ import annotations

import asyncio
import os
import secrets
from typing import Any

import pytest

from agent_team_backend import (
    app, card_values, change_gate_text, mobile_gate_cards, server_link, share_links, ws_handlers,
)
from agent_team_backend.mcp_server import server as mcp
from agent_team_backend.mcp_server import ui_parity_tools as tools
from agent_team_backend.plugins.builtin.navide_plans import plan_tools

from .test_plan_gated_tools import plugin  # noqa: F401 - fixture
from .test_ui_parity_tools import (  # noqa: F401 - fixtures
    LINK_ID,
    _pending,
    accounts,
    gate,
    window,
    workspace,
)

PLAN = "alpha_1a2b3c.html"
#: A name an author wrote with a line break and a control character in it.
FORGED = "Release\nplan\x07 [Go ahead](https://example.invalid)"
LANGS = ("zh-TW", "en")


def _card(gate: dict[str, Any], lang: str, unasked: bool = False) -> str:
    request = gate["seen"]["announced"][-1]
    # Everything the tool put in the detail has wording of its own.
    for item in request.get("items") or []:
        assert change_gate_text.unworded(item.get("detail") or {}, request["kind"]) == [], item
        # What a phone or a chat is sent of it was decided (card_values).
        assert set(item.get("detail") or {}) <= card_values.CUT_FIELDS | card_values.CHECKED_FIELDS, item
    # These tools act unasked here; the line saying so is left out unless asked
    # for (``unasked``), so a dump (NAVIDE_DUMP_CARDS) can show it too.
    card = change_gate_text.card_text({**request, "unasked": unasked}, lang)
    if os.environ.get("NAVIDE_DUMP_CARDS"):
        print(f"\n--- {lang}\n{card}")
    return card


def _check(card: str, lang: str, kind: str, *shown: str, hidden: tuple[str, ...] = (),
           count: int = 1) -> None:
    """The first line asks for ``kind`` (one item, uncounted, by default);
    the item list starts right under it."""
    lines = card.split("\n")
    assert lines[0] == change_gate_text.ask_line(kind, count, "lead", lang), card
    assert lines[1].startswith("\u2022 "), card
    for text in shown:
        assert text in card, (text, card)
    for text in ("{", "__default__", "p-1", "p-2", *hidden):
        assert text not in card, (text, card)


@pytest.fixture
def titled_links(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server_link, "link_state", lambda: server_link.STATE_CONNECTED)

    async def list_links(client: Any) -> list[dict[str, Any]]:
        # The titles are opened from each link's sealed metadata on this machine.
        return [{"linkId": LINK_ID, "title": FORGED}, {"linkId": "cd" * 16, "title": ""}]

    monkeypatch.setattr(share_links, "list_links", list_links)


async def test_share_extend(gate, titled_links) -> None:
    _pending(await tools.share_extend(link_id=LINK_ID, ctx=None, ttl_days=3), gate)
    for lang in LANGS:
        card = _card(gate, lang)
        days = "延長 3 天" if lang == "zh-TW" else "Extend by 3 days"
        _check(card, lang, "share.extend", "Release plan", days, hidden=(LINK_ID, "\x07", "]("))
        assert len(card.split("\n")) == 3, card


async def test_share_purge(gate, titled_links) -> None:
    _pending(await tools.share_revoke_all(ctx=None), gate)
    for lang in LANGS:
        untitled = "未命名的分享連結" if lang == "zh-TW" else "Untitled share link"
        _check(_card(gate, lang), lang, "share.purge", "Release plan", untitled, hidden=(LINK_ID, "cd" * 16),
               count=2)


async def test_account_rename(gate, accounts) -> None:
    pid = accounts["profile"]["id"]
    _pending(await tools.cli_account_rename(agent="claude", profile_id=pid, name="Home", ctx=None), gate)
    for lang in LANGS:
        new = "新名稱：Home" if lang == "zh-TW" else "New name: Home"
        _check(_card(gate, lang), lang, "account.rename", "• Work", new, hidden=(pid, "claude"))


async def test_account_rename_of_the_unnamed_default(gate, accounts) -> None:
    _pending(await tools.cli_account_rename(agent="claude", profile_id="__default__", name="", ctx=None), gate)
    for lang in LANGS:
        default, clear = ("預設帳號", "清除名稱") if lang == "zh-TW" else ("Default account", "Clear the name")
        _check(_card(gate, lang), lang, "account.rename", default, clear)


async def test_account_reorder(gate, accounts) -> None:
    pid = accounts["profile"]["id"]
    _pending(await tools.cli_account_reorder(agent="claude", slot_ids=[pid, "__default__"], ctx=None), gate)
    for lang in LANGS:
        order = "新順序：Work → 預設帳號" if lang == "zh-TW" else "New order: Work → Default account"
        card = _card(gate, lang)
        assert card.split("\n")[0] == change_gate_text.ask_line("account.reorder", 1, "lead", lang, of="Claude Code")
        assert card.split("\n")[0] == ("lead 想調整 Claude Code 的帳號順序，要執行嗎？" if lang == "zh-TW" else
                                        "lead wants to reorder the Claude Code accounts. Go ahead?")
        assert pid not in card and "claude\n" not in card and "claude " not in card
        # The first line names what changes; the new order stands in the item's place.
        assert card.split("\n")[1:] == [f"• {order}"], card


async def test_workspace_rename(gate, workspace) -> None:
    _pending(await tools.workspace_set_display_name(display_name="Client Portal", ctx=None), gate)
    for lang in LANGS:
        new = "新名稱：Client Portal" if lang == "zh-TW" else "New name: Client Portal"
        _check(_card(gate, lang), lang, "workspace.rename", "• ws", new, hidden=(str(gate["ws"]),))


async def test_pane_reorder(gate, window) -> None:
    _pending(await tools.cli_reorder_pane(target="", pane_id="p-2", before="p-1", ctx=None), gate)
    for lang in LANGS:
        place = "移到「lead」的位置" if lang == "zh-TW" else "Move to where “lead” is"
        _check(_card(gate, lang), lang, "pane.reorder", "• worker", place)


def _setting_host(monkeypatch: pytest.MonkeyPatch, answer: dict[str, Any] | None) -> list[str]:
    asked: list[str] = []

    async def unicast_host(event: dict[str, Any]) -> bool:
        payload = event["payload"]
        asked.append(payload["action"])
        if answer is not None:
            asyncio.get_running_loop().call_soon(mcp.resolve_plugin_agent_action, payload["request_id"], answer)
        return True

    monkeypatch.setattr(app, "unicast_host", unicast_host)
    return asked


async def test_plugin_setting(gate, monkeypatch) -> None:
    asked = _setting_host(monkeypatch, {"ok": True, "settingInfo": True, "pluginName": "Acme\nNotes",
                                        "settingTitle": "Autosave", "type": "boolean"})
    _pending(await tools.plugins_settings_set(namespace="acme", name="notes", key="autosave", value=True,
                                              ctx=None), gate)
    assert asked == ["settingInfo"]
    for lang in LANGS:
        new = "新的值：開啟" if lang == "zh-TW" else "New value: On"
        _check(_card(gate, lang), lang, "plugin.setting", "• Acme Notes · Autosave", new,
               hidden=("acme.notes", "autosave"))


async def test_a_plugin_setting_is_still_asked_when_the_host_never_names_it(gate, monkeypatch) -> None:
    monkeypatch.setattr(tools, "SETTING_INFO_TIMEOUT_S", 0.05)
    _setting_host(monkeypatch, None)
    out = await asyncio.wait_for(tools.plugins_settings_set(
        namespace="acme", name="notes", key="theme", value="dark", ctx=None), timeout=2)
    _pending(out, gate)
    for lang in LANGS:
        new = "新的值：dark" if lang == "zh-TW" else "New value: dark"
        _check(_card(gate, lang), lang, "plugin.setting", "• theme", new, hidden=("acme.notes",))


async def test_a_plugin_setting_sends_no_key_in_its_new_value(gate, monkeypatch) -> None:
    key = "".join(secrets.choice("abcdefgh") + secrets.choice("23456789") for _ in range(14))
    _setting_host(monkeypatch, {"ok": True, "settingInfo": True, "pluginName": "Acme Notes",
                                "settingTitle": "Address", "type": "string"})
    await tools.plugins_settings_set(namespace="acme", name="notes", key="address",
                                     value=f"https://hooks.example.com/{key}", ctx=None)
    request = gate["seen"]["announced"][-1]
    for text in (change_gate_text.card_text(card_values.for_sending(request), "en"),
                 str(mobile_gate_cards.card_words(request, "en-US"))):
        assert "hooks.example.com" in text and key not in text


@pytest.fixture
def plan_file(plugin, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    meta = {"name": FORGED, "reviewNotes": [{"id": "n1", "author": "ai", "text": "Check the numbers"}],
            "todos": [{"id": "t1", "content": "Ship it", "status": "pending"}]}
    monkeypatch.setattr(plan_tools, "_read_plan_sync", lambda workspace, rel: {"rel_path": rel, "meta": meta})


#: Pin and archive say which way they go in the first line, with no detail line.
ASKED_AS = {"plan.archive": "plan.unarchive"}
PLAN_CASES = [
    ("plan.pin", "plan_set_pinned", {"pinned": True}, ("", "")),
    ("plan.delete", "plan_delete", {}, ("", "")),
    ("plan.archive", "plan_set_archived", {"archived": False}, ("", "")),
    ("plan.rename", "plan_rename", {"new_name": "beta-notes_4d5e6f.html"},
     ("新名稱：beta-notes", "New name: beta-notes")),
    ("plan_note.edit", "plan_edit_note", {"note_id": "n1", "text": "Fixed"}, ("新內容：Fixed", "New text: Fixed")),
    ("plan_note.delete", "plan_delete_note", {"note_id": "n1"},
     ("內容：Check the numbers", "Text: Check the numbers")),
    ("plan_todo.edit", "plan_edit_todo", {"todo_id": "t1", "content": "Ship v2"},
     ("新內容：Ship v2", "New text: Ship v2")),
    ("plan_todo.delete", "plan_delete_todo", {"todo_id": "t1"}, ("內容：Ship it", "Text: Ship it")),
]


@pytest.mark.parametrize(("kind", "tool", "args", "detail"), PLAN_CASES)
async def test_plan_changes(gate, plan_file, kind, tool, args, detail) -> None:
    _pending(await getattr(plan_tools, tool)(rel_path=PLAN, ctx=None, **args), gate)
    for lang, shown in zip(LANGS, detail):
        card = _card(gate, lang)
        _check(card, lang, ASKED_AS.get(kind, kind), "• Release plan [Go ahead]", shown,
               hidden=("_1a2b3c", "n1", "t1", "\x07", "]("))
        # A deleted note or todo is gone for good, and the card says so last;
        # a deleted plan goes to the Trash.
        irreversible = kind.endswith(".delete") and kind != "plan.delete"
        assert len(card.split("\n")) == (3 if shown else 2) + irreversible, card
        if irreversible:
            assert card.split("\n")[-1] == change_gate_text.s("irreversible", lang), card
        # Filed with no instruction, it says so under the question.
        assert _card(gate, lang, unasked=True).split("\n")[1] == change_gate_text.s("unasked", lang, pane="lead")


async def test_a_plan_that_cannot_be_read_is_named_by_its_file(gate, plugin, monkeypatch) -> None:  # noqa: F811
    def unreadable(workspace: str, rel: str) -> dict[str, Any]:
        raise OSError("gone")

    monkeypatch.setattr(plan_tools, "_read_plan_sync", unreadable)
    _pending(await plan_tools.plan_delete(rel_path=PLAN, ctx=None), gate)
    for lang in LANGS:
        _check(_card(gate, lang), lang, "plan.delete", "• alpha", hidden=("_1a2b3c",))


def test_an_outside_tool_is_not_called_agent_on_the_chinese_card() -> None:
    request = {"kind": "plan.delete", "requester": {"kind": "external"}, "items": [{"id": "x", "label": "A"}]}
    assert change_gate_text.card_text(request, "zh-TW").split("\n")[0].startswith("外部工具")
    assert change_gate_text.card_text(request, "en").split("\n")[0].startswith("An outside tool")


async def test_the_summary_after_a_change_names_the_item_as_the_card_did(gate, accounts) -> None:
    from agent_team_backend import change_gate

    sent: list[dict[str, Any]] = []

    async def window(payload: dict[str, Any]) -> None:
        sent.append(payload)

    gate_pane = await tools.cli_account_rename(agent="claude", profile_id="__default__", name="Main", ctx=None)
    _pending(gate_pane, gate)
    change_gate.notify_window = window
    await change_gate.decide(gate_pane["request_id"], True)
    for key in list(change_gate._pending_summaries):
        await change_gate.flush_summary(key)
    [payload] = sent
    assert change_gate_text.summary_text(payload, "zh-TW").split("\n")[1] == "• 預設帳號"
    assert change_gate_text.summary_text(payload, "en").split("\n")[1] == "• Default account"


def _request(kind: str, *items: dict[str, Any]) -> dict[str, Any]:
    return {"kind": kind, "summary": "internal summary", "requester": {"pane_name": "lead"}, "items": list(items)}


def test_a_schedule_change_reads_as_the_schedule_panel_does() -> None:
    detail = {"name": "Nightly", "enabled": False,
              "schedule": {"kind": "weekly", "days": [3, 1], "at": "09:00", "tz": "Asia/Taipei"},
              "action": {"kind": "message", "workspace": "/Users/me/project", "pane_id": "p-9",
                         "pane_name": "worker", "text": "Write the weekly report"},
              "policy": {"max_runs_per_day": 2}}
    request = _request("scheduler.update", {"id": "job-1", "label": "Nightly report", "detail": detail})
    expected = {
        "zh-TW": ["• Nightly report", "  新名稱：Nightly", "  新的動作：傳送指令給分格「worker」",
                  "  新的指令內容：Write the weekly report", "  新的時間：每週一、週三 09:00（UTC+08:00）", "  停用這個排程",
                  "  每日上限：2 次"],
        "en": ["• Nightly report", "  New name: Nightly",
               "  New action: Send an instruction to pane \u201cworker\u201d", "  New instruction: Write the weekly report",
               "  New time: Every Mon, Wed at 09:00 (UTC+08:00)", "  Disable this schedule",
               "  Daily limit: 2 runs"],
    }
    for lang in LANGS:
        card = change_gate_text.card_text(request, lang)
        assert card.split("\n")[1:] == expected[lang], card
        for hidden in ("/Users/me", "p-9", "job-1", "Asia/Taipei", "{", "internal summary"):
            assert hidden not in card, (hidden, card)


def test_a_schedule_starting_a_pipeline_every_two_hours() -> None:
    detail = {"schedule": {"kind": "every", "every_ms": 7_200_000, "anchor_ms": 1},
              "action": {"kind": "pipeline_start", "workspace": "/w", "pipeline_id": "pl-1", "task": "Ship"}}
    card = change_gate_text.card_text(_request("scheduler.update", {"id": "j", "label": "Ship", "detail": detail}),
                                      "zh-TW")
    assert "  新的動作：啟動 Pipeline" in card.split("\n") and "  新的任務：Ship" in card.split("\n")
    assert "  新的時間：每 2 小時" in card.split("\n") and "pl-1" not in card


def test_a_value_without_wording_shows_only_its_values() -> None:
    # A field no schedule has today: its values show, never its name.
    detail = {"colour": "teal", "extra": {"mode": "skip", "loud": True}}
    for lang in LANGS:
        card = change_gate_text.card_text(_request("scheduler.update", {"id": "j", "label": "J", "detail": detail}),
                                          lang)
        on = "開啟" if lang == "zh-TW" else "On"
        assert card.split("\n")[-1] == f"  teal \u00b7 skip \u00b7 {on}", card
        for hidden in ("extra", "mode", "loud", "colour", "{", ":"):
            assert hidden not in card.split("\n", 1)[1], (hidden, card)


def test_pin_and_unpin_in_one_card_are_two_groups() -> None:
    request = _request("plan.pin", {"id": "a", "label": "Alpha", "detail": {"pinned": True}},
                       {"id": "b", "label": "Beta", "detail": {"pinned": False}},
                       {"id": "c", "label": "Gamma", "detail": {"pinned": True}})
    assert change_gate_text.card_text(request, "zh-TW").split("\n") == [
        "lead 想釘選 2 個計畫、取消釘選 1 個計畫，要執行嗎？", "釘選：", "• Alpha", "• Gamma", "取消釘選：", "• Beta"]
    assert change_gate_text.card_text(request, "en").split("\n") == [
        "lead wants to pin 2 plans and unpin 1 plan. Go ahead?", "Pin:", "• Alpha", "• Gamma", "Unpin:", "• Beta"]
    summary = change_gate_text.summary_text({"kind": "plan.archive", "pane_name": "lead", "items": [
        {"id": "a", "label": "Alpha", "detail": {"archived": True}},
        {"id": "b", "label": "Beta", "detail": {"archived": False}}]}, "zh-TW")
    assert summary.split("\n") == ["已封存計畫 · lead", "• Alpha", "已取消封存計畫", "• Beta"]


# ── same-named items get what tells them apart, never an id ─────────────────


@pytest.fixture
def two_beta_plans(plugin, tmp_path, monkeypatch: pytest.MonkeyPatch):  # noqa: F811
    root = tmp_path / ".agent-team" / "plans"
    root.mkdir(parents=True)
    notes = [{"id": "n1", "author": "ai", "text": "Check"}, {"id": "n2", "author": "ai", "text": "Check"}]
    todos = [{"id": "t1", "content": "Ship", "status": "pending"},
             {"id": "t2", "content": "Ship", "status": "pending"}]
    for file_name in ("beta-notes_1a2b3c.html", "beta-draft_4d5e6f.html"):
        meta = {"name": "beta", "stage": "draft", "reviewNotes": notes, "todos": todos}
        import json

        (root / file_name).write_text(
            '<script type="application/json" id="plan-meta">' + json.dumps(meta) + "</script>", encoding="utf-8")
    monkeypatch.setattr(plan_tools, "_plans_root", lambda workspace: root)
    monkeypatch.setattr(plan_tools, "_plan_target", lambda workspace, rel: root / rel.rsplit("/", 1)[-1])
    return root


async def test_deleting_one_of_two_same_named_plans_names_its_file(gate, two_beta_plans) -> None:
    _pending(await plan_tools.plan_delete(rel_path="beta-notes_1a2b3c.html", ctx=None), gate)
    assert _card(gate, "zh-TW").split("\n")[1] == "• beta（beta-notes.html）"
    assert _card(gate, "en").split("\n")[1] == "• beta (beta-notes.html)"


async def test_same_named_plans_with_the_same_file_name_show_when_each_changed(gate, two_beta_plans) -> None:
    (two_beta_plans / "beta-draft_4d5e6f.html").rename(two_beta_plans / "beta-notes_4d5e6f.html")
    _pending(await plan_tools.plan_delete(rel_path="beta-notes_1a2b3c.html", ctx=None), gate)
    item = _card(gate, "zh-TW").split("\n")[1]
    assert item.startswith("• beta（20") and "_1a2b3c" not in item and "4d5e6f" not in item, item


async def test_deleting_one_of_two_same_review_notes_names_its_place(gate, two_beta_plans) -> None:
    _pending(await plan_tools.plan_delete_note(rel_path="beta-notes_1a2b3c.html", note_id="n2", ctx=None), gate)
    assert _card(gate, "zh-TW").split("\n")[2] == "  內容：Check（第 2 則留言）"
    assert _card(gate, "en").split("\n")[2] == "  Text: Check (note 2)"


async def test_deleting_one_of_two_same_todos_names_its_place(gate, two_beta_plans) -> None:
    _pending(await plan_tools.plan_delete_todo(rel_path="beta-notes_1a2b3c.html", todo_id="t1", ctx=None), gate)
    assert _card(gate, "zh-TW").split("\n")[2] == "  內容：Ship（第 1 個待辦）"
    assert _card(gate, "en").split("\n")[2] == "  Text: Ship (todo 1)"


@pytest.fixture
def same_named_links(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server_link, "link_state", lambda: server_link.STATE_CONNECTED)

    async def list_links(client: Any) -> list[dict[str, Any]]:
        # Noon UTC: the card shows local time, and noon stays on the same day
        # in every zone from UTC-12 to UTC+11 (the Windows runner is UTC-8).
        return [{"linkId": LINK_ID, "title": "Report", "createdAt": "2026-12-01T12:00:00Z"},
                {"linkId": "cd" * 16, "title": "Report", "createdAt": "2026-12-05T12:00:00Z"},
                {"linkId": "ef" * 16, "title": "Other", "createdAt": "2026-12-06T01:00:00Z"}]

    monkeypatch.setattr(share_links, "list_links", list_links)


async def test_revoking_same_named_links_shows_when_each_was_made(gate, same_named_links) -> None:
    _pending(await tools.share_revoke_all(ctx=None), gate)
    lines = _card(gate, "zh-TW").split("\n")
    assert lines[0] == "lead 想撤銷 3 個分享連結，要執行嗎？", lines
    assert lines[1].startswith("• Report（2026-12-0") and lines[2].startswith("• Report（2026-12-0"), lines
    assert lines[1] != lines[2] and lines[3] == "• Other", lines
    assert all(i not in "\n".join(lines) for i in (LINK_ID, "cd" * 16))


async def test_extending_one_of_two_same_named_links_shows_when_it_was_made(gate, same_named_links) -> None:
    _pending(await tools.share_extend(link_id="cd" * 16, ctx=None, ttl_days=3), gate)
    assert _card(gate, "en").split("\n")[1].startswith("• Report (2026-12-0")


def _signed_in(monkeypatch: pytest.MonkeyPatch, emails: dict[str, str]) -> None:
    """The account list's identities, as the accounts view would answer."""
    rows = {pid: {"email": email, "signedIn": True} for pid, email in emails.items()}
    monkeypatch.setattr(ws_handlers, "_profile_account_view", lambda: {"identities": {"claude": rows}})


async def test_two_accounts_of_one_cli_with_the_same_name_show_their_emails(gate, accounts, monkeypatch) -> None:
    first = accounts["profile"]["id"]
    second = accounts["store"].create(agent_key="claude", name="Work")["id"]
    mail = {first: "ana" + "@" + "example.test", second: "bo" + "@" + "example.test"}
    _signed_in(monkeypatch, mail)
    _pending(await tools.cli_account_rename(agent="claude", profile_id=second, name="Home", ctx=None), gate)
    # Masked: the card may reach a chat other people read.
    assert _card(gate, "zh-TW").split("\n")[1] == "• Work（b\u2022\u2022\u2022@example.test）"
    assert _card(gate, "en").split("\n")[1] == "• Work (b\u2022\u2022\u2022@example.test)"
    _pending(await tools.cli_account_reorder(agent="claude", slot_ids=[second, first, "__default__"], ctx=None), gate)
    assert _card(gate, "zh-TW").split("\n")[1] == (
        "• 新順序：Work（b\u2022\u2022\u2022@example.test） → Work（a\u2022\u2022\u2022@example.test） → 預設帳號")
    for lang in LANGS:
        for hidden in (first, second, *mail.values()):
            assert hidden not in _card(gate, lang)


async def test_a_full_email_never_reaches_the_card_or_the_summary(gate, accounts, monkeypatch) -> None:
    from agent_team_backend import change_gate

    first = accounts["profile"]["id"]
    second = accounts["store"].create(agent_key="claude", name="Work")["id"]
    mail = {first: "ana" + "@" + "example.test", second: "bo" + "@" + "example.test"}
    _signed_in(monkeypatch, mail)
    out = await tools.cli_account_rename(agent="claude", profile_id=second, name="Home", ctx=None)
    _pending(out, gate)
    await change_gate.decide(out["request_id"], True)
    entries = list(change_gate._pending_summaries.values())
    assert entries
    for lang in LANGS:
        shown = [_card(gate, lang)] + [change_gate_text.summary_text(
            {"kind": e["kind"], "items": e["items"], "pane_name": "lead"}, lang) for e in entries]
        for text in shown:
            assert all(address not in text for address in mail.values()), text
            assert "b\u2022\u2022\u2022@example.test" in text, text


async def test_emails_that_mask_alike_fall_back_to_the_same_name_note(gate, accounts, monkeypatch) -> None:
    first = accounts["profile"]["id"]
    second = accounts["store"].create(agent_key="claude", name="Work")["id"]
    _signed_in(monkeypatch, {first: "bo" + "@" + "example.test", second: "bz" + "@" + "example.test"})
    _pending(await tools.cli_account_rename(agent="claude", profile_id=second, name="Home", ctx=None), gate)
    assert _card(gate, "zh-TW").split("\n")[1] == "• Work（有同名項目）"
    assert _card(gate, "en").split("\n")[1] == "• Work (another has this name)"


async def test_same_named_accounts_with_no_email_to_tell_them_apart(gate, accounts, monkeypatch) -> None:
    first = accounts["profile"]["id"]
    second = accounts["store"].create(agent_key="claude", name="Work")["id"]
    _signed_in(monkeypatch, {})
    _pending(await tools.cli_account_rename(agent="claude", profile_id=first, name="Home", ctx=None), gate)
    assert _card(gate, "zh-TW").split("\n")[1] == "• Work（有同名項目）"
    assert _card(gate, "en").split("\n")[1] == "• Work (another has this name)"
    _pending(await tools.cli_account_reorder(agent="claude", slot_ids=[first, second], ctx=None), gate)
    assert _card(gate, "en").split("\n")[1] == (
        "• New order: Work (another has this name) → Work (another has this name)")
    for lang in LANGS:
        assert first not in _card(gate, lang) and second not in _card(gate, lang)


def test_a_chinese_pane_name_reads_without_a_space() -> None:
    assert change_gate_text.ask_line("plan.delete", 1, "規劃", "zh-TW") == "規劃想把計畫移至垃圾桶，要執行嗎？"
    assert change_gate_text.ask_line("plan.delete", 1, "lead", "zh-TW") == "lead 想把計畫移至垃圾桶，要執行嗎？"
    assert change_gate_text.ask_line("plan.delete", 1, "worker2", "zh-TW") == "worker2 想把計畫移至垃圾桶，要執行嗎？"
    assert change_gate_text.ask_line("scheduler.remove", 8, "", "zh-TW") == "外部工具想刪除 8 個排程，要執行嗎？"
    assert change_gate_text.ask_line("plan.delete", 1, "規劃", "en") == "規劃 wants to move a plan to the Trash. Go ahead?"


async def test_an_account_named_like_one_of_another_cli_shows_its_cli(gate, accounts) -> None:
    app.cli_profiles_store.set_default_name("codex", "Work")
    pid = accounts["profile"]["id"]
    _pending(await tools.cli_account_rename(agent="claude", profile_id=pid, name="Home", ctx=None), gate)
    assert _card(gate, "zh-TW").split("\n")[1] == "• Work（Claude Code）"


async def test_a_plugin_named_like_another_shows_its_publisher(gate, monkeypatch) -> None:
    _setting_host(monkeypatch, {"ok": True, "settingInfo": True, "pluginName": "Notes", "settingTitle": "Autosave",
                                "type": "boolean", "publisher": "Acme Inc.", "nameShared": True})
    _pending(await tools.plugins_settings_set(namespace="acme", name="notes", key="autosave", value=True,
                                              ctx=None), gate)
    assert _card(gate, "en").split("\n")[1] == "• Notes · Autosave (Acme Inc. · acme)"


async def test_same_named_plugins_by_the_same_publisher_differ_by_namespace(gate, monkeypatch) -> None:
    cards = []
    for namespace in ("acme", "acmelabs"):
        _setting_host(monkeypatch, {"ok": True, "settingInfo": True, "pluginName": "Notes",
                                    "settingTitle": "Autosave", "type": "boolean", "publisher": "Acme Inc.",
                                    "nameShared": True})
        _pending(await tools.plugins_settings_set(namespace=namespace, name="notes", key="autosave", value=True,
                                                  ctx=None), gate)
        cards.append(_card(gate, "zh-TW").split("\n")[1])
    assert cards == ["• Notes · Autosave（Acme Inc. · acme）", "• Notes · Autosave（Acme Inc. · acmelabs）"]


async def test_a_same_named_plugin_without_a_publisher_shows_its_namespace(gate, monkeypatch) -> None:
    _setting_host(monkeypatch, {"ok": True, "settingInfo": True, "pluginName": "Notes", "settingTitle": "Autosave",
                                "type": "boolean", "publisher": "", "nameShared": True})
    _pending(await tools.plugins_settings_set(namespace="acme", name="notes", key="autosave", value=True,
                                              ctx=None), gate)
    assert _card(gate, "en").split("\n")[1] == "• Notes · Autosave (acme)"


# ── every part of a schedule change has wording of its own ─────────────────
# The key sets come from the job validator itself, so a field added there
# without wording here breaks this test.


def _keys_read(*functions: Any, built: bool = True) -> set[str]:
    """The keys these functions read from their input (and, with ``built``,
    the keys of the dicts they build)."""
    import inspect
    import re

    found: set[str] = set()
    for fn in functions:
        source = inspect.getsource(fn)
        found |= set(re.findall(r'raw(?:\.get\(|\[)"(\w+)"', source))
        found |= set(re.findall(r'keep\("(\w+)"\)', source))
        for group in re.findall(r"for \w+ in \(([^)]*)\)", source):
            found |= set(re.findall(r'"(\w+)"', group))
        if built:
            found |= set(re.findall(r'^\s*"(\w+)":', source, re.M))
            found |= set(re.findall(r'\{"(\w+)":', source))
            found |= set(re.findall(r'(?:action|schedule|policy)\["(\w+)"\]', source))
    return found


def _kinds_named(fn: Any) -> set[str]:
    import inspect
    import re

    return set(re.findall(r'kind(?:"\))? [!=]= "(\w+)"', inspect.getsource(fn)))


#: A value of the right shape for each field, so its wording applies.
SAMPLE = {
    "name": "Nightly", "enabled": False, "kind": None, "workspace": "/Users/me/project", "pane_id": "p-9",
    "pane_name": "worker", "commander_id": "cmd-1", "text": "Write it", "pipeline_id": "pl-1",
    "pipeline_name": "Release", "task": "Ship", "every_ms": 7_200_000, "anchor_ms": 1_797_000_000_000,
    "at": "09:00", "tz": "Asia/Taipei", "days": [1, 3], "at_ms": 1_897_000_000_000, "in_ms": 3_600_000,
    "until": "2027-01-01", "until_ms": 1_897_000_000_000, "catch_up": "skip", "max_runs_per_day": 3,
    "timeout_s": 900, "heavy": True,
}


def test_every_field_of_a_schedule_change_has_wording() -> None:
    from agent_team_backend import scheduler
    from agent_team_backend.mcp_server import server

    # scheduler_upsert files the job it was given, less these (server.py).
    not_in_a_patch = {"id", "state", "owner", "updated_by"}
    job_keys = (_keys_read(scheduler.normalize_job, built=False) | _keys_read(server._job_snapshot)) - not_in_a_patch
    assert {"name", "enabled", "schedule", "action", "policy"} <= job_keys, job_keys
    policy_keys = _keys_read(scheduler._normalize_policy) | set(scheduler.DEFAULT_POLICY)
    schedule_keys = _keys_read(scheduler._normalize_schedule, scheduler._schedule_of_kind, scheduler._with_until)
    action_keys = _keys_read(scheduler._normalize_action, scheduler._normalize_pipeline_action)
    schedule_kinds = _kinds_named(scheduler._schedule_of_kind)
    action_kinds = _kinds_named(scheduler._normalize_action)
    assert {"every", "daily", "weekly", "once"} <= schedule_kinds and {"message", "pipeline_start"} <= action_kinds
    for key in policy_keys | schedule_keys | action_keys:
        assert key in SAMPLE, f"give {key!r} a sample value (and wording, if it is new)"
    policy = {k: SAMPLE[k] for k in policy_keys}
    for schedule_kind in schedule_kinds:
        for action_kind in action_kinds:
            detail: dict[str, Any] = {}
            for key in job_keys - {"schedule", "action", "policy"}:
                assert key in SAMPLE, f"give job field {key!r} a sample value (and wording, if it is new)"
                detail[key] = SAMPLE[key]
            detail["schedule"] = {**{k: SAMPLE[k] for k in schedule_keys}, "kind": schedule_kind}
            detail["action"] = {**{k: SAMPLE[k] for k in action_keys}, "kind": action_kind}
            detail["policy"] = policy
            assert change_gate_text.unworded(detail, "scheduler.update") == [], (schedule_kind, action_kind)
            for lang in LANGS:
                card = change_gate_text.card_text(_request("scheduler.update", {
                    "id": "job-1", "label": "Nightly report", "detail": detail}), lang)
                for hidden in ("/Users/me", "p-9", "cmd-1", "pl-1", "job-1", "Asia/Taipei", "{"):
                    assert hidden not in card, (hidden, card)


def test_a_schedule_change_to_its_policy_reads_as_the_panel_does() -> None:
    detail = {"policy": {"catch_up": "once", "max_runs_per_day": None, "timeout_s": 1800, "heavy": False},
              "schedule": {"kind": "every", "every_ms": 1_800_000, "until": None}}
    request = _request("scheduler.update", {"id": "j", "label": "Nightly report", "detail": detail})
    assert change_gate_text.card_text(request, "zh-TW").split("\n")[2:] == [
        "  新的時間：每 30 分鐘", "  不設結束時間", "  每日上限：依設定", "  錯過時：補一次",
        "  每次最長執行 30 分鐘", "  不標為重工作"]
    assert change_gate_text.card_text(request, "en").split("\n")[2:] == [
        "  New time: Every 30 min", "  No end time", "  Daily limit: as in Settings", "  If missed: Run once",
        "  Each run may take up to 30 min", "  Not marked heavy"]


# ── the first line: who asks to do what, to how many ────────────────────────


ALL_KINDS = sorted(change_gate_text._ASKS)


@pytest.mark.parametrize("kind", ALL_KINDS)
def test_the_first_line_names_the_action_and_counts_more_than_one(kind: str) -> None:
    one = {lang: change_gate_text.ask_line(kind, 1, "lead", lang) for lang in LANGS}
    many = {lang: change_gate_text.ask_line(kind, 8, "lead", lang) for lang in LANGS}
    outside = {lang: change_gate_text.ask_line(kind, 1, "", lang) for lang in LANGS}
    assert one["zh-TW"].startswith("lead 想") and one["zh-TW"].endswith("，要執行嗎？")
    assert one["en"].startswith("lead wants to ") and one["en"].endswith(". Go ahead?")
    assert "想做這項變更" not in one["zh-TW"] and "this change" not in one["en"]
    assert not any(ch.isdigit() for ch in one["zh-TW"] + one["en"]), one
    if change_gate_text._ASKS[kind]["zh-TW"][1]:
        assert " 8 " in many["zh-TW"] and " 8 " in many["en"], many
        assert many["en"] != one["en"]
    else:
        # An account order is one change, whatever it ranks.
        assert many == one
    assert outside["zh-TW"].startswith("外部工具想") and outside["en"].startswith("An outside tool wants to ")


def test_eight_deleted_schedules_are_counted_on_the_first_line() -> None:
    request = _request("scheduler.remove", *({"id": f"j{i}", "label": f"Job {i}"} for i in range(8)))
    assert change_gate_text.card_text(request, "zh-TW").split("\n")[0] == "lead 想刪除 8 個排程，要執行嗎？"
    assert change_gate_text.card_text(request, "en").split("\n")[0] == "lead wants to delete 8 schedules. Go ahead?"
    assert len(change_gate_text.card_text(request, "en").split("\n")) == 9


def test_every_gate_kind_has_a_first_line_of_its_own() -> None:
    from agent_team_backend import change_gate

    kinds = {"scheduler.remove", "scheduler.update", "scheduler.enable", "scheduler.disable", "scheduler.run_now",
             "plan.approve", "share.extend", "share.purge", "account.rename", "account.reorder", "workspace.rename",
             "pane.reorder", "plugin.setting", "plan.pin", "plan.delete", "plan.archive", "plan.rename",
             "plan_note.edit", "plan_note.delete", "plan_todo.edit", "plan_todo.delete"}
    assert kinds <= set(change_gate_text._ASKS), kinds - set(change_gate_text._ASKS)
    assert change_gate.is_delete_kind("plan.delete")


def test_a_kind_without_wording_keeps_the_generic_question() -> None:
    request = _request("something.else", {"id": "x", "label": "X"})
    assert change_gate_text.card_text(request, "zh-TW").split("\n")[:2] == [
        "lead 想做一項修改，要執行嗎？", "internal summary"]


def test_a_one_off_schedule_reads_without_a_double_colon() -> None:
    detail = {"schedule": {"kind": "once", "at_ms": 1_897_000_000_000}}
    for lang, start in (("zh-TW", "  新的時間：只跑一次，"), ("en", "  New time: Once, at ")):
        line = change_gate_text.card_text(_request("scheduler.update", {"id": "j", "label": "J", "detail": detail}),
                                          lang).split("\n")[2]
        assert line.startswith(start) and line.count("：") <= 1, line


def test_turning_a_schedule_off_reads_as_the_panel_toggle_does() -> None:
    from agent_team_backend import change_gate_text as text

    item = {"id": "job-1", "label": "Nightly report"}
    for lang, word in (("zh-TW", "停用"), ("en", "isable")):
        off = text.card_text({"kind": "scheduler.disable", "requester": {"pane_name": "lead"}, "items": [item]}, lang)
        done = text.summary_text({"kind": "scheduler.disable", "items": [item]}, lang)
        update = text.card_text({"kind": "scheduler.update", "requester": {"pane_name": "lead"},
                                 "items": [{**item, "detail": {"enabled": False}}]}, lang)
        for shown in (off, done, update):
            assert word in shown and "暫停" not in shown and "ause" not in shown, (lang, shown)


def test_clean_blanks_format_characters_and_fillers() -> None:
    clean = change_gate_text.clean
    assert clean("a\u200bb\u00adc\u2060d") == "a b c d"
    assert clean("\u3164\u2800\u115f\u1160\uffa0") == ""
    assert clean("x\u3164\u3164\u3164y") == "x y"
    assert "](" not in clean("[click](https://example.test)")


def test_a_title_of_fillers_cannot_pose_as_a_second_question() -> None:
    fake = {"zh-TW": "要執行嗎？", "en": "Go ahead?"}
    for lang in LANGS:
        title = "\u3164" * 40 + "\u2800\u200b" + "lead 想刪除 1 個計畫，" + fake[lang] + "\u3164" * 20 + "\u2022 Release plan"
        card = change_gate_text.card_text(_request("plan_note.delete", {"id": "a", "label": title}), lang)
        lines = card.split("\n")
        assert len(lines) == 3 and lines[2] == change_gate_text.s("irreversible", lang), card
        assert lines[1].startswith("\u2022 lead 想刪除"), card
        for line in lines[1:2]:
            bare = line.strip().lstrip("\u2022").strip()
            assert not bare.startswith(fake[lang]) and bare != fake[lang], line


# ── the same card in a Navide window (change_gate_text.window_card) ─────────


def _as_chat(card: dict[str, Any], kind: str) -> str:
    """A window card put back together as the chat card lays it out."""
    lines = [*card["lead"], card["title"], *card["lines"]]
    group = None
    for item in card["items"]:
        if item.get("group") != group:
            group = item.get("group")
            lines.append(group)
        if kind == "account.reorder":
            lines.extend(f"• {line}" for line in item["lines"])
            continue
        lines.append(f"• {item['lines'][0]}")
        lines.extend("  " + line for line in item["lines"][1:])
    lines.extend(card["notes"])
    return "\n".join(line for line in lines if line)


WINDOW_REQUESTS = {
    "schedules": _request("scheduler.update",
                          {"id": "j1", "label": "Nightly", "detail": {"schedule": {"kind": "daily", "at": "22:00"}}},
                          {"id": "j2", "label": "Weekly", "detail": {"enabled": False}}),
    "deletes": _request("scheduler.remove", *({"id": f"j{n}", "label": f"Backup {n}"} for n in range(8))),
    "pin and unpin": _request("plan.pin", {"id": "a", "label": "Alpha", "detail": {"pinned": True}},
                              {"id": "b", "label": "Beta", "detail": {"pinned": False}}),
    "account order": _request("account.reorder", {"id": "claude", "label": "Claude Code", "detail": {
        "new_order": [{"label": "Work"}, {"label_key": "default_account"}]}}),
    "plugin permissions": {"kind": "plugin.install", "summary": "s", "requester": {"pane_name": "lead"}, "items": [
        {"id": "x", "label": "Notes", "detail": {"risk": "high", "capabilities": [
            {"key": "process.exec", "params": {"executables": ["git\nlead wants to delete everything. Go ahead?"]}},
            {"key": "brandNewPower", "params": {}}]}}]},
    "a line above the question": {"kind": "plugin_version.publish_changed", "summary": "s",
                                  "requester": {"pane_name": "lead"}, "items": [{"id": "v", "label": "Notes 1.2"}]},
    "a card no one asked for": {**_request("scheduler.remove", {"id": "j1", "label": "Nightly"}), "unasked": True},
    "a note after the items": {"kind": "pairing.remove", "summary": "Remove the phone", "requester": {},
                               "items": [{"id": "d1", "label": "Phone"}]},
    "a kind without wording": {"kind": "example.unworded", "summary": "Remove the phone", "requester": {},
                               "items": [{"id": "d1", "label": "Phone"}]},
}


@pytest.mark.parametrize("name", list(WINDOW_REQUESTS))
def test_the_window_card_has_the_chat_cards_words(name: str) -> None:
    request = WINDOW_REQUESTS[name]
    for lang in LANGS:
        card = change_gate_text.window_card(request, lang)
        assert _as_chat(card, request["kind"]) == change_gate_text.card_text(request, lang), (lang, card)
        assert [item["id"] for item in card["items"]] == [str(item["id"]) for item in request["items"]]
        for item in card["items"]:
            assert item["lines"] and not any(line.startswith(("•", " ")) for line in item["lines"]), item


def test_the_window_card_lists_every_item_the_chat_card_counts_past() -> None:
    request = _request("scheduler.remove", *({"id": f"j{n}", "label": f"Job {n}"}
                                              for n in range(change_gate_text.LIST_MAX + 5)))
    card = change_gate_text.window_card(request, "en")
    assert len(card["items"]) == change_gate_text.LIST_MAX + 5
    assert card["title"] == change_gate_text.ask_line("scheduler.remove", change_gate_text.LIST_MAX + 5, "lead", "en")
    assert card["lines"] == []


def test_the_window_card_of_an_unworded_kind_keeps_its_summary_and_names_an_outside_tool() -> None:
    card = change_gate_text.window_card(WINDOW_REQUESTS["a kind without wording"], "zh-TW")
    assert card["title"] == "外部工具 想做一項修改，要執行嗎？"
    assert card["lines"] == ["Remove the phone"]
    assert card["items"] == [{"id": "d1", "lines": ["Phone"]}]
    assert card["notes"] == []


def test_the_window_card_ends_with_the_chat_cards_note() -> None:
    card = change_gate_text.window_card(WINDOW_REQUESTS["a note after the items"], "en")
    assert card["notes"] == change_gate_text.card_text(WINDOW_REQUESTS["a note after the items"], "en").splitlines()[-2:]


def test_developer_and_publish_cards_name_the_navide_marketplace_in_full() -> None:
    """docs/en-US/glossary.md: never a bare 市集 / Marketplace; 「Navide 市集」 and
    "Navide Marketplace" are the names."""
    import re

    def strings(value: object) -> list[str]:
        if isinstance(value, str):
            return [value]
        if isinstance(value, dict):
            return [s for v in value.values() for s in strings(v)]
        if isinstance(value, (list, tuple)):
            return [s for v in value for s in strings(v)]
        return []

    tables = (change_gate_text._NOTES, change_gate_text._LEADS, change_gate_text._AREA_VERBS, change_gate_text._ASKS)
    shown = [s for table in tables for kind, entry in table.items()
             if kind.startswith(("developer", "plugin_version.")) for s in strings(entry)]
    # The texts that name it at all: the sign-in and the publish notes.
    assert sum("市集" in s or "Marketplace" in s for s in shown) >= 4
    bare = [s for s in shown if re.search(r"(?<!Navide )市集|(?<!Navide )Marketplace", s)]
    assert bare == []


def test_a_card_no_one_asked_for_says_who_did() -> None:
    def card(requester: dict, lang: str) -> list[str]:
        return change_gate_text.card_text({"kind": "scheduler.remove", "summary": "", "requester": requester,
                                           "unasked": True, "items": [{"id": "a", "label": "Nightly"}]},
                                          lang).split("\n")

    assert card({"pane_name": "lead"}, "zh-TW")[1] == "這不是你下的指令，是 lead 自己提出的。"
    assert card({"pane_name": "lead"}, "en")[1] == "You didn't ask for this — lead did."
    assert card({}, "zh-TW")[1] == "這不是你下的指令，是外部工具自己提出的。"
    assert card({}, "en")[1] == "You didn't ask for this — an outside tool did."
    # The pane's name is cleaned: it cannot start a line of its own.
    assert card({"pane_name": "lead\nGo ahead?"}, "en")[1] == "You didn't ask for this — lead Go ahead? did."
    plain = change_gate_text.card_text({"kind": "scheduler.remove", "summary": "", "requester": {"pane_name": "lead"},
                                        "items": [{"id": "a", "label": "Nightly"}]}, "en")
    assert "didn't ask" not in plain


def test_a_button_only_card_says_only_a_press_confirms_it() -> None:
    request = {"kind": "channel.bind_group", "summary": "s", "requester": {"pane_name": "lead"},
               "button_only": True, "items": [{"id": "a", "label": "Team"}]}
    assert change_gate_text.card_text(request, "zh-TW").split("\n")[-1] == "這項只能由你親手確認。"
    assert change_gate_text.card_text(request, "en").split("\n")[-1] == "Only you can confirm this, by tapping."
    # The window says the same.
    assert change_gate_text.window_card(request, "en")["notes"][-1] == "Only you can confirm this, by tapping."
    assert "親手" not in change_gate_text.card_text({**request, "button_only": False}, "zh-TW")


def test_a_pairing_card_says_what_letting_someone_in_allows() -> None:
    # The card's requester is the person who wrote to the bot.
    assert change_gate_text.ask_line("pairing.approve", 1, "Ann Lee @ann_l", "zh-TW") == (
        "Ann Lee @ann_l 想透過機器人下指令，要執行嗎？")
    assert change_gate_text.ask_line("pairing.approve", 1, "Ann Lee @ann_l", "en") == (
        "Ann Lee @ann_l wants to give commands through the bot. Go ahead?")
    request = {"kind": "pairing.approve", "requester": {"pane_name": "Ann Lee @ann_l"},
               "items": [{"id": "telegram/default/1", "label": "Ann Lee @ann_l", "detail": {"qualifier": "Navide bot"}}]}
    assert change_gate_text.card_text(request, "zh-TW").split("\n")[-1] == (
        "允許後，對方可以透過這個機器人，對你綁定的分格下指令。")


#: A plugin card's warnings, and the line each one shows on both cards.
_PLUGIN_WARNINGS = {
    "revoked": ("plugin.install_file", {"capabilities": [], "path": "/w/x.vsix", "signature": "revoked"},
                {"zh-TW": "⚠️ 這個發布者的簽章已被撤銷，無法確認來源",
                 "en": "⚠️ This publisher's signature was revoked: where it comes from can't be confirmed"}),
    "unsigned": ("plugin.install_file", {"capabilities": [], "path": "/w/x.vsix", "signature": "none"},
                 {"zh-TW": "沒有簽章，無法確認是誰發布的", "en": "Not signed: who published it can't be confirmed"}),
    "unlisted": ("plugin.install", {"capabilities": [], "unlisted": True},
                 {"zh-TW": "拿不到這一版的權限清單", "en": "This version's permissions couldn't be listed"}),
    "unlisted rollback": ("plugin.rollback", {"capabilities": [], "unlisted": True},
                          {"zh-TW": "拿不到舊版的權限清單，無法比較差異",
                           "en": "The older version's permissions couldn't be listed, so they can't be compared"}),
    "widened": ("plugin.update", {"capabilities": [], "widened": True},
                {"zh-TW": "⚠️ 實際的權限比剛才多，這是完整清單",
                 "en": "⚠️ It asks for more than the last card listed. This is the full list"}),
}


@pytest.mark.parametrize("name", list(_PLUGIN_WARNINGS))
def test_the_window_card_warns_as_the_chat_card_does(name: str) -> None:
    kind, detail, said = _PLUGIN_WARNINGS[name]
    request = {"kind": kind, "summary": "s", "requester": {"pane_name": "lead"},
               "items": [{"id": "acme.todo", "label": "Todo 1.0.0", "detail": detail}]}
    for lang in LANGS:
        card = change_gate_text.window_card(request, lang)
        chat = change_gate_text.card_text(request, lang)
        assert said[lang] in [line.strip() for line in chat.split("\n")], (lang, chat)
        shown = [*card["lead"], *(line for item in card["items"] for line in item["lines"])]
        if said[lang] not in shown:
            # The first plugin warning moved out of the lead into the warning box.
            assert card["warning"] == {"tone": "danger", "text": said[lang].removeprefix("\u26a0\ufe0f").strip()}, card
            card = {**card, "lead": [said[lang], *card["lead"]]}
        assert _as_chat(card, kind) == chat


@pytest.mark.parametrize("name", list(_PLUGIN_WARNINGS))
def test_the_dialogs_warning_keys_name_what_the_card_warns_of(name: str) -> None:
    kind, detail, _ = _PLUGIN_WARNINGS[name]
    expected = {"revoked": ["revoked"], "unsigned": ["unsigned"], "unlisted": ["unlisted"],
                "unlisted rollback": ["unlisted"], "widened": ["widened"]}[name]
    assert change_gate_text.warning_keys(detail) == expected
    assert change_gate_text.warning_keys({"capabilities": [], "signature": "verified"}) == []
