"""Plan management through the change gate (0.2.58, plan_tools.py): delete,
archive, rename, and edit or delete a note or todo. With a receipt for the
user's instruction each goes to the Plans plugin at once and is audited;
without one the plugin is not called and the user is asked first."""

from __future__ import annotations

import ast
from typing import Any

from pathlib import Path

import pytest

from agent_team_backend import change_gate, guard_off
from agent_team_backend.fs_service import FsError
from agent_team_backend.mcp_server import server as mcp
from agent_team_backend.plugins.builtin.navide_plans import plan_tools

from .test_ui_parity_tools import _executed, _pending, _receipt, gate  # noqa: F401 - gate is a fixture

PLAN = "alpha_1a2b3c.html"

#: (tool, its arguments, audit kind, the Plans method, the arguments it gets)
CASES = [
    ("plan_delete", {"rel_path": PLAN}, "plan.delete", "plans.delete", {"rel_path": PLAN}),
    ("plan_set_archived", {"rel_path": PLAN, "archived": False}, "plan.archive", "plans.update_archive",
     {"rel_path": PLAN, "archived_at": None}),
    ("plan_rename", {"rel_path": PLAN, "new_name": "beta-notes_4d5e6f.html"}, "plan.rename", "plans.rename",
     {"from": PLAN, "to": "beta-notes_4d5e6f.html"}),
    ("plan_edit_note", {"rel_path": PLAN, "note_id": "n1", "text": "new text"}, "plan_note.edit",
     "plans.review_note_edit", {"rel_path": PLAN, "note_id": "n1", "text": "new text"}),
    ("plan_delete_note", {"rel_path": PLAN, "note_id": "n1"}, "plan_note.delete", "plans.review_note_delete",
     {"rel_path": PLAN, "note_id": "n1"}),
    ("plan_edit_todo", {"rel_path": PLAN, "todo_id": "t1", "content": "do it"}, "plan_todo.edit",
     "plans.todo_edit", {"rel_path": PLAN, "todo_id": "t1", "content": "do it"}),
    ("plan_delete_todo", {"rel_path": PLAN, "todo_id": "t1"}, "plan_todo.delete", "plans.todo_delete",
     {"rel_path": PLAN, "todo_id": "t1"}),
]


@pytest.fixture
def plugin(gate, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, Any]]]:  # noqa: F811
    monkeypatch.setattr(plan_tools, "resolve_caller", lambda ctx: mcp._Caller(kind="pane", pane_id="p-1"))
    calls: list[tuple[str, dict[str, Any]]] = []

    async def host_call(caller: Any, workspace_path: str, name: str, arguments: dict[str, Any]) -> Any:
        calls.append((name, arguments))
        return {"ok": True}

    monkeypatch.setattr(plan_tools, "_host_agent_plan_call", host_call)
    return calls


#: Deleting a plan (it goes to the Trash), a note or a todo: asked even with a receipt.
UNDOABLE = [case for case in CASES if case[2].endswith(".delete")]


@pytest.mark.parametrize(("tool", "args", "kind", "method", "sent"), [c for c in CASES if c not in UNDOABLE])
async def test_with_a_receipt_the_plugin_is_called_at_once(gate, plugin, tool, args, kind, method, sent) -> None:  # noqa: F811
    out = await getattr(plan_tools, tool)(ctx=None, user_instruction=_receipt(), **args)
    _executed(out, kind)
    assert plugin == [(method, sent)]


@pytest.mark.parametrize(("tool", "args", "kind", "method", "sent"), UNDOABLE)
async def test_a_delete_with_a_receipt_still_asks(gate, plugin, tool, args, kind, method, sent) -> None:  # noqa: F811
    out = await getattr(plan_tools, tool)(ctx=None, user_instruction=_receipt(), **args)
    _pending(out, gate)
    assert plugin == []


@pytest.mark.parametrize(("tool", "args", "kind", "method", "sent"), CASES)
async def test_without_a_receipt_the_plugin_is_not_called(gate, plugin, tool, args, kind, method, sent) -> None:  # noqa: F811
    out = await getattr(plan_tools, tool)(ctx=None, **args)
    _pending(out, gate)
    assert plugin == []


async def test_a_plugin_without_the_method_asks_for_an_update(gate, plugin, monkeypatch) -> None:  # noqa: F811
    async def not_allowlisted(*_a: Any) -> Any:
        raise FsError("Plans agent method is not allowlisted: plans.rename", code="CAPABILITY_DENIED")

    monkeypatch.setattr(plan_tools, "_host_agent_plan_call", not_allowlisted)
    with pytest.raises(FsError) as raised:
        await plan_tools.plan_rename(rel_path=PLAN, new_name="beta-notes_4d5e6f.html", ctx=None,
                                     user_instruction=_receipt())
    assert raised.value.code == "PLUGIN_UPDATE_REQUIRED"
    assert [row["status"] for row in change_gate.audit().recent()] == ["failed"]


@pytest.mark.parametrize(("tool", "args", "kind", "method", "sent"), CASES)
async def test_a_change_the_plugin_does_not_offer_is_not_put_to_the_user(
        gate, plugin, monkeypatch, tool, args, kind, method, sent) -> None:  # noqa: F811
    from agent_team_backend import app

    asked: list[str] = []
    monkeypatch.setattr(app, "plans_agent_method_offered", lambda name: asked.append(name) or False)
    with pytest.raises(FsError) as raised:
        await getattr(plan_tools, tool)(ctx=None, **args)
    assert raised.value.code == "PLUGIN_UPDATE_REQUIRED"
    assert asked == [method]
    assert plugin == [] and gate["seen"]["announced"] == [] and change_gate.audit().recent() == []


async def test_a_change_the_plugin_offers_is_put_to_the_user_as_before(gate, plugin, monkeypatch) -> None:  # noqa: F811
    from agent_team_backend import app

    for offered in (True, None):  # None: no Host session said, so the call finds out
        monkeypatch.setattr(app, "plans_agent_method_offered", lambda name, o=offered: o)
        out = await plan_tools.plan_delete(rel_path=PLAN, ctx=None)
        _pending(out, gate)
        assert plugin == []


async def test_a_change_with_plans_turned_off_is_not_put_to_the_user(gate, plugin, monkeypatch) -> None:  # noqa: F811
    from agent_team_backend import app

    monkeypatch.setattr(app, "plans_plugin_disabled", lambda: True)
    with pytest.raises(FsError) as raised:
        await plan_tools.plan_delete(rel_path=PLAN, ctx=None)
    assert raised.value.code == "PLUGIN_TOOL_UNAVAILABLE"
    assert plugin == [] and gate["seen"]["announced"] == []


@pytest.mark.parametrize("new_name", ["Beta.html", "beta.html", "beta_12345.html", "../x_1a2b3c.html", ""])
async def test_plan_rename_rejects_a_bad_new_name(gate, plugin, new_name) -> None:  # noqa: F811
    with pytest.raises(FsError) as raised:
        await plan_tools.plan_rename(rel_path=PLAN, new_name=new_name, ctx=None, user_instruction=_receipt())
    assert raised.value.code == "INVALID_ARGUMENT"
    assert plugin == [] and change_gate.audit().recent() == []


@pytest.mark.parametrize(("tool", "args"), [
    ("plan_edit_note", {"note_id": "n1", "text": "new"}), ("plan_edit_todo", {"todo_id": "t1", "content": "new"}),
])
async def test_with_guard_off_a_plans_text_is_changed_at_once_and_recorded_when_it_may_be(gate, plugin, monkeypatch, tool: str, args: dict) -> None:  # noqa: F811
    text = "what it said"

    async def is_off() -> bool:
        return True

    async def card(_workspace: str, _rel: str, part: Any = None) -> dict[str, Any]:
        return {"label": "Plan", "text": text if part else ""}

    monkeypatch.setattr(guard_off, "is_off", is_off)
    monkeypatch.setattr(plan_tools, "_plan_card", card)
    out = await getattr(plan_tools, tool)(rel_path=PLAN, ctx=None, **args)
    assert out["status"] == "executed" and change_gate.audit().recent()[0]["before"]["text"] == text
    for text in ("", "Authoriz" + "ation: Bearer " + "a1B2" * 10):
        out = await getattr(plan_tools, tool)(rel_path=PLAN, ctx=None, **args)
        assert out["status"] == "executed" and change_gate.audit().recent()[0]["before"] == {"not_kept": True}

    def full(*_a: Any, **_k: Any) -> Any:
        raise OSError("disk full")

    text, calls = "what it said", len(plugin)
    monkeypatch.setattr(change_gate, "record_first", full)
    with pytest.raises(OSError):
        await getattr(plan_tools, tool)(rel_path=PLAN, ctx=None, **args)
    assert len(plugin) == calls  # not recorded first, so not written


@pytest.mark.parametrize(("tool", "args", "key"), [
    ("plan_edit_note", {"note_id": "n1"}, "text"), ("plan_edit_todo", {"todo_id": "t1"}, "content"),
])
async def test_neither_the_notice_nor_the_record_of_a_plans_text_holds_a_secret(
        gate, plugin, monkeypatch, tool: str, args: dict, key: str) -> None:  # noqa: F811
    from agent_team_backend import change_gate_ws

    old, new = "Authoriz" + "ation: Bearer " + "o1D2" * 10, "Authoriz" + "ation: Bearer " + "n3W4" * 10
    told: list[Any] = []

    async def is_off() -> bool:
        return True

    async def card(_workspace: str, _rel: str, part: Any = None) -> dict[str, Any]:
        return {"label": "Plan", "text": old if part else ""}

    async def chat(*_a: Any) -> dict[str, Any]:
        return {"channel": "telegram", "chat_id": "42", "lang": "zh-TW"}

    async def summary(_ref: dict, text: str, items: list) -> None:
        told.append((text, items))

    async def window(payload: dict) -> None:
        told.append(change_gate_ws.with_text(payload))  # in every language

    monkeypatch.setattr(guard_off, "is_off", is_off)
    monkeypatch.setattr(plan_tools, "_plan_card", card)
    monkeypatch.setattr(change_gate, "find_user_chat", chat)
    monkeypatch.setattr(change_gate, "post_summary_to_chat", summary)
    monkeypatch.setattr(change_gate, "notify_window", window)
    out = await getattr(plan_tools, tool)(rel_path=PLAN, ctx=None, **args, **{key: new})
    assert out["status"] == "executed" and plugin[-1][1][key] == new
    await change_gate.flush_all_summaries()
    assert len(told) == 2 and "原來的內容沒有完整留下，不能復原。" in told[0][0]
    said = str(told) + str(change_gate.audit().recent())
    assert "o1D2" not in said and "n3W4" not in said


@pytest.mark.parametrize(("tool", "args", "key"), [
    ("plan_edit_note", {"note_id": "n1"}, "text"), ("plan_edit_todo", {"todo_id": "t1"}, "content"),
])
async def test_what_a_plans_text_is_changed_to_is_recorded_by_the_same_rule(
        gate, plugin, monkeypatch, tool: str, args: dict, key: str) -> None:  # noqa: F811
    from agent_team_backend import change_log

    async def card(_workspace: str, _rel: str, part: Any = None) -> dict[str, Any]:
        return {"label": "Plan", "text": "what it said" if part else ""}

    monkeypatch.setattr(plan_tools, "_plan_card", card)
    for text, undo in (("new", "yes"), ("Authoriz" + "ation: Bearer " + "a1B2" * 10, "no"),
                       ("x" * (guard_off.KEEP_MAX + 1), "no")):
        await getattr(plan_tools, tool)(rel_path=PLAN, ctx=None, user_instruction=_receipt(), **args, **{key: text})
        assert plugin[-1][1][key] == text  # it is made all the same
        row = change_gate.audit().recent()[0]
        assert row["after"].get(key) == (text if undo == "yes" else None)
        assert change_log._undo_state({**row, "source": change_log.GATE}) == undo


# ── no way around the gate ──────────────────────────────────────────────────

_GATED_METHODS = {"plans.delete", "plans.update_archive", "plans.rename", "plans.review_note_edit",
                  "plans.review_note_delete", "plans.todo_edit", "plans.todo_delete"}


def _backend_sources() -> list[tuple[str, ast.Module]]:
    import agent_team_backend

    root = Path(agent_team_backend.__file__).resolve().parent
    return [(path.relative_to(root).as_posix(), ast.parse(path.read_text(encoding="utf-8")))
            for path in sorted(root.rglob("*.py"))]


def test_the_gated_plan_methods_are_reached_only_through_the_gate() -> None:
    """The Host allowlists these methods for agents once the Plans manifest
    declares them, so no backend code may name one except as the method a
    _gated_plan_change call hands to the plugin after the gate.

    The one other place is change_log._plan_text, which puts an old text back
    when the user presses Undo in the main window: change_log.undo is refused
    to any other window and no tool of an agent leads to it, so there is
    nobody left to ask. Only the two edits it takes back are let through."""
    import ast

    allowed: set[int] = set()
    found: list[tuple[str, int, str]] = []
    for path, tree in _backend_sources():
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "_gated_plan_change":
                allowed.update(id(arg) for arg in node.args)
            if (path == "change_log.py" and isinstance(node, ast.AsyncFunctionDef) and node.name == "_plan_text"):
                allowed.update(id(n) for n in ast.walk(node) if isinstance(n, ast.Constant)
                               and n.value in {"plans.review_note_edit", "plans.todo_edit"})
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and node.value in _GATED_METHODS and id(node) not in allowed:
                found.append((path, node.lineno, node.value))
    assert found == []


def test_only_the_gate_calls_the_plugin_for_a_gated_change() -> None:
    """By its name or as plan_tools._plugin_plan_call. The other caller is the
    user's own Undo (test_the_gated_plan_methods_are_reached_only_through_the_gate)."""
    import ast

    callers: list[tuple[str, str]] = []
    for path, tree in _backend_sources():
        for func in tree.body:  # module-level functions; a nested apply counts as its outer function
            if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for node in ast.walk(func):
                if isinstance(node, ast.Call) and "_plugin_plan_call" in (
                        getattr(node.func, "id", ""), getattr(node.func, "attr", "")):
                    callers.append((path, func.name))
    assert callers == [("change_log.py", "_plan_text"),
                       ("plugins/builtin/navide_plans/plan_tools.py", "_gated_plan_change")]


def test_the_generic_plugin_proxy_never_serves_a_gated_plan_tool() -> None:
    """The proxy drops core tool names, so these stay the core's gated shells
    and never the plugin's declared tool with only a write confirmation."""
    from agent_team_backend.plugins import agent_tools_contract as contract

    gated = {tool.__name__ for tool in plan_tools._GATED_PLAN_TOOLS}
    assert len(gated) == 7
    assert gated <= set(contract.CORE_TOOL_NAMES)
    assert gated <= set(contract.FIRST_PARTY_CORE_TOOL_NAMES["navide.plans"])


@pytest.mark.parametrize(("tool", "args", "detail"), [
    ("plan_rename", {"rel_path": PLAN, "new_name": "beta-notes_4d5e6f.html"}, {"new_name": "beta-notes"}),
    ("plan_edit_note", {"rel_path": PLAN, "note_id": "n1", "text": "new text"}, {"new_text": "new text"}),
    ("plan_edit_todo", {"rel_path": PLAN, "todo_id": "t1", "content": "do it"}, {"new_text": "do it"}),
])
async def test_the_confirmation_shows_what_the_text_becomes(gate, plugin, tool, args, detail) -> None:  # noqa: F811
    out = await getattr(plan_tools, tool)(ctx=None, **args)
    _pending(out, gate)
    assert gate["seen"]["announced"][-1]["items"][0]["detail"] == detail
