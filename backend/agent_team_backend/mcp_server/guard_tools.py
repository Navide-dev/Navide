"""guard_rules_change (0.2.57 item 46b): an agent changes Guard's rules the
way Settings → Security does, never the Guard switch itself.

Each action is one of Settings' own requests (guard/ws_api.py). One that makes
Guard stricter is written at once. One that loosens it (the requests that
need the window's confirmation there) goes through the change gate as
``guard_allow.<action>``: at once on the user's instruction, otherwise the
user confirms it; the backend then makes it through the same request.

Registered on the core server by the import at the end of server.py, last,
so the tools/list order before it stays unchanged.
"""

from __future__ import annotations

import hashlib
from typing import Any, Literal

from mcp.server.fastmcp import Context

from . import server as core
from .ui_parity_tools import _caller, _gated

GuardAction = Literal["rules.add", "rules.remove", "terminal.set_category", "add_pattern", "remove_pattern",
                      "add_exemption", "builtin.set_level", "branches.remove"]

#: Each action's request in guard/ws_api.py. guard.set_enabled is not one.
_REQUESTS = {
    "rules.add": "guard.rules.add",
    "rules.remove": "guard.rules.remove",
    "terminal.set_category": "guard.terminal.set_category",
    "add_pattern": "guard.terminal.add_pattern",
    "remove_pattern": "guard.terminal.remove_pattern",
    "add_exemption": "guard.terminal.add_exemption",
    "builtin.set_level": "guard.builtin.set_level",
    "branches.remove": "guard.branches.remove",
}


def _payload(action: str, kind: str, pattern: str, level: str, note: str, id: str, enabled: bool | None,
             rule: str, name: str) -> dict[str, Any]:
    if action == "rules.add":
        return {"kind": kind, "pattern": pattern, "level": level or "critical", "note": note}
    if action in ("rules.remove", "remove_pattern"):
        return {"id": id}
    if action == "terminal.set_category":
        return {"id": id, "enabled": enabled}
    if action == "add_pattern":
        return {"kind": kind, "pattern": pattern}
    if action == "add_exemption":
        return {"rule": rule, "pattern": pattern}
    if action == "builtin.set_level":
        return {"id": id, "level": level}
    return {"name": name}


def _label(action: str, payload: dict[str, Any]) -> str:
    """What the card shows for the change: the rule, pattern or branch."""
    from agent_team_backend.guard import runtime

    store = runtime.store()
    try:
        if action == "rules.remove":
            return str((store.rule_get(int(payload["id"])) or {}).get("pattern") or payload["id"])
        if action == "remove_pattern":
            return str((store.terminal_pattern(int(payload["id"])) or {}).get("pattern") or payload["id"])
    except (TypeError, ValueError):
        return str(payload.get("id"))
    if action in ("rules.add", "add_pattern"):
        return str(payload.get("pattern") or "")
    if action == "add_exemption":
        return f"{payload.get('rule')}: {payload.get('pattern')}"
    if action == "builtin.set_level":
        return f"{payload.get('id')} → {payload.get('level')}"
    if action == "terminal.set_category":
        return str(payload.get("id") or "")
    return str(payload.get("name") or "")


@core.server.tool()
async def guard_rules_change(action: GuardAction, ctx: Context, reason: str = "", user_instruction: str = "",
                             kind: str = "", pattern: str = "", level: str = "", note: str = "", id: str = "",
                             enabled: bool | None = None, rule: str = "", name: str = "") -> dict:
    """Change one of Guard's rules, as Settings → Security does. It never turns
    Guard on or off: that is guard.enabled (settings_set), switched only on
    this computer.

    action and its arguments:
    - "rules.add": kind "allow" or "deny", pattern, level ("critical" or
      "high", for deny), note.
    - "rules.remove": id (a rule's id, from Settings or guard rules).
    - "terminal.set_category": id (a terminal check category), enabled.
    - "add_pattern": kind "block" or "allow", pattern (a terminal command
      prefix).
    - "remove_pattern": id (a terminal pattern's id).
    - "add_exemption": rule (a terminal rule that can be exempted), pattern.
    - "builtin.set_level": id (a built-in rule), level "critical", "high" or
      "normal".
    - "branches.remove": name (a protected branch).

    A change that makes Guard stricter (a deny rule, a block pattern, a
    category on, a higher level) is written at once: {ok, status:
    "applied"}. One that loosens it (an allow rule or pattern, an exemption,
    a category off, a lower level, removing a deny rule, a block pattern or a
    protected branch) goes to the user: with `user_instruction` (the receipt
    of the user's own instruction asking for it) it is made at once, {ok,
    status: "executed", results}; otherwise {ok, status:
    "pending_confirmation", request_id}, which change_request_status
    follows. `reason` is shown to the user. Ask the user first.

    error_code "invalid-value" (with error) means Guard refused the
    arguments; nothing changed.
    """
    from agent_team_backend.db_executor import run_in_db_thread
    from agent_team_backend.guard import ws_api

    msg_type = _REQUESTS.get(str(action))
    if msg_type is None:
        return {"ok": False, "error_code": "unknown-action", "error": f"action must be one of {', '.join(_REQUESTS)}"}
    caller, failure = _caller(ctx)
    if failure is not None:
        return failure
    payload = _payload(action, kind, pattern, level, note, id, enabled, rule, name)
    try:
        result = await run_in_db_thread(ws_api._dispatch, msg_type, payload)  # noqa: SLF001
    except ws_api.ConfirmationRequired:
        pass
    except ValueError as err:
        return {"ok": False, "error_code": "invalid-value", "error": str(err)}
    else:
        if not result.get("ok"):
            return {"ok": False, "error_code": "invalid-value", "error": str(result.get("error") or "")}
        return {"ok": True, "status": "applied"}

    async def apply_one() -> dict[str, Any]:
        out = await run_in_db_thread(lambda: ws_api._dispatch(msg_type, payload, confirmed=True))  # noqa: SLF001
        return {"ok": bool(out.get("ok")), **({} if out.get("ok") else {"error": str(out.get("error") or "")})}

    label = _label(action, payload)
    target = {"id": f"{action}:{hashlib.sha256(label.encode()).hexdigest()[:16]}", "label": label}
    return await _gated(caller, f"guard_allow.{action}", reason or f"{action} {label}", target, "",
                        user_instruction, apply_one)
