"""Guard off: what an agent changes is carried out unasked, recorded and told
to the user; three sorts are still asked. Guard on: nothing here applies."""

from __future__ import annotations

import asyncio
import plistlib
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import (
    agent_messaging,
    change_gate,
    change_gate_text,
    change_gate_ws,
    change_log,
    guard_off,
    host_consent,
    user_commands,
)
from agent_team_backend.db import Database
from agent_team_backend.guard import runtime, taint
from agent_team_backend.mcp_server import gated_system_tools

WS = "/tmp/ws"
PANE = {"kind": "pane", "pane_id": "p-1", "pane_name": "lead", "workspace": WS}
DM = {"channel": "telegram", "chat_id": "42", "lang": "zh-TW"}


def _known_kinds() -> set[str]:
    """Every kind the gate has words or a rule for."""
    tables: list[Any] = [change_gate_text._ASKS, change_gate_text._VERBS["en"], change_gate_text._AREA_VERBS]
    kinds = {k[0] if isinstance(k, tuple) else k for table in tables for k in table}
    kinds |= host_consent.KINDS | change_gate.DM_ONLY_KINDS | change_gate.BUTTON_ONLY_KINDS
    kinds |= change_gate.WINDOW_ONLY_KINDS | change_gate_text.IRREVERSIBLE_DELETES
    kinds |= set(change_gate.ALWAYS_ASK) | set(change_gate.NOTICE_FIRST)
    return {k for k in kinds if not change_gate.is_trust_kind(k)}


ALL = sorted(guard_off.ASKED | guard_off.DIRECT)


@pytest.fixture
def gate(tmp_path, monkeypatch):
    change_gate._reset_for_test()
    host_consent._reset_for_test()
    user_commands._reset_for_test()
    agent_messaging._reset_for_test()
    agent_messaging.register("p-1", "lead", WS, agent_key="claude")
    change_gate._set_audit_for_test(change_gate.ChangeAudit(Database(tmp_path / "navide.db")))
    world = SimpleNamespace(off=True, tainted=False, chat=dict(DM), announced=[], cards=[], told=[], window=[])

    async def is_off() -> bool:
        return world.off

    async def announce(req: dict) -> None:
        world.announced.append(req)

    async def card(ref: dict, req: dict) -> bool:
        world.cards.append(req)
        return True

    async def summary(ref: dict, text: str, items: list) -> None:
        world.told.append((ref, text))

    async def window(payload: dict) -> None:
        world.window.append(payload)

    async def user_chat(actor: dict, prefer: Any) -> dict | None:
        return world.chat

    monkeypatch.setattr(guard_off, "is_off", is_off)
    monkeypatch.setattr(taint, "is_tainted", lambda pane_id: world.tainted)
    change_gate.announce_request = announce
    change_gate.post_request_to_chat = card
    change_gate.post_summary_to_chat = summary
    change_gate.notify_window = window
    change_gate.find_user_chat = user_chat
    yield world
    change_gate._reset_for_test()
    host_consent._reset_for_test()
    change_gate._set_audit_for_test(None)
    user_commands._reset_for_test()
    agent_messaging._reset_for_test()


async def _change(kind: str, actor: dict | None = None, *, target: dict | None = None,
                  receipt: str = "") -> tuple[dict, list[str]]:
    applied: list[str] = []

    async def apply(items: list[dict]) -> list[dict]:
        applied.extend(i["id"] for i in items)
        return [{"id": i["id"], "ok": True} for i in items]

    out = await change_gate.run(actor or PANE, kind, "a change", [target or {"id": "x", "label": "X"}], WS,
                                receipt, apply)
    return out, applied


def test_every_kind_is_placed_on_one_side() -> None:
    assert not guard_off.ASKED & guard_off.DIRECT
    assert _known_kinds() - guard_off.ASKED - guard_off.DIRECT == set()
    assert guard_off.asks("something.new", [{"id": "x"}])


def test_what_cannot_be_undone_is_asked() -> None:
    # A system job is asked unless the record keeps all of it (KEPT); a deleted
    # plan goes to the Trash.
    back = {"execution.remove", "plan.delete"}
    assert change_gate_text.IRREVERSIBLE_DELETES - guard_off.ASKED <= back
    assert set(change_gate.ALWAYS_ASK) - guard_off.ASKED <= back
    assert change_gate.BUTTON_ONLY_KINDS <= guard_off.ASKED
    # The notice says so of each of them.
    assert guard_off.IRREVERSIBLE <= change_gate_text.CANNOT_UNDO
    # Each takes off a protection for longer than Guard stays off; the card of
    # a plugin's own confirmation asks about one action only.
    assert change_gate.WINDOW_ONLY_KINDS - guard_off.ASKED == {"plugin.action_confirm"}


@pytest.mark.parametrize("kind", ALL)
async def test_guard_on_asks_for_every_kind(gate, kind: str) -> None:
    gate.off = False
    out, applied = await _change(kind)
    assert (out["status"], applied) == ("pending_confirmation", [])


@pytest.mark.parametrize("kind", ALL)
async def test_guard_off(gate, kind: str) -> None:
    target = {"developer_key.register": {"id": "developer/key", "label_key": "developer_key_new"},
              **{kept: {"id": "x", "label": "x", "kept": True} for kept in guard_off.KEPT}}.get(kind)
    out, applied = await _change(kind, target=target)
    if kind in guard_off.ASKED:
        assert (out["status"], applied, len(gate.announced)) == ("pending_confirmation", [], 1)
        return
    assert (out["status"], len(applied), gate.announced, gate.cards) == ("executed", 1, [], [])
    row, = change_gate.audit().recent()
    assert (row["kind"], row["status"], row["instruction"]["why"]) == (kind, "executed", guard_off.WHY)
    await change_gate.flush_all_summaries()
    assert [ref for ref, _text in gate.told] == [DM]
    assert [p["guard_off"] for p in gate.window] == [True]


@pytest.mark.parametrize("key", ["guard.enabled", "guard.allow_prefixes", "guard.mask_enabled",
                                 "agent_message_log.retention_days"])
async def test_guards_own_settings_and_deleting_ones_are_asked(gate, key: str) -> None:
    out, applied = await _change("setting.set", target={"id": key, "label": key, "detail": {"setting": key}})
    assert (out["status"], applied) == ("pending_confirmation", [])


NOT_ALL_KEPT = "原來的內容沒有完整留下，不能復原。"
LAST_KEPT = "修改前的內容可以在「設定 → 記憶」還原，但只保留最近一版。"
TOLD = (NOT_ALL_KEPT, LAST_KEPT, "不能復原")


async def _noticed(gate, kind: str, before: Any) -> list[str | None]:
    async def apply(items: list[dict]) -> list[dict]:
        return [{"id": i["id"], "ok": True, "before": before, "after": {"enabled": False}} for i in items]

    out = await change_gate.run(PANE, kind, "a change", [{"id": "x", "label": "X"}], WS, "", apply)
    if out["status"] == "pending_confirmation":
        await change_gate.decide(out["request_id"], True)
    await change_gate.flush_all_summaries()
    return [item.get("undo") for payload in gate.window for item in payload["items"]]


async def test_the_windows_notice_can_take_back_what_the_record_can(gate) -> None:
    undo, = await _noticed(gate, "scheduler.disable", {"enabled": True})
    row, = change_gate.audit().recent()
    assert undo == row["id"]


@pytest.mark.parametrize(("kind", "before"), [
    ("scheduler.disable", None),  # nothing to go back to
    ("scheduler.remove", {"enabled": True}),  # has a notice of its own with a way back
    ("webhook.rotate", {"enabled": True}),  # cannot be undone
])
async def test_the_windows_notice_offers_no_undo_it_has_not(gate, kind: str, before: Any) -> None:
    assert await _noticed(gate, kind, before) == [None]


async def test_with_guard_on_the_windows_notice_is_as_it_was(gate) -> None:
    gate.off, gate.chat = False, None
    assert await _noticed(gate, "scheduler.disable", {"enabled": True}) == [None]


@pytest.mark.parametrize("kind", sorted(change_gate_text.CANNOT_UNDO))
async def test_with_guard_off_the_notice_says_what_cannot_be_undone(gate, kind: str) -> None:
    await _noticed(gate, kind, None)
    notice, = gate.window
    assert notice["cannot_undo"] is True
    assert "不能復原" in change_gate_ws.with_text(notice)["text"]["zh-TW"].split("\n")
    # One the user is asked about was answered on its card: the chat is told nothing more.
    asked = kind in guard_off.ASKED
    assert bool(gate.announced) is asked and [("不能復原" in text.split("\n")) for _, text in gate.told] == ([] if asked else [True])


@pytest.mark.parametrize(("action", "said"), [
    ({"kind": "message", "not_kept": True}, True), ({"kind": "message", "text": "go"}, False),
])
async def test_the_notice_says_so_of_a_schedule_whose_text_is_not_kept(gate, action: dict, said: bool) -> None:
    await _noticed(gate, "scheduler.update", {"enabled": True, "action": action})
    assert ("不能復原" in gate.told[0][1].split("\n")) is said


@pytest.mark.parametrize("kind", ["account.rename", "workspace.rename"])
@pytest.mark.parametrize(("name", "said"), [("tok" + "en: " + "a1B2" * 5, True), ("Work", False)])
async def test_the_notice_says_so_of_a_rename_whose_old_name_is_not_kept(gate, kind: str, name: str, said: bool) -> None:
    undo, = await _noticed(gate, kind, {"name": name})
    assert (undo is None) is said
    assert ("不能復原" in gate.told[0][1].split("\n")) is said


async def test_with_an_instruction_from_a_chat_its_notice_goes_there_alone_and_says_so(gate) -> None:
    rid = user_commands.issue("p-1", "telegram", "delete it", DM)
    out, applied = await _change("plan_note.delete", receipt=rid)
    assert (out["status"], applied) == ("pending_confirmation", [])  # asked all the same
    assert (await change_gate.decide(out["request_id"], True))["status"] == "completed"
    await change_gate.flush_all_summaries()
    (ref, text), = gate.told
    assert ref == DM and "不能復原" in text.split("\n") and gate.window == []


@pytest.mark.parametrize(("off", "kept"), [(True, False), (True, True), (False, False)])
@pytest.mark.parametrize("kind", sorted(guard_off.KEPT))
async def test_the_notice_says_so_of_what_was_written_over_and_is_not_kept(gate, kind: str, off: bool, kept: bool) -> None:
    gate.off = False  # so one that is kept has a card too
    memory = kind == "memory.update"
    out, applied = await _change(kind, target={"id": "x", "label": "X", "kept": kept, "last_kept": memory})
    assert (out["status"], applied) == ("pending_confirmation", [])
    gate.off = off
    assert (await change_gate.decide(out["request_id"], True))["status"] == "completed"
    await change_gate.flush_all_summaries()
    notice, = gate.window
    lines = change_gate_ws.with_text(notice)["text"]["zh-TW"].split("\n")
    said = LAST_KEPT if memory else "不能復原" if kind in guard_off.KEPT_OR_ASKED else NOT_ALL_KEPT
    assert [line for line in lines if line in TOLD] == ([said] if off and not kept else [])


async def test_the_notice_says_so_of_nothing_else(gate) -> None:
    await _noticed(gate, "scheduler.disable", {"enabled": True})
    assert "不能復原" not in gate.told[0][1]


@pytest.mark.parametrize("kind", ["plan_note.delete", "webhook.rotate"])
async def test_with_guard_on_the_notice_of_it_is_as_it_was(gate, kind: str) -> None:
    gate.off = False
    await _noticed(gate, kind, None)
    assert "不能復原" not in "\n".join([*(text for _, text in gate.told), *map(str, gate.window)])


def _records_nothing_first(monkeypatch) -> None:
    """The record cannot take what is there before a change; it takes the rest."""
    add = change_gate.ChangeAudit.add

    def full(self: Any, **row: Any) -> Any:
        if row["before"] is not None:
            raise OSError("disk full")
        return add(self, **row)

    monkeypatch.setattr(change_gate.ChangeAudit, "add", full)


async def test_one_nobody_was_asked_about_is_not_made_with_nothing_recorded_first(gate, monkeypatch) -> None:
    wrote: list[Any] = []
    _records_nothing_first(monkeypatch)

    async def apply(items: list[dict]) -> list[dict]:
        await change_gate.record_first({"x": {"text": "old"}})
        wrote.append(items)
        return [{"id": "x", "ok": True}]

    with pytest.raises(RuntimeError, match="could not be recorded first"):
        await change_gate.run(PANE, "memory.update", "a change", [{"id": "x", "label": "X"}], WS, "", apply)
    assert (wrote, gate.announced, gate.cards) == ([], [], [])


@pytest.mark.parametrize("off", [True, False])
async def test_one_the_user_agreed_to_is_made_with_nothing_recorded_first(gate, monkeypatch, off: bool) -> None:
    gate.off, wrote = off, []
    _records_nothing_first(monkeypatch)

    async def apply(items: list[dict]) -> list[dict]:
        await change_gate.record_first({"x": {"text": "old"}})
        wrote.append(items)
        return [{"id": "x", "ok": True, "after": {"size": 1}}]

    # A deletion the record cannot put back is asked with Guard off too.
    out = await change_gate.run(PANE, "execution.remove", "a change", [{"id": "x", "label": "X"}], WS, "", apply)
    assert out["status"] == "pending_confirmation" and wrote == []
    await change_gate.decide(out["request_id"], True)
    row, = change_gate.audit().recent()
    assert len(wrote) == 1 and (row["status"], row["before"], row["after"]) == ("confirmed", None, {"size": 1})


async def test_taking_a_member_off_a_publisher_is_asked(gate) -> None:
    out, applied = await _change("developer_member.remove")
    assert (out["status"], applied, len(gate.announced)) == ("pending_confirmation", [], 1)
    assert change_gate.audit().recent() == []


#: Written over at once, whether or not what was there can be put back.
WRITTEN_OVER = sorted(guard_off.KEPT - guard_off.KEPT_OR_ASKED)


def _listed(row: dict) -> dict:
    return change_log._shown({**row, "source": change_log.GATE}, "zh-TW")


@pytest.mark.parametrize(("key", "said"), [("developer_key_replace", True), ("developer_key_new", False)])
async def test_a_key_that_takes_anothers_place_is_registered_at_once_and_told(gate, key: str, said: bool) -> None:
    out, applied = await _change("developer_key.register", target={"id": "developer/key", "label_key": key})
    assert (out["status"], applied, gate.announced, gate.cards) == ("executed", ["developer/key"], [], [])
    await change_gate.flush_all_summaries()
    (_, text), = gate.told
    assert "lead" in text and ("不能復原" in text.split("\n")) is said


def test_what_is_written_over_is_these_kinds() -> None:
    # A deletion that cannot be put back stays asked.
    assert guard_off.KEPT_OR_ASKED == {"execution.remove", "plugin_pack.remove"}
    assert WRITTEN_OVER == ["mcp_server.command", "mcp_server.update", "memory.update", "plan_note.edit",
                            "plan_todo.edit", "share.import", "share.import_command", "skill.update"]


@pytest.mark.parametrize("kind", WRITTEN_OVER)
async def test_what_the_record_cannot_put_back_is_written_over_at_once_and_told(gate, kind: str) -> None:
    lost = kind != "memory.update"
    out, applied = await _change(kind, target={"id": "x", "label": "X", "kept": False, "last_kept": not lost})
    assert (out["status"], applied, gate.announced, gate.cards) == ("executed", ["x"], [], [])
    row, = change_gate.audit().recent()
    assert row["before"] == ({"not_kept": True} if lost else None)
    shown = _listed(row)
    assert (shown["undo"], shown.get("cannot_undo")) == ("no", "不能復原" if lost else None)
    await change_gate.flush_all_summaries()
    (_, text), = gate.told
    assert "lead" in text and [line for line in text.split("\n") if line in TOLD] == [NOT_ALL_KEPT if lost else LAST_KEPT]
    assert [item.get("undo") for item in gate.window[0]["items"]] == [None]


@pytest.mark.parametrize("kind", WRITTEN_OVER)
async def test_with_guard_on_it_is_asked_and_recorded_as_before(gate, kind: str) -> None:
    gate.off = False
    out, applied = await _change(kind, target={"id": "x", "label": "X", "kept": False})
    assert (out["status"], applied) == ("pending_confirmation", [])
    await change_gate.decide(out["request_id"], True)
    row, = change_gate.audit().recent()
    assert row["before"] is None and "cannot_undo" not in _listed(row)


async def test_a_memory_whose_last_version_cannot_be_put_back_says_so(gate) -> None:
    await _change("memory.update", target={"id": "x", "label": "X", "kept": False, "last_kept": False})
    await change_gate.flush_all_summaries()
    assert [line for line in gate.told[0][1].split("\n") if line in TOLD] == ["不能復原"]
    assert _listed(change_gate.audit().recent()[0])["cannot_undo"] == "不能復原"


async def test_an_import_says_which_of_the_two_it_is_or_both(gate) -> None:
    memory = {"id": "memory/.claude/CLAUDE.md", "label": "X", "kept": False, "last_kept": True}

    async def apply(items: list[dict]) -> list[dict]:
        await change_gate.record_first({i["id"]: {"not_kept": True} for i in items})
        return [{"id": i["id"], "ok": True} for i in items]

    for targets, said in (([memory], [LAST_KEPT]),
                          ([memory, {"id": "prompts/p", "label": "P", "kept": False}], [NOT_ALL_KEPT, LAST_KEPT])):
        gate.told.clear()
        await change_gate.run(PANE, "share.import", "an import", targets, WS, "", apply)
        await change_gate.flush_all_summaries()
        assert [line for line in gate.told[0][1].split("\n") if line in TOLD] == said
    rows = {row["target_id"]: "cannot_undo" in _listed(row) for row in change_gate.audit().recent()}
    assert rows == {"memory/.claude/CLAUDE.md": False, "prompts/p": True}


@pytest.mark.parametrize("key", ["not_all_kept", "last_kept"])
def test_what_is_said_of_it_is_there_in_every_language(key: str) -> None:
    words = [change_gate_text.s(key, lang) for lang in change_gate_text.LOCALES]
    assert len(words) == len(set(words)) == 11 and all(words)
    menu = {"zh-TW": "設定 → 記憶", "en-US": "Settings → Memory"}
    assert key != "last_kept" or all(name in change_gate_text.s(key, lang) for lang, name in menu.items())
    assert key != "last_kept" or all("→" in word for word in words)


@pytest.mark.parametrize("kind", sorted(guard_off.KEPT_OR_ASKED))
async def test_a_deletion_the_record_cannot_put_back_is_asked(gate, kind: str) -> None:
    for target in ({"id": "x", "label": "X"}, {"id": "x", "label": "X", "kept": False}):
        out, applied = await _change(kind, target=target)
        assert (out["status"], applied) == ("pending_confirmation", [])
    assert guard_off.asks(kind, []) and kind in guard_off.DIRECT
    # One that cannot be put back asks for all of them, on one card.
    assert guard_off.asks(kind, [{"id": "x", "kept": True}, {"id": "y", "kept": False}])


def test_a_group_chat_takes_its_messages_with_it() -> None:
    assert guard_off.asks("group_chat.delete", [{"id": "g"}])


def test_only_what_is_short_and_holds_no_secret_may_be_kept() -> None:
    assert guard_off.may_keep("a note", "")
    assert not guard_off.may_keep("x" * (guard_off.KEEP_MAX + 1))
    for name in ("Authoriz" + "ation: Bearer ", "DB_PASS" + "WORD=", "pass" + "word: ", "TOK" + "EN=", "--tok" + "en "):
        assert not guard_off.may_keep("Sign in with\n" + name + "a1B2" * 10), name
    for said in ("密碼：", "测试密码: ", "密碼（後台）：", "**密碼**：", "| 密碼 | ", "密碼是 ", "パスワード：", "비밀번호: ",
                 "Passwort: ", "Mot de passe : ", "Contraseña: ", "Senha: ", "Пароль: ", "Mật khẩu: ",
                 "private" + "_key=", "pass" + "phrase: ", "DB" + "_PASS=", "金鑰：", "权杖(测试): ", "密钥=", "令牌：",
                 "トークン：", "APIキー: ", "토큰: ", "API 키: ", "API-Schlüssel: ", "Jeton : ", "Clé API : ", "Clave: ",
                 "Chave de API: ", "Токен: ", "Секретный ключ: ", "Mã thông báo: ", "Khóa API: ",
                 "API" + " key: ", "Secret" + " key: ", "Access" + " key: ", "**Pass" + "word**: ", "| pass" + "word | ",
                 "pass" + "word is ", "To" + "ken = "):
        assert not guard_off.may_keep("登入測試站\n" + said + "abc" + "123"), said
    for said in ("改密碼之前先問我", "密碼是使用者自己輸入的", "パスワードを変更する前に確認", "Never print a password", "密碼：\n",
                 "Ключ к успеху: порядок", "Der Schlüssel: Geduld", "La clé : la patience"):
        assert guard_off.may_keep(said), said
    assert not guard_off.may_keep("a note", "pass" + "word: hunter" + "22")


@pytest.mark.parametrize("run", [" ", "\t", "`", " *", "(", "| ", "密碼", "密碼 ", "grant", "a-"])
def test_long_runs_are_judged_at_once(run: str) -> None:
    """As long as the record keeps: a rule that takes the square of it would
    hold the backend for minutes, and this test with it."""
    from agent_team_backend.mcp_server import gated_system_tools

    text = "密碼" + run * ((guard_off.KEEP_MAX - 10) // len(run))
    guard_off._SECRET_SAID.search(text)
    guard_off._PLUGIN_SAYS.search(text)
    for rule in ("_MAY_BE_SECRET", "_RANDOM", "_PATH", "_PLIST_TEXT"):
        getattr(gated_system_tools, rule).search(text)


@pytest.mark.parametrize(("words", "asked"), [
    ("Delete 3 records", True), ("Empty the list permanently", True), ("Turn Guard off", True),
    ("Invite a new member", True), ("Pair the device", True), ("刪除 3 筆紀錄", True), ("邀請新成員", True),
    ("Clear all history", True), ("Empty the list", True), ("Reset everything", True), ("Discard my draft", True),
    ("關閉Guard", True), ("Show a clearer chart", False), ("Safeguard notes", False),
    ("Запись будет удалена", True), ("Send the weekly report", False), ("寄出週報", False), ("Compare two files", False),
    ("重設資料庫", True), ("重置所有設定", True), ("捨棄草稿", True), ("丢弃更改", True), ("データベースをリセット", True),
    ("一覧をクリア", True), ("下書きを破棄", True), ("목록 지우기", True), ("설정 초기화", True), ("Liste leeren", True),
    ("Alles wird zurückgesetzt", True), ("Die Liste wird geleert", True), ("Änderungen werden verworfen", True),
    ("Le dossier sera vidé", True), ("Se limpiará la lista", True),
    ("Einstellungen zurücksetzen", True), ("Vider la liste", True), ("Réinitialiser tout", True), ("Vaciar la lista", True),
    ("Restablecer todo", True), ("Limpar a lista", True), ("Redefinir tudo", True), ("Сбросить настройки", True),
    ("Đặt lại tất cả", True), ("Open the provider page", False), ("Compartir el informe", False),
])
async def test_a_plugins_own_words_decide_its_confirmation(gate, words: str, asked: bool) -> None:
    for target in ({"label": words}, {"label": "Go on", "detail": {"text_lines": ["First", words]}}):
        out, _applied = await _change("plugin.action_confirm", {**PANE, "kind": "plugin"}, target={"id": "1", **target})
        assert (out["status"] == "pending_confirmation") is asked


@pytest.mark.parametrize("risk", ["high", "low"])
async def test_the_notice_says_a_plugin_called_it_high_risk(gate, risk: str) -> None:
    await _change("plugin.action_confirm", {**PANE, "kind": "plugin"},
                  target={"id": "1", "label": "Send the report", "detail": {"risk": risk}})
    await change_gate.flush_all_summaries()
    assert (change_gate_text.s("plugin_high_risk", "zh-TW") in gate.told[0][1]) is (risk == "high")


@pytest.mark.parametrize(("line", "kept"), [
    ("0 3 * * * /usr/local/bin/backup --all", True),
    ("0 3 * * * PATH=/usr/bin backup", True),
    ("0 3 * * * SOME_NAME=abc backup", False),
    ("0 3 * * * curl https://example.com/ping --user someone", False),
    ("0 3 * * * sync --password-file /tmp/x", False),
    ("0 3 * * * fetch -pabc", False),
    ("@daily cd /srv/app && ./run.sh -v > /dev/null 2>&1", True),
    ("# [NAVIDE-DISABLED] 0 3 * * * /usr/local/bin/backup", True),
    ("0 3 * * * notify https://hooks.example.com/services/T0/B0", False),
    ("0 3 * * * tool --auth=abc", False), ("0 3 * * * tool --key=12", False), ("0 3 * * * tool --pw=12", False),
    ("0 3 * * * cache-cli -a 1234", False), ("0 3 * * * tool -k abc", False),
    ("0 3 * * * tool just-a-word", False), ("0 3 * * * tool /srv/" + "a1b2c3d4" * 4, False),
    ("0 3 * * * tool 'two words'", False), ("0 3 * * * tool $(cat x)", False),
])
def test_a_crontab_line_that_may_hold_a_secret_is_not_kept(line: str, kept: bool) -> None:
    assert gated_system_tools._kept_content("crontab", line, {}) == (line if kept else "")


@pytest.mark.parametrize(("env", "kept"), [({"PATH": "/usr/bin"}, True), ({"SOME_NAME": "abc"}, False)])
def test_a_launch_agent_is_kept_whole_or_not_at_all(tmp_path, env: dict, kept: bool) -> None:
    job = {"Label": "com.example.x", "ProgramArguments": ["/bin/ls", "-a", "/tmp"], "EnvironmentVariables": env}
    path = tmp_path / "x.plist"
    path.write_bytes(plistlib.dumps(job))
    content = gated_system_tools._kept_content("launchagent", "com.example.x", {"location": str(path)})
    assert (plistlib.loads(content.encode()) == job) if kept else content == ""
    assert gated_system_tools._kept_content("launchagent", "x", {"location": str(tmp_path / "gone")}) == ""


@pytest.mark.parametrize("args", [
    ["cache-cli", "-a", "1234"], ["tool", "--key=12"], ["tool", "a-word"], ["sh", "-c", "tool a-word"],
    ["curl", "-u", "name:value"], ["curl", "-H", "X-Thing: value"], ["db", "-pvalue"], ["sh", "-c", "NAME=value run"],
])
def test_each_argument_of_a_launch_agent_is_looked_at(tmp_path, args: list[str]) -> None:
    path = tmp_path / "x.plist"
    path.write_bytes(plistlib.dumps({"Label": "com.example.x", "ProgramArguments": args}))
    assert gated_system_tools._kept_content("launchagent", "com.example.x", {"location": str(path)}) == ""


async def test_what_the_record_keeps_of_a_job_is_not_answered(gate) -> None:
    async def apply(items: list[dict]) -> list[dict]:
        return [{"id": i["id"], "ok": True, "before": {"content": "the whole job"}} for i in items]

    out = await change_gate.run(PANE, "execution.remove", "a change", [{"id": "x", "label": "X", "kept": True}],
                                WS, "", apply)
    assert out["status"] == "executed" and "the whole job" not in str(out)
    assert change_gate.audit().recent()[0]["before"] == {"content": "the whole job"}


async def test_one_guard_setting_among_others_asks_for_all(gate) -> None:
    assert guard_off.asks("setting.set", [{"id": "agentTeam.yolo"}, {"id": "guard.enabled"}])
    assert not guard_off.asks("setting.set", [{"id": "agentTeam.yolo"}])


@pytest.mark.parametrize("kind", ["channel", "chat", "remote", "navide", ""])
async def test_a_chats_or_another_machines_change_is_asked(gate, kind: str) -> None:
    out, applied = await _change("scheduler.remove", {**PANE, "kind": kind})
    assert (out["status"], applied) == ("pending_confirmation", [])


async def test_an_outside_programs_change_is_recorded_by_its_name(gate) -> None:
    ctx = SimpleNamespace(session=SimpleNamespace(client_params=SimpleNamespace(
        clientInfo=SimpleNamespace(name="my-script\n"))))
    guard_off.note_client(ctx)
    out, applied = await _change("scheduler.update", {"kind": "external"})
    assert (out["status"], applied) == ("executed", ["x"])
    row, = change_gate.audit().recent()
    assert (row["actor"]["kind"], row["actor"]["client_name"]) == ("external", "my-script")
    assert "pane_name" not in row["actor"]
    await change_gate.flush_all_summaries()
    assert f"{change_gate_text._NAMES['zh-TW']['outside']}: my-script" in gate.told[0][1]
    out, applied = await _change("plugin.purge", {"kind": "external"})
    assert (out["status"], applied) == ("pending_confirmation", [])
    request = SimpleNamespace(headers={"user-agent": "my-tool/1.2 (mac)"})
    guard_off.note_client(SimpleNamespace(request_context=SimpleNamespace(request=request)))
    assert guard_off.named({"kind": "external"})["client_name"] == "my-tool/1.2"
    guard_off.note_client(SimpleNamespace(request_context=SimpleNamespace(request=None)))
    assert guard_off.named({"kind": "external"}) == {"kind": "external"}


@pytest.mark.parametrize("off", [True, False])
async def test_a_chat_never_lifts_a_plugins_network_limit(gate, off: bool) -> None:
    gate.off = off
    rid = user_commands.issue("p-1", "telegram", "let it", DM)
    out, applied = await _change("plugin.network_off", receipt=rid)
    assert (out["ok"], applied) == (False, [])


async def test_what_is_the_users_alone_stays_refused(gate) -> None:
    out, applied = await _change("credential.read")
    assert (out["ok"], applied) == (False, [])


async def test_the_notice_says_when_the_pane_read_outside_content(gate) -> None:
    line = change_gate_text.s("read_outside", "zh-TW")
    await _change("plan.approve")
    await change_gate.flush_all_summaries()
    gate.tainted = True
    await _change("plan.approve")
    await change_gate.flush_all_summaries()
    assert [line in text for _ref, text in gate.told] == [False, True]


async def test_an_asked_kind_is_asked_whatever_the_pane_read(gate) -> None:
    gate.tainted = True
    out, applied = await _change("plugin.purge")
    assert (out["status"], applied) == ("pending_confirmation", [])


async def test_with_no_chat_the_window_alone_is_told(gate) -> None:
    gate.chat = None
    await _change("scheduler.remove")
    await change_gate.flush_all_summaries()
    assert (gate.told, len(gate.window)) == ([], 1)


async def test_an_instruction_is_recorded_as_the_users(gate) -> None:
    rid = user_commands.issue("p-1", "telegram", "remove it", DM)
    await _change("scheduler.remove", receipt=rid)
    row, = change_gate.audit().recent()
    assert row["instruction"]["source"] == "telegram"


async def test_a_card_already_waiting_is_not_let_through(gate) -> None:
    gate.off = False
    out, applied = await _change("scheduler.remove")
    gate.off = True
    await _change("scheduler.update")
    assert change_gate.requests.get(out["request_id"]).status == "pending"
    assert applied == []


@pytest.mark.parametrize("kind", ["plugin.workspace_write", "plugin.web_credential_use_high"])
async def test_the_host_hears_allow_without_a_card(gate, kind: str) -> None:
    ask = {"kind": kind, "plugin": {"id": "a.b", "name": "B"}, "workspace": WS,
           "items": [{"id": "1", "label": "file"}]}
    answers: list[tuple[str, str]] = []

    async def tell(request_id: str, answer: str) -> None:
        answers.append((request_id, answer))

    out = await host_consent.ask(ask)
    host_consent.watch(out["request_id"], tell)
    await asyncio.wait_for(host_consent._watchers[out["request_id"]], 2)
    assert answers == [(out["request_id"], "allow")] and gate.announced == []


@pytest.mark.parametrize(("kind", "off"), [
    ("plugin.web_credential_enter", True), ("plugin.web_credential_enter", False), ("plugin.web_credential_use_high", False)])
async def test_the_host_waits_for_the_users_answer(gate, kind: str, off: bool) -> None:
    gate.off = off
    asked = await host_consent.ask({"kind": kind, "plugin": {"id": "a.b", "name": "B"}, "workspace": WS,
                                    "items": [{"id": "1", "label": "site"}]})
    assert change_gate.requests.get(asked["request_id"]).status == "pending"


@pytest.mark.parametrize("kind", sorted(host_consent.FILLS))
@pytest.mark.parametrize("off", [True, False])
@pytest.mark.parametrize("filled", [True, False])
async def test_a_sign_in_is_told_and_recorded_only_once_it_is_filled_in(gate, kind: str, off: bool, filled: bool) -> None:
    gate.off = off
    ask = {"kind": kind, "plugin": {"id": "a.b", "name": "B"}, "workspace": WS, "items": [{"id": "1", "label": "site"}]}
    rid = (await host_consent.ask(ask))["request_id"]
    if not off:
        assert (await change_gate.decide(rid, True, decided_by="desktop"))["status"] == "completed"
    await change_gate.flush_all_summaries()
    assert (gate.told, gate.window, change_gate.audit().recent()) == ([], [], [])
    if filled:  # else the user called the check off, or the page took nothing: the Host says nothing
        assert await host_consent.ask({**ask, "filled": rid}) == {"filled": True}
    await change_gate.flush_all_summaries()
    assert (len(gate.window), len(gate.told)) == (int(filled), int(filled and off))
    assert [r["status"] for r in change_gate.audit().recent()] == (["executed" if off else "confirmed"] if filled else [])


@pytest.mark.parametrize("kind", sorted(host_consent.FILLS))
@pytest.mark.parametrize("off", [True, False])
async def test_a_sign_in_cut_off_half_typed_is_recorded_as_that_and_not_told(gate, kind: str, off: bool) -> None:
    gate.off = off
    ask = {"kind": kind, "plugin": {"id": "a.b", "name": "B"}, "workspace": WS,
           "items": [{"id": "h-1", "label": "https://example.com", "lines": ["ne***@example.com"]}]}
    rid = (await host_consent.ask(ask))["request_id"]
    if not off:
        await change_gate.decide(rid, True, decided_by="desktop")
    await host_consent.ask({**ask, "filled": rid, "broke_off": True})
    await change_gate.flush_all_summaries()
    assert (gate.told, gate.window) == ([], [])
    row, = change_gate.audit().recent()
    assert (row["status"], row["target_id"], row["label"], row["before"], row["after"]) == (
        "failed", "h-1", "https://example.com", None, {"error": change_gate.BROKE_OFF})
    assert "example.com" not in str({k: v for k, v in row.items() if k != "label"})  # whose sign-in is not in it


async def test_a_fill_nobody_allowed_is_not_told(gate, caplog) -> None:
    await host_consent.ask({"kind": "plugin.web_credential_use", "plugin": {"id": "a.b", "name": "B"}, "workspace": WS,
                            "items": [{"id": "1", "label": "site", "lines": ["ne***@example.com"]}],
                            "filled": "no-such-request"})
    await change_gate.flush_all_summaries()
    assert (gate.window, change_gate.audit().recent()) == ([], [])
    assert "not recorded" in caplog.text and "example.com" not in caplog.text


@pytest.mark.parametrize(("cached", "stored", "off"), [
    (False, True, True), (True, False, False), (None, False, True), (None, True, False), (None, OSError(), False),
])
async def test_an_unreadable_switch_counts_as_on(monkeypatch, cached: Any, stored: Any, off: bool) -> None:
    def master_enabled() -> bool:
        if isinstance(stored, Exception):
            raise stored
        return stored

    monkeypatch.setattr(runtime, "master_cached", lambda: cached)
    monkeypatch.setattr(runtime, "store", lambda: SimpleNamespace(master_enabled=master_enabled))
    assert await guard_off.is_off() is off
