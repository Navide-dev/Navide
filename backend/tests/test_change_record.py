"""One rule for what the record of a change may hold, at each place that writes
it: a change (ChangeAudit.add) and how one recorded first went (finish). A setting
(SettingsAudit.add) is the exception: recorded as it was, masked where shown."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from agent_team_backend import change_gate, change_log, guard_off, settings_changes
from agent_team_backend.db import Database

PANE = {"kind": "pane", "pane_id": "p-1", "pane_name": "lead"}
#: Put together here: none of it is anyone's.
KEY = "a1B2" * 10
SAID = "Authoriz" + "ation: Bearer " + KEY


@pytest.fixture
def log(tmp_path: Path):
    db = Database(tmp_path / "navide.db")
    change_gate._set_audit_for_test(change_gate.ChangeAudit(db))
    settings_changes._set_audit_for_test(settings_changes.SettingsAudit(db))
    yield change_gate.audit()
    change_gate._set_audit_for_test(None)
    settings_changes._set_audit_for_test(None)


def _add(kind: str, before: Any = None, after: Any = None, **kw: Any) -> dict[str, Any]:
    given = {"target_id": "x", "label": "x", "actor": PANE, "instruction": {}, "status": "executed", **kw}
    return change_gate.audit().get(change_gate.audit().add(kind=kind, before=before, after=after, **given)["id"])


def _undo(row: dict[str, Any]) -> str:
    return change_log._undo_state({**row, "source": change_log.GATE})


# ── the three places ────────────────────────────────────────────────────────


@pytest.mark.parametrize("kind", ["commander.create", "a_kind.nobody_added_yet"])
def test_a_change_is_looked_at_whatever_its_kind_and_fields(log, kind: str) -> None:
    row = _add(kind, {"a_new_field": SAID, "deep": [{"other": SAID}], "name": "a"}, {"name": "b"}, label=f"run {SAID}",
               instruction={"text": f"use {SAID}", "why": SAID}, actor={**PANE, "pane_name": SAID, "client_name": SAID})
    assert KEY not in str(row)
    assert row["before"] == {"deep": [{"not_kept": True}], "name": "a", "not_kept": True}
    assert row["after"] == {"name": "b"}
    assert row["label"].startswith("run ") and row["instruction"]["text"].startswith("use ")


def test_how_a_change_recorded_first_went_is_looked_at(log) -> None:
    row = _add("memory.update", {"text": "mine"}, {"error": change_gate.BROKE_OFF}, status="failed")
    log.finish(row["id"], "executed", {"text": SAID, "modified": 2.0})
    assert log.get(row["id"])["after"] == {"modified": 2.0, "not_kept": True}
    log.finish(row["id"], "failed", {"error": f"no: {SAID}"})
    held = log.get(row["id"])["after"]
    assert held["error"].startswith("no: ") and KEY not in str(held)


def test_a_setting_is_recorded_as_it_was_and_shown_masked(log) -> None:
    said = "backup --" + "password: " + "hunter2x"  # known by the word before it only
    for old, new in ((["ls"], ["ls", SAID]), ([SAID, said], ["ls"])):
        change = settings_changes.audit().add(key="guard.allow_prefixes", old=old, new=new, tier="b", actor=PANE,
                                              reason=f"for {SAID}", status="applied")
        settings_changes._set_audit_for_test(settings_changes.SettingsAudit(log._db))  # started again
        row = settings_changes.audit().get(change["id"])
        assert (row["old"], row["new"]) == (old, new)
        assert KEY not in row["reason"] and row["reason"].startswith("for ")
        shown = change_log.page(change_log._rows(), lang="en-US")["changes"][0]
        assert (shown["id"], shown["undo"], len(shown["old"]), len(shown["new"])) == (change["id"], "yes", len(old), len(new))
        assert "ls" in shown["old"] + shown["new"] and KEY not in str(shown) and "hunter2x" not in str(shown)
        for query in (KEY, "hunter2x"):  # nor is it found by what is not shown
            assert change_log.page(change_log._rows(), lang="en-US", query=query)["total"] == 0


# ── what must stay as it is ─────────────────────────────────────────────────


def test_a_change_with_nothing_of_the_sort_is_recorded_as_it_is(log) -> None:
    held = {"name": "nightly", "enabled": True, "schedule": {"kind": "every", "every_ms": 1}, "workspace": "/tmp/ws",
            "action": {"kind": "message", "text": "go"}, "members": ["p-1", "p-2"], "note": None, "revision": "ab" * 32}
    row = _add("scheduler.update", held, held, label="nightly", instruction={"text": "go", "read_outside": True})
    assert (row["before"], row["after"], row["label"]) == (held, held, "nightly")
    assert row["instruction"] == {"text": "go", "read_outside": True} and row["actor"] == PANE
    for bare in (["a", "b"], True, "p-2", None):
        assert _add("tab.reorder", bare, bare)["before"] == bare


def test_the_exceptions_are_these_and_hold_for_no_name_the_user_gave(log) -> None:
    assert change_gate.AS_IS == {"approval_id", "deferred", "revision", "undoes", "workspace"}
    for name in change_gate.AS_IS:
        assert _add("plan_note.edit", {name: SAID})["before"] == {name: SAID}
        for kind, held in (("share.import", {name: SAID}), ("skill.update", {"fields": {name: SAID}}),
                           ("plugin.setting", {"value": {name: SAID}})):
            assert KEY not in str(_add(kind, held, held)), (kind, name)


@pytest.mark.parametrize("held", [
    {"command": "npx", "args": ["-y", "srv", "--api-key", "***"], "env": {"API_TOKEN": "***", "MODE": "fast"},
     "url": "https://x.example/mcp?token=<redacted>", "headers": {"Authorization": "***"}},
    {"target": {"title": "Team", "why": "asked: password: <redacted>", "chat_id": "-1"}},
])
def test_what_was_masked_before_stays_whole(log, held: dict[str, Any]) -> None:
    kind = "channel.bind" if "target" in held else "mcp_server.update"
    row = _add(kind, held, held)
    assert row["before"] == row["after"] == held


def test_that_it_broke_off_stays_word_for_word(log) -> None:
    for kind in ("memory.update", "share.import", "mcp_server.update", "plan_note.edit"):
        row = _add(kind, {"text": "mine"}, {"error": change_gate.BROKE_OFF}, status="failed")
        assert row["after"] == {"error": change_gate.BROKE_OFF}
        assert change_log._broke_off({**row, "source": change_log.GATE})


def test_a_plugins_setting_that_says_it_is_a_secret_is_not_kept(log) -> None:
    plain = "hunter" + "22"
    assert _add("plugin.setting", {"value": plain}, {"value": plain}, target_id="acme.a/apiKey")["before"] == {"not_kept": True}
    row = _add("plugin.setting", {"value": {"apiKey": plain, "size": 3}}, {"value": plain}, target_id="acme.a/options")
    assert row["before"]["value"] == {"size": 3, "not_kept": True} and row["after"] == {"value": plain}


@pytest.mark.parametrize("name", ["size", "icon", "effort", "account", "context", "mode"])
def test_what_a_plugins_setting_held_is_read_under_no_name_of_the_plugins(log, name: str) -> None:
    # The page leaves out fields of these names: they are Navide's own there.
    shown = change_log.detail(_add("plugin.setting", {"value": 13}, {"value": 15}, target_id=f"acme.a/{name}"))
    assert (shown["before"], shown["after"]) == ({"value": 13}, {"value": 15})


@pytest.mark.parametrize("name", ["apikey", "dbpassword", "accesstoken", "password", "PIN_token"])
@pytest.mark.parametrize("value", ["hunter" + "22", 123456])
def test_a_secret_under_a_name_that_says_so_is_not_kept(log, name: str, value: Any) -> None:
    for kind, held in (("skill.update", {"revision": "r", "fields": {name: value, "model": "x"}}),
                       ("plugin.setting", {"value": {name: value, "model": "x"}})):
        row = _add(kind, held, held)
        assert str(value) not in str((row["before"], row["after"])), (kind, name)
        assert "'model': 'x'" in str(row["before"])


def test_a_schedules_agent_is_not_told_what_its_record_may_not_hold() -> None:
    from agent_team_backend.mcp_server.server import _job_snapshot

    told = _job_snapshot({"id": "j", "name": SAID, "action": {"kind": "message", "text": SAID}})
    assert KEY not in str(told) and told["not_kept"] is True and told["action"] == {"kind": "message", "not_kept": True}


# ── how long ────────────────────────────────────────────────────────────────


def test_each_text_has_the_whole_length_to_itself(log) -> None:
    text = "x" * guard_off.KEEP_MAX
    row = _add("skill.update", {"revision": "r", "fields": {"description": text}, "body": text},
               {"revision": "s", "fields": {"description": text}, "body": text}, instruction={"text": "go"})
    assert (row["before"]["body"], row["before"]["fields"]) == (text, {"description": text})
    assert "not_kept" not in row["before"] and _undo(row) == "yes"
    assert _add("skill.update", {"revision": "r", "fields": {"a": "b"}, "body": text + "x"})["before"]["not_kept"] is True


# ── what can be taken back ──────────────────────────────────────────────────

_WAYS_BACK = {
    "account.rename": ({"name": "a"}, {"name": "b"}),
    "execution.disable": ({"enabled": True}, {"enabled": False}),
    "execution.enable": ({"enabled": False}, {"enabled": True}),
    "execution.remove": ({"content": "0 3 * * * /usr/local/bin/backup --all", "location": "crontab"}, None),
    "failover.policy": ({"mode": "auto"}, {"mode": "off"}),
    "memory.update": ({"modified": 1.0, "text": "a"}, {"modified": 2.0, "text": "b"}),
    "plan_note.edit": ({"text": "a", "workspace": "/ws"}, {"text": "b", "note_id": "n1"}),
    "plan_todo.edit": ({"text": "a", "workspace": "/ws"}, {"content": "b", "todo_id": "t1"}),
    "scheduler.disable": ({"enabled": True, "action": {"text": "a"}}, {"enabled": False}),
    "scheduler.enable": ({"enabled": False, "action": {"text": "a"}}, {"enabled": True}),
    "scheduler.remove": ({"name": "a", "action": {"text": "a"}}, None),
    "scheduler.update": ({"name": "a", "action": {"text": "a"}}, {"name": "b", "action": {"text": "a"}}),
    "skill.update": ({"revision": "r", "fields": {"description": "a"}, "body": "a"},
                     {"revision": "s", "fields": {"description": "b"}, "body": "b"}),
    "workspace.rename": ({"name": "a"}, {"name": "b"}),
}


def test_every_kind_that_could_be_taken_back_still_can(log) -> None:
    assert set(_WAYS_BACK) == set(change_log.UNDO)
    for kind, (before, after) in _WAYS_BACK.items():
        row = _add(kind, before, after)
        assert (row["before"], row["after"], _undo(row)) == (before, after, "yes"), kind


@pytest.mark.parametrize(("kind", "side", "part", "undo"), [
    ("account.rename", 0, {"name": SAID}, "no"), ("account.rename", 1, {"name": SAID}, "no"),
    ("workspace.rename", 0, {"name": SAID}, "no"), ("workspace.rename", 1, {"name": SAID}, "no"),
    ("scheduler.update", 0, {"name": SAID}, "no"), ("scheduler.update", 1, {"action": {"task": SAID}}, "no"),
    ("plan_note.edit", 1, {"text": SAID}, "no"), ("plan_todo.edit", 1, {"content": SAID}, "no"),
    ("memory.update", 0, {"text": SAID}, "no"), ("skill.update", 0, {"body": SAID}, "no"),
    ("skill.update", 0, {"fields": {"description": SAID}}, "no"),
    # These go back by when it was written, its revision, the switch or the trash.
    ("memory.update", 1, {"text": SAID}, "yes"), ("skill.update", 1, {"body": SAID}, "yes"),
    ("scheduler.disable", 0, {"action": {"text": SAID}}, "yes"), ("scheduler.remove", 0, {"name": SAID}, "yes"),
])
def test_only_one_that_goes_by_the_missing_text_is_not_offered_back(log, kind, side, part, undo) -> None:
    sides = [dict(held) if held else held for held in _WAYS_BACK[kind]]
    sides[side] = {**(sides[side] or {}), **part}
    row = _add(kind, *sides)
    assert KEY not in str(row) and row[("before", "after")[side]]["not_kept"] is True
    assert _undo(row) == undo


# ── ordinary names ──────────────────────────────────────────────────────────


@pytest.mark.parametrize("words", [
    "密碼重設頁", "token 用量統計", "API key 輪替提醒", "忘記密碼流程", "權杖過期檢查", "Password reset page",
    "Weekly token usage", "Secret Santa 名單", "access key rotation reminder", "credentials 整理", "Basic auth 說明",
    "金鑰管理分格", "token-counter", "password_reset_worker", "api-key-rotation", "GitLab token 輪替",
    "把密碼重設頁的按鈕改成藍色", "先不要動 API key 那一頁", "token 用量統計改成每週一次", "請確認登入密碼是使用者自己輸入的",
    "說明 curl 的 -k 選項",
])
def test_words_with_no_value_after_them_are_left_as_they_are(log, words: str) -> None:
    row = _add("workspace.rename", {"name": words}, {"name": "b"}, label=words, instruction={"text": words})
    assert (row["label"], row["instruction"]["text"], row["before"]) == (words, words, {"name": words})
    assert _undo(row) == "yes"
