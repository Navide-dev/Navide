"""A browser page the user took over going back to its agent by itself.

The Electron Host decides when (src/main/plugins/webAutoReturn.ts). This side
tells it that the user sent the agent a message, one of the ways a page goes
back, and wakes an agent that stopped to wait for its page.
"""

from __future__ import annotations

import logging
from typing import Any

from . import agent_messaging
from .ipc import make_error, make_event, make_response

log = logging.getLogger(__name__)

RETURNED = "browser.returned"
USER_MESSAGE_EVENT = "browser.user_message"
#: Fixed words only: nothing of the page (its address, title or text) goes in.
NOTICE = ("The browser page the user had taken over is back with you. Look at the page first, then continue "
          "what you were doing. The user may have left something half filled in: do not submit what they "
          "typed unless they asked you to. If you have nothing left to do there, no reply is needed.")


async def user_messaged(pane_id: str) -> None:
    """The user sent ``pane_id``'s agent a message. Never raises."""
    from . import app

    try:
        await app.unicast_host(make_event(USER_MESSAGE_EVENT, {"pane_id": pane_id}))
    except Exception as err:  # noqa: BLE001 - the message itself is on its way
        log.warning("browser_return: could not tell the Host about a message: %s", err)


async def ws_returned(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """{pane_id} -> {ok, told}: wake the pane's agent unless it is working."""
    if not getattr(session, "host_authenticated", False):
        await session.send_json(make_error(msg_id, msg_type, "FORBIDDEN", "only the Navide Host can report this"))
        return
    pane_id = str(payload.get("pane_id") or "") if isinstance(payload, dict) else ""
    await session.send_json(make_response(msg_id, msg_type, {"ok": True, "told": await _wake(pane_id)}))


async def _wake(pane_id: str) -> bool:
    pane = agent_messaging.current(pane_id) if pane_id else None
    if pane is None or pane.offline or pane.busy:
        return False
    from .commander_swap import _host_ctx
    from .mcp_server import server as mcp

    try:
        result = await mcp.cli_send("", NOTICE, _host_ctx(), pane_id=pane.pane_id)
    except Exception as err:  # noqa: BLE001 - the page is back either way
        log.warning("browser_return: could not tell %s its page is back: %s", pane.pane_id, err)
        return False
    return bool(result.get("ok"))
