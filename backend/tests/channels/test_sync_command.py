"""/sync: in the user's direct chat, the synced items waiting for their yes, in one
message edited in place (sync_menu): the list, an item's whole text, "Apply all"
asked once more. A button stands for the version it was shown at."""

from __future__ import annotations

from typing import Any

import pytest

from agent_team_backend import sync_approval_cards
from agent_team_backend.channels import sync_menu

from .test_manager import Env, env, fast_timers  # noqa: F401 — fixtures shared with the manager suite

ZH = sync_menu.STRINGS["zh-TW"]


class Holds:
    """What waits, as sync_approval_cards tells the menu."""

    def __init__(self) -> None:
        self.rows = [
            {"scope": "mcp", "item_id": "i:runner", "digest": "d1", "device": "Studio Mac", "name": "runner"},
            {"scope": "skills", "item_id": "deploy", "digest": "d2", "device": "", "name": "deploy"},
        ]
        self.decided: list[tuple[str, str, str, bool]] = []
        self.answer = "applied"
        self.attach: tuple[str, str] | None = None

    def waiting(self, lang: str = "") -> list[dict[str, str]]:
        return [dict(r) for r in self.rows]

    def detail_text(self, scope: str, item_id: str, digest: str, chat_ref: Any, lang: str = "") -> Any:
        row = next((r for r in self.rows if (r["scope"], r["item_id"], r["digest"]) == (scope, item_id, digest)), None)
        if row is None:
            return None
        return f"{row['name']} @ {digest}\n指令：/usr/local/bin/{row['name']}\n環境變數（只列名稱）：API_TOKEN", self.attach

    async def decide(self, scope: str, item_id: str, digest: str, approve: bool) -> str:
        self.decided.append((scope, item_id, digest, approve))
        if not any((r["scope"], r["item_id"], r["digest"]) == (scope, item_id, digest) for r in self.rows):
            return "moved_on"
        if self.answer in ("applied", "deferred", "rejected") or not approve:
            self.rows = [r for r in self.rows if (r["scope"], r["item_id"]) != (scope, item_id)]
            return self.answer if approve else "rejected"
        return self.answer


@pytest.fixture
def holds(monkeypatch) -> Holds:
    h = Holds()
    monkeypatch.setattr(sync_approval_cards, "waiting", h.waiting)
    monkeypatch.setattr(sync_approval_cards, "detail_text", h.detail_text)
    monkeypatch.setattr(sync_approval_cards, "decide", h.decide)
    return h


async def _dm(env: Env, text: str = "", callback: str = "") -> None:
    await env.inbound(text, chat="7", thread="", direct=True, callback=callback)


def _shown(env: Env) -> tuple[str, list]:
    """The /sync message as it reads now (the last send or edit)."""
    if env.tg.menu_edits:
        _, text, rows = env.tg.menu_edits[-1]
        return text, rows
    _, text, rows = env.tg.menus[-1]
    return text, rows


def _press(rows: list, label: str) -> str:
    return next(data for row in rows for text, data in row if label in text)


async def test_sync_lists_every_waiting_item_in_one_message(env: Env, holds: Holds) -> None:
    await _dm(env, "/sync")
    assert len(env.tg.menus) == 1
    text, rows = _shown(env)
    assert text.splitlines() == [ZH["title"].format(n=2), "1. Studio Mac · MCP · runner", "2. 另一台裝置 · 技能 · deploy"]
    assert [[label for label, _ in row] for row in rows] == [["1. runner"], ["2. deploy"], [ZH["all_go"], ZH["all_no"]]]
    assert env.fake.delivered == []  # not sent to the pane


async def test_sync_with_nothing_waiting_says_so(env: Env, holds: Holds) -> None:
    holds.rows = []
    await _dm(env, "/sync")
    text, rows = _shown(env)
    assert text == ZH["none"] and rows == []


async def test_an_item_opens_in_place_and_applying_it_returns_to_the_list(env: Env, holds: Holds) -> None:
    await _dm(env, "/sync")
    await _dm(env, callback=_press(_shown(env)[1], "runner"))
    text, rows = _shown(env)
    assert text.startswith("runner @ d1") and "API_TOKEN" in text
    assert [[label for label, _ in row] for row in rows] == [[ZH["go"], ZH["no"]], [ZH["back"]]]
    assert len(env.tg.menus) == 1  # the same message, edited
    await _dm(env, callback=_press(rows, ZH["go"]))
    assert holds.decided == [("mcp", "i:runner", "d1", True)]
    text, rows = _shown(env)
    assert text.splitlines() == [ZH["applied"].format(name="runner"), ZH["title"].format(n=1),
                                 "1. 另一台裝置 · 技能 · deploy"]
    await _dm(env, callback=_press(rows, "deploy"))
    await _dm(env, callback=_press(_shown(env)[1], ZH["no"]))
    text, rows = _shown(env)
    assert text.splitlines() == [ZH["rejected"].format(name="deploy"), ZH["none"]] and rows == []


async def test_back_returns_to_the_list(env: Env, holds: Holds) -> None:
    await _dm(env, "/sync")
    await _dm(env, callback=_press(_shown(env)[1], "runner"))
    await _dm(env, callback=_press(_shown(env)[1], ZH["back"]))
    assert _shown(env)[0].splitlines()[0] == ZH["title"].format(n=2)
    assert holds.decided == []


async def test_apply_all_asks_first_naming_each_item(env: Env, holds: Holds) -> None:
    await _dm(env, "/sync")
    await _dm(env, callback=_press(_shown(env)[1], ZH["all_go"]))
    assert holds.decided == []
    text, rows = _shown(env)
    assert text.splitlines() == [ZH["confirm_all"].format(n=2), "1. Studio Mac · MCP · runner",
                                 "2. 另一台裝置 · 技能 · deploy"]
    await _dm(env, callback=_press(rows, ZH["confirm_go"]))
    assert holds.decided == [("mcp", "i:runner", "d1", True), ("skills", "deploy", "d2", True)]
    assert _shown(env)[0].splitlines()[-1] == ZH["none"]


async def test_skip_all_turns_every_item_down(env: Env, holds: Holds) -> None:
    await _dm(env, "/sync")
    await _dm(env, callback=_press(_shown(env)[1], ZH["all_no"]))
    assert [d[3] for d in holds.decided] == [False, False]
    assert _shown(env)[0].splitlines()[-1] == ZH["none"]


async def test_a_newer_version_refreshes_the_list_and_the_old_button_does_nothing(env: Env, holds: Holds) -> None:
    await _dm(env, "/sync")
    old = _press(_shown(env)[1], "runner")
    holds.rows[0]["digest"] = "d1b"                      # a newer version arrived
    await env.m._sync_refresh()
    text, rows = _shown(env)
    assert text.splitlines()[0] == ZH["stale"]
    await _dm(env, callback=old)                         # its token died with the render
    assert env.tg.texts()[-1] == ZH["expired"]
    await _dm(env, callback=_press(rows, "runner"))
    assert _shown(env)[0].startswith("runner @ d1b")


async def test_a_version_gone_since_the_render_is_refused(env: Env, holds: Holds) -> None:
    await _dm(env, "/sync")
    rows = _shown(env)[1]
    holds.rows[0]["digest"] = "d1b"                      # changed, before any refresh
    await _dm(env, callback=_press(rows, "runner"))
    text, _ = _shown(env)
    assert text.splitlines()[0] == ZH["stale"] and holds.decided == []


async def test_a_refused_apply_says_why_and_keeps_it_listed(env: Env, holds: Holds) -> None:
    holds.answer = "offline"
    await _dm(env, "/sync")
    await _dm(env, callback=_press(_shown(env)[1], "runner"))
    await _dm(env, callback=_press(_shown(env)[1], ZH["go"]))
    text, _ = _shown(env)
    assert text.splitlines()[:2] == [ZH["offline"].format(name="runner"), ZH["title"].format(n=2)]


async def test_a_long_text_follows_as_a_file_once(env: Env, holds: Holds, monkeypatch) -> None:
    sent: list[tuple[str, str]] = []

    async def post_text_file(chat_ref: dict[str, Any], text: str, name: str) -> bool:
        sent.append((chat_ref["chat_id"], name))
        return True

    monkeypatch.setattr(env.m, "post_text_file", post_text_file)
    holds.attach = ("whole SKILL.md", "SKILL.md.txt")
    await _dm(env, "/sync")
    await _dm(env, callback=_press(_shown(env)[1], "deploy"))
    await _dm(env, callback=_press(_shown(env)[1], ZH["back"]))
    await _dm(env, callback=_press(_shown(env)[1], "deploy"))
    assert sent == [("7", "SKILL.md.txt")]


async def test_only_the_one_who_opened_it_can_press(env: Env, holds: Holds) -> None:
    await _dm(env, "/sync")
    await env.inbound("", sender="8", chat="7", thread="", direct=True, callback=_press(_shown(env)[1], "runner"))
    assert holds.decided == [] and len(env.tg.menu_edits) == 0


async def test_sync_in_a_group_lists_nothing(env: Env, holds: Holds) -> None:
    await env.inbound("/sync")
    assert env.tg.menus == []


async def test_pending_does_not_list_synced_items(env: Env, holds: Holds) -> None:
    await _dm(env, "/pending")
    assert env.tg.menus == []


def test_sync_command_parsing() -> None:
    assert sync_menu.is_command("/sync")
    assert sync_menu.is_command("/SYNC")
    assert sync_menu.is_command("/sync@navide_bot", "@navide_bot")
    assert sync_menu.is_command("@navide_bot /sync", "@navide_bot")
    assert not sync_menu.is_command("/sync@other_bot", "@navide_bot")
    assert not sync_menu.is_command("/sync now")
    assert not sync_menu.is_command("sync")
    assert not sync_menu.is_command("/pending")


def test_every_language_words_every_line() -> None:
    keys = set(ZH)
    for lang, table in sync_menu.STRINGS.items():
        assert set(table) == keys, lang
        if lang != "zh-TW":
            assert table["title"] != ZH["title"] and table["none"] != ZH["none"], lang
