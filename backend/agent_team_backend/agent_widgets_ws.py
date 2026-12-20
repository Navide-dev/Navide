"""The windows' ``agent_widgets.*`` messages: what the account window's Phones
page shows about the agent widgets on this computer."""

from __future__ import annotations

from typing import Any

from .agent_widgets import service
from .ipc import make_response


async def ws_summary(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """``{enabled, count}``: the publishing switch and how many widgets are live."""
    listed = await service.list_widgets()
    await session.send_json(make_response(msg_id, msg_type, {
        "ok": True, "enabled": listed["enabled"], "count": len(listed["widgets"])}))


HANDLERS = {
    "agent_widgets.summary": ws_summary,
}
