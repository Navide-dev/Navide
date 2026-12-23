"""The window's task_routing.* messages.

``task_routing.resolve`` ``{workspace_path, category, agent?, model?,
effort?, account?}`` answers ``cli_routing.resolve_for_workspace``'s result
as is: a pipeline step with a category asks it which CLI, model and account
its pane opens on. A refusal (every pick unusable) is an ordinary answer with
``ok: False``, not a protocol error, so the window can show the reasons.
Main windows only.

``task_routing.get`` ``{workspace_path?}`` and ``task_routing.save``
``{layer: "global" | "project", table, workspace_path?}`` read and write the
tables the Settings page edits, through ``cli_routing``'s storage. Both answer
``{global, project, categories}``: the two stored tables and the merged list
(rows carry ``layer``). A table that does not validate is refused with
``BAD_REQUEST`` and ``details.reason`` set to the validation code; nothing is
stored. Main windows only.
"""

from __future__ import annotations

import asyncio
from typing import Any

from . import cli_routing
from .ipc import make_error, make_response


async def task_routing_resolve(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    from . import app

    if not app.is_main_window(session):
        await session.send_json(make_error(msg_id, msg_type, "FORBIDDEN", "Only a Navide main window can ask this."))
        return
    category = payload.get("category")
    workspace = payload.get("workspace_path") or ""
    if not isinstance(category, str) or not isinstance(workspace, str):
        await session.send_json(make_error(msg_id, msg_type, "BAD_REQUEST", "category and workspace_path must be text"))
        return
    command = {k: payload.get(k) for k in cli_routing.COMMAND_FIELDS}
    answer = await cli_routing.resolve_for_workspace(category, workspace, command)
    await session.send_json(make_response(msg_id, msg_type, answer))


def _tables(workspace: str) -> dict[str, Any]:
    global_table = cli_routing.read_global()
    project_table = cli_routing.read_project(workspace) if workspace else {"categories": []}
    return {
        "global": global_table,
        "project": project_table,
        "categories": cli_routing.categories(global_table, project_table),
    }


async def task_routing_get(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    from . import app

    if not app.is_main_window(session):
        await session.send_json(make_error(msg_id, msg_type, "FORBIDDEN", "Only a Navide main window can ask this."))
        return
    workspace = payload.get("workspace_path") or ""
    if not isinstance(workspace, str):
        await session.send_json(make_error(msg_id, msg_type, "BAD_REQUEST", "workspace_path must be text"))
        return
    answer = await asyncio.to_thread(_tables, workspace)
    await session.send_json(make_response(msg_id, msg_type, answer))


def _save(layer: str, table: Any, workspace: str) -> dict[str, Any]:
    if layer == "global":
        cli_routing.save_global(table)
    else:
        cli_routing.save_project(workspace, table)
    return _tables(workspace)


async def task_routing_save(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    from . import app

    if not app.is_main_window(session):
        await session.send_json(make_error(msg_id, msg_type, "FORBIDDEN", "Only a Navide main window can change this."))
        return
    layer = payload.get("layer")
    workspace = payload.get("workspace_path") or ""
    if layer not in ("global", "project") or not isinstance(workspace, str):
        await session.send_json(make_error(msg_id, msg_type, "BAD_REQUEST", "layer must be global or project"))
        return
    if layer == "project" and not workspace:
        await session.send_json(make_error(msg_id, msg_type, "BAD_REQUEST", "a project table needs workspace_path"))
        return
    try:
        answer = await asyncio.to_thread(_save, layer, payload.get("table"), workspace)
    except cli_routing.RoutingTableError as e:
        await session.send_json(make_error(msg_id, msg_type, "BAD_REQUEST", str(e), {"reason": e.code}))
        return
    await session.send_json(make_response(msg_id, msg_type, answer))


HANDLERS = {
    "task_routing.resolve": task_routing_resolve,
    "task_routing.get": task_routing_get,
    "task_routing.save": task_routing_save,
}
