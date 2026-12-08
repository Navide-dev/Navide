"""The window's task_routing.* messages.

``task_routing.resolve`` ``{workspace_path, category, agent?, model?,
effort?, account?}`` answers ``cli_routing.resolve_for_workspace``'s result
as is: a pipeline step with a category asks it which CLI, model and account
its pane opens on. A refusal (every pick unusable) is an ordinary answer with
``ok: False``, not a protocol error, so the window can show the reasons.
Main windows only.
"""

from __future__ import annotations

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


HANDLERS = {"task_routing.resolve": task_routing_resolve}
