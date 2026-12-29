"""The window's own entrance to an in-place CLI switch (pane menu, commander
page). Main windows only; the switch is pane_cli_switch's."""

from __future__ import annotations

import asyncio
from typing import Any

from .ipc import make_error, make_event, make_response

HANDOFF_STATES = frozenset({
    "waiting", "stopped", "starting", "sent", "unverified", "failed", "restored", "undelivered", "not-back",
    "not-back-unsure"})


async def pane_switch_cli_options(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """The CLIs a pane can move to and the accounts by id and name. A CLI
    this machine does not have is listed last, with installed: false (a
    switch to it can only fail); one not yet known either way counts as
    installed, like the + menu's badge. A pane that can still go back to an
    ACP-only CLI has that one too, after the other installed ones."""
    from . import commander_swap, pane_cli_switch
    from .commander_ws import _refuse_unless_main

    if await _refuse_unless_main(session, msg_id, msg_type):
        return
    labels = await asyncio.to_thread(commander_swap._vendor_labels)
    missing = await asyncio.to_thread(commander_swap._missing_clis)
    agents = commander_swap._agent_rows(labels, missing)
    way_back = pane_cli_switch.way_back_label(str(payload.get("pane_id") or ""))
    if way_back:
        at = next((i for i, a in enumerate(agents) if not a["installed"]), len(agents))
        agents[at:at] = commander_swap._agent_rows(way_back, missing)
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

    async def on_asking(asking: bool) -> None:
        await session.send_json(make_event("pane.switch_cli_asking", {"pane_id": payload.get("pane_id"), "asking": asking}))

    result = await pane_cli_switch.switch_pane_cli(
        pane, str(payload.get("agent_key") or ""), account_id=str(payload.get("account_id") or ""),
        caller=None, who="user", source="user", on_asking=on_asking,
    )
    await session.send_json(make_response(msg_id, msg_type, result))


async def pane_switch_cli_cancel(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """The user calls a switch off while the old CLI writes its handoff.
    {ok: false}: too late, the switch is under way."""
    from . import agent_messaging, pane_cli_switch
    from .commander_ws import _refuse_unless_main

    if await _refuse_unless_main(session, msg_id, msg_type):
        return
    pane = agent_messaging.current(str(payload.get("pane_id") or ""))
    await session.send_json(make_response(msg_id, msg_type, {"ok": pane is not None and pane_cli_switch.cancel(pane.pane_id)}))


async def pane_handoff_state(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """A switched pane's handoff, after the switch answered "waiting"."""
    from . import agent_messaging, pane_cli_switch
    from .commander_ws import _refuse_unless_main

    if await _refuse_unless_main(session, msg_id, msg_type):
        return
    state = str(payload.get("state") or "")
    if state not in HANDOFF_STATES:
        await session.send_json(make_error(msg_id, msg_type, "BAD_REQUEST", "unknown handoff state"))
        return
    pane = agent_messaging.current(str(payload.get("pane_id") or ""))
    if pane is None:
        await session.send_json(make_error(msg_id, msg_type, "NOT_FOUND", "no such pane"))
        return
    await session.send_json(make_response(msg_id, msg_type, {"ok": True}))
    await pane_cli_switch.handoff_state(pane, state, screen=str(payload.get("screen") or ""),
                                        withheld=payload.get("withheld") is True,
                                        approval=str(payload.get("approval") or ""),
                                        came_from=str(payload.get("came_from") or ""))


HANDLERS = {
    "pane.handoff_state": pane_handoff_state,
    "pane.switch_cli_options": pane_switch_cli_options,
    "pane.switch_cli": pane_switch_cli,
    "pane.switch_cli_cancel": pane_switch_cli_cancel,
}
