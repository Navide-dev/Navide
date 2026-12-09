"""The window's own entrance to an in-place CLI switch (pane menu, commander
page). Main windows only; the switch is pane_cli_switch's."""

from __future__ import annotations

import asyncio
from typing import Any

from .ipc import make_error, make_response


async def pane_switch_cli_options(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """The CLIs a pane can move to and the accounts by id and name. A CLI
    this machine does not have is listed last, with installed: false (a
    switch to it can only fail); one not yet known either way counts as
    installed, like the + menu's badge."""
    from . import commander_swap, onboarding_deps
    from .commander_ws import _refuse_unless_main

    if await _refuse_unless_main(session, msg_id, msg_type):
        return
    labels = await asyncio.to_thread(commander_swap._vendor_labels)
    deps = (await asyncio.to_thread(onboarding_deps.quick_status)).get("deps") or []
    missing = {d.get("id") for d in deps if d.get("group") == "agent_cli" and d.get("status") == "missing"}
    order = commander_swap._AGENT_ORDER
    agents = [{"agent_key": k, "label": v, "installed": k not in missing}
              for k, v in sorted(labels.items(), key=lambda kv: (kv[0] in missing, order.get(kv[0], 99), kv[0]))]
    accounts = await asyncio.to_thread(commander_swap._accounts)
    await session.send_json(make_response(msg_id, msg_type, {"agents": agents, "accounts": accounts}))


async def pane_switch_cli(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """Switch one pane to another CLI in place. A refusal is an answer
    ({ok: false, error, error_code, restored?}), not an error."""
    from . import agent_messaging, pane_cli_switch
    from .commander_ws import _refuse_unless_main

    if await _refuse_unless_main(session, msg_id, msg_type):
        return
    pane = agent_messaging.current(str(payload.get("pane_id") or ""))
    if pane is None:
        await session.send_json(make_error(msg_id, msg_type, "NOT_FOUND", "no such pane"))
        return
    result = await pane_cli_switch.switch_pane_cli(
        pane, str(payload.get("agent_key") or ""), account_id=str(payload.get("account_id") or ""),
        caller=None, who="user", source="user",
    )
    await session.send_json(make_response(msg_id, msg_type, result))


HANDLERS = {
    "pane.switch_cli_options": pane_switch_cli_options,
    "pane.switch_cli": pane_switch_cli,
}
