"""The window's model chip under a Formatted pane's input box: what the pane
can switch to, and the switch itself. Main windows only; the switch is
cli_set_model's (pane_model_tool.switch_pane_model), audited as from the user."""

from __future__ import annotations

import asyncio
from typing import Any

from .ipc import make_error, make_response


async def pane_model_options(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """The pane's current model and effort and what the chip offers, named as the
    chat's /model names them (model_menu.model_label). For claude, in turn: the rows
    its /model picker listed when last read (the chip never opens the picker
    itself), else its families with the versions known; for any other CLI the
    models this workspace's panes of that CLI used (`listed` false: the chip also
    takes a typed name) followed by the ones the CLI lists itself (`offered`
    true then). `label` is "" on the default, which `default_label` then
    names after the model the pane answered on ("" when it has not yet)."""
    from . import agent_messaging
    from .channels import model_menu
    from .cli_vendors import registry
    from .commander_ws import _refuse_unless_main
    from .mcp_server import pane_model_tool

    if await _refuse_unless_main(session, msg_id, msg_type):
        return
    pane_id = str(payload.get("pane_id") or "")
    if agent_messaging.current(pane_id) is None:
        await session.send_json(make_error(msg_id, msg_type, "NOT_FOUND", "no such pane"))
        return
    info = await asyncio.to_thread(pane_model_tool.pane_model_info, pane_id)
    agent = str(info.get("agent_key") or "")
    current = str(info.get("model") or "")
    running = str(info.get("running") or "")
    known = list(info.get("known") or [])
    offered = list(info.get("offered") or [])
    models = (agent == "claude" and model_menu.picker_rows(agent)) or model_menu.model_options(
        agent, current, known, running=running, offered=offered)
    on_default = not current or current.lower() == "default"
    await session.send_json(make_response(msg_id, msg_type, {
        "agent_key": agent,
        "model": current,
        "label": "" if on_default else model_menu.model_label(agent, current, [running, *known]),
        "default_label": model_menu.model_label(agent, running) if on_default and running else "",
        "current": model_menu.current_row(models, current, running) if agent == "claude" else current,
        "effort": str(info.get("effort") or ""),
        "supports_model": bool(info.get("supports_model")) and agent != "terminal",
        "efforts": list(info.get("efforts") or []),
        "models": [{"id": m, "label": label} for m, label in models],
        "listed": agent == "claude",
        # Some rows come from the CLI's own model list, not only from this workspace.
        "offered": bool(offered) and agent != "claude",
        # A switch restarts the pane: the menu says so (VendorSpec.live_model_switch).
        "restarts": not (spec := registry.VENDORS.get(agent)) or not spec.live_model_switch,
    }))


async def pane_set_model(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """Switch one pane's model. A refusal is an answer ({ok: false, error,
    error_code, hold?}), not an error."""
    from . import agent_messaging
    from .commander_ws import _refuse_unless_main
    from .mcp_server import pane_model_tool

    if await _refuse_unless_main(session, msg_id, msg_type):
        return
    pane = agent_messaging.current(str(payload.get("pane_id") or ""))
    if pane is None:
        await session.send_json(make_error(msg_id, msg_type, "NOT_FOUND", "no such pane"))
        return
    model = str(payload.get("model") or "").strip()
    effort = str(payload.get("effort") or "").strip()
    result: dict[str, Any]
    if not model:
        result = {"ok": False, "error": "a model is required", "error_code": "model-required"}
    elif pane.agent_key == "terminal":
        result = {"ok": False, "error": "a terminal pane has no model", "error_code": "not-agent-pane"}
    else:
        result = await pane_model_tool.switch_pane_model(
            pane, model, effort, caller=None, who="user", source="user",
        )
    await session.send_json(make_response(msg_id, msg_type, result))


HANDLERS = {
    "pane.model_options": pane_model_options,
    "pane.set_model": pane_set_model,
}
