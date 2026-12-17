"""Plan management through the change gate (0.2.58, plan_tools.py): delete,
archive, rename, and edit or delete a note or todo. With a receipt for the
user's instruction each goes to the Plans plugin at once and is audited;
without one the plugin is not called and the user is asked first."""

from __future__ import annotations

import ast
from typing import Any

from pathlib import Path

import pytest

from agent_team_backend import change_gate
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
    _gated_plan_change call hands to the plugin after the gate."""
    import ast

    allowed: set[int] = set()
    found: list[tuple[str, int, str]] = []
    for path, tree in _backend_sources():
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "_gated_plan_change":
                allowed.update(id(arg) for arg in node.args)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and node.value in _GATED_METHODS and id(node) not in allowed:
                found.append((path, node.lineno, node.value))
    assert found == []


def test_only_the_gate_calls_the_plugin_for_a_gated_change() -> None:
    import ast

    callers: list[tuple[str, str]] = []
    for path, tree in _backend_sources():
        for func in tree.body:  # module-level functions; a nested apply counts as its outer function
            if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for node in ast.walk(func):
                if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "_plugin_plan_call":
                    callers.append((path, func.name))
    assert callers == [("plugins/builtin/navide_plans/plan_tools.py", "_gated_plan_change")]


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
