"""The "Marketplace trust refresh" switch, which main owns.

Main keeps it in ``userData/marketplace-settings.json`` and runs the 15-minute
refresh itself (src/main/marketplace-trust-refresh.ts). The settings registry
reads and writes it the way the updater settings are reached
(channels/app_update.py request_updater): ``marketplace.trust_refresh.request``
``{request_id, action: "get" | "set", enabled?}`` on the Host socket, answered
by ``marketplace.trust_refresh.result`` ``{request_id, response: {ok, enabled}}``.
"""

from __future__ import annotations

import secrets
from typing import TYPE_CHECKING, Any

from .ipc import make_error, make_event, make_response
from .pending_registry import TIMEOUT, PendingRegistry

if TYPE_CHECKING:
    from .app import Session

REQUEST_TYPE = "marketplace.trust_refresh.request"
RESULT_TYPE = "marketplace.trust_refresh.result"
TIMEOUT_S = 10.0

_pending: PendingRegistry[dict[str, Any]] = PendingRegistry()


class HostUnavailable(ValueError):
    """No Host session answered."""


async def request(action: str, enabled: bool | None = None) -> bool:
    """The switch's value after ``action``; raises HostUnavailable without a
    Host, ValueError when main refused."""
    from . import app

    request_id = f"trust-refresh:{secrets.token_hex(16)}"
    payload: dict[str, Any] = {"request_id": request_id, "action": action}
    if enabled is not None:
        payload["enabled"] = enabled
    future = _pending.register(request_id)
    try:
        if not await app.unicast_host(make_event(REQUEST_TYPE, payload)):
            raise HostUnavailable("Navide Host is not connected")
        answer = await _pending.wait(request_id, future, timeout=TIMEOUT_S)
    finally:
        _pending.discard(request_id)
    if answer is TIMEOUT or not isinstance(answer, dict):
        raise HostUnavailable("Navide Host is not connected")
    if answer.get("ok") is not True or not isinstance(answer.get("enabled"), bool):
        raise ValueError(f"Navide could not {action} the marketplace trust refresh")
    return answer["enabled"]


async def handle_result(session: "Session", msg_id: str, msg_type: str, payload: dict) -> None:
    """main's answer: wake the request waiting on it."""
    if not getattr(session, "host_authenticated", False):
        await session.send_json(make_error(msg_id, msg_type, "UNAUTHORIZED", "Host session is not authenticated"))
        return
    request_id = payload.get("request_id") if isinstance(payload, dict) else None
    response = payload.get("response") if isinstance(payload, dict) else None
    if not isinstance(request_id, str) or not isinstance(response, dict):
        await session.send_json(make_error(msg_id, msg_type, "BAD_REQUEST", f"{msg_type} is malformed"))
        return
    await session.send_json(make_response(msg_id, msg_type, {"delivered": _pending.resolve(request_id, response)}))
