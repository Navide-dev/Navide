"""The Host opening and closing AI CLI panes for a plugin (aiCli.openAgents,
aiCli.closeAgent).

The Host has already checked the plugin's grant, asked the user to confirm
the batch and, for a close, that the plugin opened that pane. These only carry
the request out, on the same path cli_open_agent and cli_close_agent take,
with the backend's own host credential. Host-authenticated sessions only: no
window or plugin reaches them.
"""

from __future__ import annotations

from typing import Any

from .ipc import make_error, make_response

#: Longest name, task, model and effort the Host sends (aiCliOpenAgents.ts).
_MAX_NAME = 64
_MAX_TASK = 4000
_MAX_CHOICE = 128
_MAX_ID = 256


def _text(value: Any, limit: int, *, required: bool = True) -> bool:
    if value is None and not required:
        return True
    return isinstance(value, str) and (bool(value.strip()) or not required) and len(value) <= limit


async def _refuse_unless_host(session: Any, msg_id: str, msg_type: str) -> bool:
    if getattr(session, "host_authenticated", False):
        return False
    await session.send_json(make_error(msg_id, msg_type, "UNAUTHORIZED", "Host session is not authenticated"))
    return True


async def open_agent(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """One pane of a confirmed aiCli.openAgents batch. Answers {ok, pane_id,
    name} or {ok: false, error, error_code}."""
    from .commander_swap import _host_ctx
    from .mcp_server import server as mcp
    from .mcp_server.plugin_agent_tools import TAINT_SOURCE

    if await _refuse_unless_host(session, msg_id, msg_type):
        return
    required = {"workspace_path", "plugin_id", "agent_key", "name", "task"}
    if (
        not isinstance(payload, dict)
        or not required <= set(payload)
        or not set(payload) <= required | {"model", "effort"}
        or not _text(payload.get("workspace_path"), 4096)
        or not _text(payload.get("plugin_id"), _MAX_ID)
        or not _text(payload.get("agent_key"), _MAX_ID)
        or not _text(payload.get("name"), _MAX_NAME)
        or not _text(payload.get("task"), _MAX_TASK)
        or not _text(payload.get("model"), _MAX_CHOICE, required=False)
        or not _text(payload.get("effort"), _MAX_CHOICE, required=False)
    ):
        await session.send_json(make_error(msg_id, msg_type, "BAD_REQUEST", f"{msg_type} is malformed"))
        return
    # The user confirmed the pane, not the task text, which is the plugin's:
    # the pane is marked as holding third-party content as soon as the window
    # names it, before that task is typed.
    token = mcp.spawn_taint.set((TAINT_SOURCE, f"opened by Navide plugin {payload['plugin_id']}"))
    try:
        # Only what the plugin gave: no model means the CLI's own default, and
        # no effort is ever added.
        opened = await mcp.cli_open_agent(
            payload["agent_key"], payload["name"], payload["task"], _host_ctx(),
            workspace_path=payload["workspace_path"],
            model=payload.get("model") or "",
            effort=payload.get("effort") or "",
        )
    finally:
        mcp.spawn_taint.reset(token)
    pane_id = str(opened.get("pane_id") or "") if opened.get("ok") else ""
    if pane_id:
        answer: dict[str, Any] = {"ok": True, "pane_id": pane_id, "name": str(opened.get("name") or payload["name"])}
    else:
        answer = {
            "ok": False,
            "error": str(opened.get("error") or "the pane did not open"),
            "error_code": str(opened.get("error_code") or "open-failed"),
        }
    await session.send_json(make_response(msg_id, msg_type, answer))


async def close_agent(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """Close one pane the Host says the plugin opened. Answers {ok} or
    {ok: false, error, error_code} ("unknown-pane-id" when it is gone)."""
    from .commander_swap import _host_ctx
    from .mcp_server import server as mcp

    if await _refuse_unless_host(session, msg_id, msg_type):
        return
    if (
        not isinstance(payload, dict)
        or set(payload) != {"workspace_path", "pane_id"}
        or not _text(payload.get("workspace_path"), 4096)
        or not _text(payload.get("pane_id"), _MAX_ID)
    ):
        await session.send_json(make_error(msg_id, msg_type, "BAD_REQUEST", f"{msg_type} is malformed"))
        return
    closed = await mcp.cli_close_agent("", _host_ctx(), pane_id=payload["pane_id"])
    if closed.get("ok"):
        answer: dict[str, Any] = {"ok": True}
    else:
        answer = {
            "ok": False,
            "error": str(closed.get("error") or "the pane was not closed"),
            "error_code": str(closed.get("error_code") or "close-failed"),
        }
    await session.send_json(make_response(msg_id, msg_type, answer))


HANDLERS = {
    "plugins.ai_cli.open_agent": open_agent,
    "plugins.ai_cli.close_agent": close_agent,
}
