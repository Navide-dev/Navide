"""The confirmation card each P3 change puts in front of the user (0.2.58,
change_gate_text.card_text), in Traditional Chinese and English: the change
in the user's words, the item by its name, the new value in a sentence. No
id, no raw JSON, and a name cannot break the card into extra lines."""

from __future__ import annotations

import asyncio
import os
from typing import Any

import pytest

from agent_team_backend import app, change_gate_text, server_link, share_links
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


def _card(gate: dict[str, Any], lang: str) -> str:
    card = change_gate_text.card_text(gate["seen"]["announced"][-1], lang)
    if os.environ.get("NAVIDE_DUMP_CARDS"):
        print(f"\n--- {lang}\n{card}")
    return card


def _check(card: str, lang: str, kind: str, *shown: str, hidden: tuple[str, ...] = ()) -> None:
    lines = card.split("\n")
    assert lines[0] == change_gate_text.s("card_title", lang, pane="lead"), card
    assert lines[1] == change_gate_text._ASK[change_gate_text._lang(lang)][kind], card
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
        assert len(card.split("\n")) == 4, card


async def test_share_purge(gate, titled_links) -> None:
    _pending(await tools.share_revoke_all(ctx=None), gate)
    for lang in LANGS:
        untitled = "未命名的分享連結" if lang == "zh-TW" else "Untitled share link"
        _check(_card(gate, lang), lang, "share.purge", "Release plan", untitled, hidden=(LINK_ID, "cd" * 16))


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
        _check(_card(gate, lang), lang, "account.reorder", order, hidden=(pid,))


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


@pytest.fixture
def plan_file(plugin, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    meta = {"name": FORGED, "reviewNotes": [{"id": "n1", "author": "ai", "text": "Check the numbers"}],
            "todos": [{"id": "t1", "content": "Ship it", "status": "pending"}]}
    monkeypatch.setattr(plan_tools, "_read_plan_sync", lambda workspace, rel: {"rel_path": rel, "meta": meta})


PLAN_CASES = [
    ("plan.pin", "plan_set_pinned", {"pinned": True}, ("釘選", "Pin")),
    ("plan.delete", "plan_delete", {}, ("", "")),
    ("plan.archive", "plan_set_archived", {"archived": False}, ("取消封存", "Unarchive")),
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
        _check(card, lang, kind, "• Release plan [Go ahead]", shown, hidden=("_1a2b3c", "n1", "t1", "\x07", "]("))
        assert len(card.split("\n")) == (4 if shown else 3), card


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


def test_a_schedule_changes_new_action_stays_on_the_card() -> None:
    from agent_team_backend import change_gate_text

    request = {"kind": "scheduler.update", "summary": "", "requester": {"pane_name": "lead"},
               "items": [{"id": "job-1", "label": "Nightly report",
                          "detail": {"action": {"kind": "send", "text": "rm the build folder"}, "enabled": True}}]}
    for lang in ("zh-TW", "en"):
        card = change_gate_text.card_text(request, lang)
        assert "rm the build folder" in card and "enabled" in card
