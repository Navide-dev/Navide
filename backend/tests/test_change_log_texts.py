"""Taking back what an agent wrote over: an instruction file, a skill, a plan's
note or todo. Whole or not at all, and only while it is what the agent left."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from agent_team_backend import app, change_gate, change_log, guard_off, settings_changes
from agent_team_backend.fs_service import FsError
from agent_team_backend.mcp_server import gated_admin_tools as tools
from agent_team_backend.plugins.builtin.navide_plans import plan_tools

from .test_gated_admin_tools import _cases, _receipt, env, gate  # noqa: F401 - fixtures
from .test_plan_gated_tools import PLAN


@pytest.fixture(autouse=True)
def settings_record(gate):  # noqa: F811
    settings_changes._set_audit_for_test(settings_changes.SettingsAudit(gate["db"]))
    yield
    settings_changes._set_audit_for_test(None)


def _change() -> dict[str, Any]:
    return next(r for r in change_gate.audit().recent() if r["status"] == "executed")


def _state(change_id: str) -> str:
    return next(r for r in change_log.page(change_log._rows(), lang="en-US")["changes"] if r["id"] == change_id)["undo"]


async def test_an_instruction_file_goes_back_byte_for_byte(env) -> None:  # noqa: F811
    path = Path(env["memory_path"])
    path.write_bytes("one\r\ntwo\n".encode())
    await _cases(env)["memory_save"].call(_receipt())
    change = _change()
    assert _state(change["id"]) == "yes"
    assert await change_log.undo("gate", change["id"]) == {"ok": True}
    assert path.read_bytes() == b"one\r\ntwo\n"


async def test_an_instruction_file_written_since_is_left_alone(env) -> None:  # noqa: F811
    import os

    path = Path(env["memory_path"])
    await _cases(env)["memory_save"].call(_receipt())
    path.write_text("the user's own", encoding="utf-8")
    os.utime(path, (1, 1))
    assert (await change_log.undo("gate", _change()["id"]))["code"] == "changed"
    assert path.read_text(encoding="utf-8") == "the user's own"
    assert _state(_change()["id"]) == "yes"


async def test_a_skill_goes_back_with_the_fields_it_had(env) -> None:  # noqa: F811
    was = app.skills_store.get_skill("verify")["skill"]
    out = await _cases(env)["skills_save"].call(_receipt())
    assert out["status"] == "executed"
    change = _change()
    # A field the agent brought in goes with it.
    now = app.skills_store.get_skill("verify")["skill"]
    app.skills_store.save_skill("verify", {"license": "MIT"}, now["body"], now["revision"])
    assert (await change_log.undo("gate", change["id"]))["code"] == "changed"
    now = app.skills_store.get_skill("verify")["skill"]
    change_id = change_gate.audit().add(
        kind="skill.update", target_id="verify", label="verify", before=change["before"],
        after={"revision": now["revision"]}, actor=change["actor"], instruction={}, status="executed")["id"]
    assert await change_log.undo("gate", change_id) == {"ok": True}
    back = app.skills_store.get_skill("verify")["skill"]
    assert (back["fields"], back["body"]) == (was["fields"], was["body"])


@pytest.mark.parametrize(("kind", "method", "key", "part"), [
    ("plan_note.edit", "plans.review_note_edit", "text", "note_id"),
    ("plan_todo.edit", "plans.todo_edit", "content", "todo_id"),
])
async def test_a_plans_text_goes_back_through_the_plugin(gate, monkeypatch, kind, method, key, part) -> None:  # noqa: F811
    held, calls = {"text": "new"}, []

    async def card(_workspace: str, _rel: str, _part: Any = None) -> dict[str, Any]:
        return {"label": "Plan", "text": held["text"]}

    async def call(_caller: Any, workspace: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        calls.append((workspace, name, arguments))
        if held.get("refuse"):
            raise FsError("no")
        return {}

    monkeypatch.setattr(plan_tools, "_plan_card", card)
    monkeypatch.setattr(plan_tools, "_plugin_plan_call", call)

    def record() -> str:
        return change_gate.audit().add(
            kind=kind, target_id=f"{PLAN}#x1", label="Plan", before={"text": "old", "workspace": "/tmp/ws"},
            after={"rel_path": PLAN, part: "x1", key: "new"}, actor={"kind": "pane"}, instruction={},
            status="executed")["id"]

    assert await change_log.undo("gate", record()) == {"ok": True}
    assert calls == [("/tmp/ws", method, {"rel_path": PLAN, part: "x1", key: "old"})]
    held["refuse"] = True
    failed = record()
    assert (await change_log.undo("gate", failed))["code"] == "failed" and _state(failed) == "yes"
    for text, code in (("the user's own", "changed"), ("", "gone")):
        held["text"] = text
        assert (await change_log.undo("gate", record()))["code"] == code
    assert len(calls) == 2


async def test_the_undo_leaves_a_record_of_who_took_it_back(env) -> None:  # noqa: F811
    await _cases(env)["memory_save"].call(_receipt())
    change = _change()
    await change_log.undo("gate", change["id"])
    undo = change_gate.audit().recent()[0]
    assert (undo["status"], undo["actor"], undo["after"]) == ("undone", {"kind": "user"}, {"undoes": change["id"]})
    row, = change_log.page(change_log._rows(), lang="en-US")["changes"]
    assert (row["id"], row["undo"], row["undone_by"], row["undone_ts"]) == (change["id"], "undone", "", undo["ts"])


def test_what_a_change_replaced_is_shown_with_its_secrets_hidden() -> None:
    value = "not-" + "really-one"
    row = {"kind": "mcp_server.update", "target_id": "files", "after": None,
           "before": {"command": "npx", "env": {"API_TOKEN": value, "MODE": "fast"}, "enabled": True}}
    shown = change_log.detail(row)
    assert shown["before"] == {"command": "npx", "env": {"API_TOKEN": "<redacted>", "MODE": "fast"}, "enabled": True}
    setting = {"kind": "plugin.setting", "target_id": "acme.a/apiKey", "before": {"value": value}, "after": {"value": 3}}
    assert value not in str(change_log.detail(setting))


@pytest.mark.parametrize(("kind", "before", "after", "shown"), [
    ("pane.mute", False, True, ({"value": False}, {"value": True})),
    ("plugin.prerelease", False, {"enabled": True}, ({"value": False}, {"enabled": True})),
    ("tab.reorder", ["a", "b"], ["b", "a"], ({"order": ["a", "b"]}, {"order": ["b", "a"]})),
    # The pane it went before, not where it was.
    ("pane.reorder", "p-2", {"before": "p-2"}, (None, {"before": "p-2"})),
])
def test_what_is_recorded_bare_is_shown_too(kind, before, after, shown) -> None:
    out = change_log.detail({"kind": kind, "target_id": "x", "before": before, "after": after})
    assert (out["before"], out["after"]) == shown


@pytest.mark.parametrize(("kind", "after"), [
    ("plan.delete", {"rel_path": "a.html"}), ("plan_note.delete", {"rel_path": "a.html", "note_id": "n1"}),
    ("channel_bot.remove", {"target": {"platform": "telegram"}}),
])
def test_what_is_gone_has_nothing_it_is_now(kind, after) -> None:
    assert change_log.detail({"kind": kind, "target_id": "x", "before": None, "after": after})["after"] is None


def _handed(approval: str, *, request_id: str | None = None) -> None:
    change_gate.audit().add(
        kind="plugin.install", target_id="acme.notes", label="Notes", before=None,
        after={"approval_id": approval, "status": "approved"}, actor={"kind": "pane", "pane_id": "p-1"},
        instruction={}, status="confirmed" if request_id else "executed", request_id=request_id)


def _entry() -> dict[str, Any]:
    return {"kind": "plugin.install", "actor": {"kind": "pane", "pane_id": "p-1"}, "receipt": None, "instruction": {},
            "request_id": None, "unasked": True, "item": {"id": "acme.notes", "label": "Notes"}}


async def test_what_a_window_failed_to_make_is_not_listed(gate) -> None:  # noqa: F811
    _handed("one")
    _handed("two")
    assert change_log.page(change_log._rows(), lang="en-US")["total"] == 2
    change_gate._deferred["plugin:one"] = _entry()
    await change_gate.finish_deferred("plugin:one", "failed", "no", recovered=True)
    assert change_log.page(change_log._rows(), lang="en-US")["total"] == 1
    # The window that carried it out says it went in after all.
    await change_gate.finish_deferred("plugin:one", "completed", late=True)
    assert change_log.page(change_log._rows(), lang="en-US")["total"] == 2
    change_gate._deferred["plugin:two"] = _entry()
    await change_gate.finish_deferred("plugin:two", "superseded")
    assert change_log.page(change_log._rows(), lang="en-US")["total"] == 1


async def test_a_failure_recorded_without_its_key_is_found_by_its_request(gate) -> None:  # noqa: F811
    _handed("one", request_id="r-1")
    change_gate.audit().add(
        kind="plugin.install", target_id="acme.notes", label="Notes", before=None, after={"error": "no"},
        actor={"kind": "pane", "pane_id": "p-1"}, instruction={}, status="failed", request_id="r-1")
    assert change_log.page(change_log._rows(), lang="en-US")["total"] == 0


def test_only_what_is_known_to_be_new_is_said_to_be() -> None:
    def new(kind: str, before: Any) -> bool:
        return change_log.detail({"kind": kind, "target_id": "x", "before": before, "after": None})["new"]

    assert new("mcp_server.add", None) and new("memory.update", {"modified": 0, "text": ""})
    assert not new("plugin.install", None) and not new("memory.restore", None)
    assert not new("memory.update", {"modified": 1.0, "text": "mine"})


async def test_the_list_goes_back_to_the_oldest_row(gate) -> None:  # noqa: F811
    for n in range(620):
        change_gate.audit().add(kind="plan.pin", target_id=f"p{n}", label=f"plan {n}", before=None, after=None,
                                actor={"kind": "pane", "pane_id": "p-1"}, instruction={}, status="executed")
    page = change_log.page(change_log._rows(), lang="en-US", offset=600)
    assert (page["total"], len(page["changes"])) == (620, 20)
    assert change_log.page(change_log._rows(), lang="en-US", query="plan 619")["total"] == 1


async def test_an_instruction_file_is_recorded_as_it_was_and_as_it_is_now(env) -> None:  # noqa: F811
    was = Path(env["memory_path"]).read_text(encoding="utf-8")
    out = await _cases(env)["memory_save"].call(_receipt())
    change = _change()
    assert (change["before"]["text"], change["after"]["text"]) == (was, "new\n")
    assert change_log.detail(change)["after"]["text"] == "new\n"
    assert set(out["after"]) == {"modified", "size"}  # the agent is not sent its own text again


@pytest.mark.parametrize("text", ["pass" + "word: hunter" + "22\n", "x" * (guard_off.KEEP_MAX + 1)], ids=["secret", "long"])
async def test_what_the_record_may_not_hold_is_written_all_the_same(env, text) -> None:  # noqa: F811
    path = Path(env["memory_path"])
    was = path.read_text(encoding="utf-8")
    out = await tools.memory_save(path=str(path), text=text, expected_modified=path.stat().st_mtime, ctx=None,
                                  user_instruction=_receipt())
    assert out["status"] == "executed"
    assert path.read_text(encoding="utf-8") == text
    change = _change()
    assert change["before"]["text"] == was
    assert set(change["after"]) == {"modified", "size"}
    assert _state(change["id"]) == "yes"


async def test_a_skill_is_recorded_as_it_was_and_as_it_is_now(env) -> None:  # noqa: F811
    was = app.skills_store.get_skill("verify")["skill"]
    out = await _cases(env)["skills_save"].call(_receipt())
    now, change = app.skills_store.get_skill("verify")["skill"], _change()
    for side, skill in (("before", was), ("after", now)):
        assert change[side] == {"revision": skill["revision"], "fields": skill["fields"], "body": skill["body"]}
    assert set(out["after"]) == {"revision"}


async def test_the_list_is_read_without_the_long_texts(gate) -> None:  # noqa: F811
    text = "mine\n" * 5000
    kept = change_gate.audit().add(
        kind="memory.update", target_id="/x/CLAUDE.md", label="/x/CLAUDE.md", before={"modified": 1.0, "text": text},
        after={"modified": 2.0, "text": text}, actor={"kind": "pane", "pane_id": "p-1"}, instruction={},
        status="executed")["id"]
    brief, = change_gate.audit().recent(10, brief=True)
    assert (brief["before"], brief["after"]) == ({"modified": 1.0, "text": "…"}, {"modified": 2.0, "text": "…"})
    assert _state(kept) == "yes"
    assert change_gate.audit().get(kept)["before"]["text"] == text


async def test_what_a_cut_off_import_wrote_over_can_be_read(gate) -> None:  # noqa: F811
    def add(target: str, error: str, before: Any, kind: str = "share.import") -> str:
        return change_gate.audit().add(
            kind=kind, target_id=target, label=target, before=before, after={"error": error},
            actor={"kind": "pane", "pane_id": "p-1"}, instruction={}, status="failed")["id"]

    cut = add("memory/.claude/CLAUDE.md", change_gate.BROKE_OFF, {"text": "mine\n"})
    add("skills/writer", "not reached: the import broke off before it", None)
    row, = change_log.page(change_log._rows(), lang="en-US")["changes"]
    assert (row["id"], row["broke_off"], row["undo"]) == (cut, True, "no")
    assert change_log.detail(change_gate.audit().get(cut))["before"] == {"text": "mine\n"}
    # Whether it is in is not known, so there is nothing to take back at a press.
    edit = add("/x/CLAUDE.md", change_gate.BROKE_OFF, {"modified": 1.0, "text": "mine\n"}, "memory.update")
    assert _state(edit) == "no"
