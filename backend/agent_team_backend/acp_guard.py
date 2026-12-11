"""Navide Guard for an ACP pane's permission requests.

A terminal pane's tool calls reach Guard through each vendor's PreToolUse
hook (guard_hooks); an ACP agent asks the client instead
(session/request_permission). This judges that request with the same engine
and the same normalisation, so a call Guard refuses in a terminal pane is
refused in an ACP pane too:

- deny: answered for the person, with the request's reject option (or
  "cancelled" when it offers none); the pane is told why.
- ask: shown to the person as usual, with Guard's reason beside it.
- allow (or Guard off): shown as usual. Guard only adds friction; it never
  answers yes for the person (guard_hooks.render reads "allow" the same way).

Fail-open, as for a local terminal pane: Guard failing or running past its
budget shows the request as usual and announces the failure.

Only ACP panes call this; the terminal panes' hooks are not touched.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any

from . import guard_hooks

log = logging.getLogger("agent_team_backend.acp_guard")

# ACP ToolKind -> a tool name guard_hooks.normalise grades the same way it
# grades a terminal CLI's tool of that name.
_KIND_TOOL = {
    "execute": "bash",
    "edit": "write",
    "delete": "write",
    "move": "write",
    "read": "read",
}

_ACTION_RANK = {"allow": 0, "ask": 1, "deny": 2}


@dataclass(frozen=True)
class Verdict:
    action: str  # allow | ask | deny
    reason: str  # "" for allow
    # The deciding rules' ids: the pane words its own short notice from them
    # (the reason above names full paths and stays for the log).
    rules: tuple[str, ...] = ()


ALLOW = Verdict("allow", "")


def neutral_payload(tool_call: Any) -> dict[str, Any]:
    """The request's toolCall as the {tool_name, tool_input} a hook payload
    carries, for guard_hooks.normalise: the kind picks the tool, rawInput is
    its input, and the paths the call names (locations) are added to it."""
    call = tool_call if isinstance(tool_call, dict) else {}
    raw = call.get("rawInput")
    tool_input: dict[str, Any] = dict(raw) if isinstance(raw, dict) else {}
    kind = str(call.get("kind") or "")
    name = _KIND_TOOL.get(kind) or str(call.get("title") or kind or "other")
    locations = [
        str(loc["path"]) for loc in call.get("locations") or []
        if isinstance(loc, dict) and isinstance(loc.get("path"), str) and loc["path"]
    ]
    if locations and not any(tool_input.get(k) for k in ("file_path", "path", "paths")):
        tool_input["paths"] = locations
    return {"tool_name": name, "tool_input": tool_input}


def _decide(pane_id: str, vendor: str, payload: dict[str, Any], cwd: str) -> Verdict:
    from . import guard

    strictest: Verdict = ALLOW
    # "acp": not a vendor whose payload has its own field names (copilot, kiro).
    for tool, tool_input in guard_hooks.normalise("acp", payload):
        decision = guard.evaluate(
            pane_id=pane_id, vendor=vendor, tool=tool, tool_input=tool_input,
            cwd=cwd, workspace=cwd, source="local",
        )
        if _ACTION_RANK.get(decision.action, 0) > _ACTION_RANK.get(strictest.action, 0):
            strictest = Verdict(decision.action, f"Navide Guard: {decision.reason}", tuple(decision.rule_ids))
    return strictest


async def check(*, pane_id: str, vendor: str, cwd: str, tool_call: Any) -> Verdict:
    """Guard's verdict on one permission request; ALLOW when Guard fails."""
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(_decide, pane_id, vendor, neutral_payload(tool_call), cwd),
            timeout=guard_hooks.EVALUATE_BUDGET_S,
        )
    except Exception as err:  # noqa: BLE001 - fail-open, as for a local terminal pane
        log.warning("guard acp permission failed open for pane %r: %r", pane_id, err)
        why = (
            f"no decision within {guard_hooks.EVALUATE_BUDGET_S:g}s"
            if isinstance(err, (TimeoutError, asyncio.TimeoutError)) else repr(err)
        )
        guard_hooks._announce_failure(pane_id, f"Navide Guard error, allowed: {why}")  # noqa: SLF001
        return ALLOW


def reject_option(options: Any) -> str | None:
    """The option that refuses this call once (else always), or None."""
    listed = [o for o in options or [] if isinstance(o, dict) and o.get("optionId") is not None]
    for kind in ("reject_once", "reject_always"):
        for option in listed:
            if option.get("kind") == kind:
                return str(option["optionId"])
    return None
