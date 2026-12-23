"""change_request_status: where a change waiting for the user stands.

A change tool that went through the shared gate (change_gate) without an
instruction from the user answers {status: "pending_confirmation",
request_id}; this tool tells the agent what the user decided.

Registered on the core server by the import at the end of server.py.
"""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import Context

from agent_team_backend import change_gate

from . import server as core


@core.server.tool()
async def change_request_status(request_id: str, ctx: Context, wait_s: float = 0) -> dict[str, Any]:
    """Where a change waiting for the user's confirmation stands.

    `request_id` is what a change tool answered with status
    "pending_confirmation"; `wait_s` (at most 60) waits for it to settle.
    Returns {ok, request_id, kind, summary, items, status, result, error,
    created_at, expires_at}: status is pending, completed (the user confirmed;
    `items` shows which ones they ticked, `result` what happened to each),
    rejected, failed or expired. Only the pane that asked can read it; a
    backend restart forgets every request.
    """
    try:
        caller = core._resolve_caller(ctx)
    except core.CallerUnknown as err:
        return {"ok": False, "error": str(err), "error_code": "caller-unknown"}
    record = await change_gate.wait(str(request_id or ""), wait_s)
    mine = caller.pane_id if caller.kind == "pane" else ""
    if record is None:
        from agent_team_backend.db_executor import run_in_db_thread

        past = await run_in_db_thread(change_gate.settled, str(request_id or ""), mine)
        if past is not None:
            return {"ok": True, **past}
    if record is None or (record["requester"].get("pane_id") or "") != mine:
        return {"ok": False, "error_code": "unknown-request",
                "error": "no request with that id is yours: it may be too old to be remembered, "
                         "or it was not one you made"}
    view = {k: v for k, v in record.items() if k not in ("requester", "instruction")}
    if view["status"] == "deciding":
        view["status"] = "pending"
    return {"ok": True, **view}
