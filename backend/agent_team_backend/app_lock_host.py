"""Lock now from a paired phone, without a window: the request goes to the
Electron Host on its authenticated socket (src/main/app-lock-host.ts), which
runs the same lock the "Lock Now" menu item runs, and reads App Lock's state
for the phone's read-only rows. There is no unlock request."""

from __future__ import annotations

import secrets
from typing import TYPE_CHECKING, Any

from .ipc import make_error, make_event, make_response
from .pending_registry import TIMEOUT, PendingRegistry

if TYPE_CHECKING:
    from .app import Session

REQUEST_TYPE = "app.lock.request"
RESULT_TYPE = "app.lock.result"
ANSWER_TIMEOUT_S = 10.0

_pending: PendingRegistry[dict[str, Any]] = PendingRegistry()


async def request_lock() -> dict[str, Any]:
    """``{"ok": bool, "locked": bool}`` from the Host, or ``error: "no-host"``."""
    return await _ask({})


async def request_status() -> dict[str, Any]:
    """App Lock's state, read only: ``{"ok", "enabled", "idleMinutes",
    "lockOnScreenLock", "lockOnSuspend", "lockOnStart", "locked"}``, or
    ``error: "no-host"``."""
    return await _ask({"action": "status"})


async def _ask(extra: dict[str, Any]) -> dict[str, Any]:
    from . import app

    request_id = f"lock:{secrets.token_hex(16)}"
    future = _pending.register(request_id)
    try:
        if not await app.unicast_host(make_event(REQUEST_TYPE, {"request_id": request_id, **extra})):
            return {"ok": False, "error": "no-host"}
        answer = await _pending.wait(request_id, future, timeout=ANSWER_TIMEOUT_S)
    finally:
        _pending.discard(request_id)
    if answer is TIMEOUT or not isinstance(answer, dict):
        return {"ok": False, "error": "no-host"}
    return answer


async def handle_result(session: "Session", msg_id: str, msg_type: str, payload: dict) -> None:
    """``app.lock.result`` from the Host: wake the request waiting on it."""
    if not getattr(session, "host_authenticated", False):
        await session.send_json(make_error(msg_id, msg_type, "UNAUTHORIZED", "Host session is not authenticated"))
        return
    request_id = payload.get("request_id") if isinstance(payload, dict) else None
    response = payload.get("response") if isinstance(payload, dict) else None
    if not isinstance(request_id, str) or not isinstance(response, dict):
        await session.send_json(make_error(msg_id, msg_type, "BAD_REQUEST", f"{msg_type} is malformed"))
        return
    await session.send_json(make_response(msg_id, msg_type, {"delivered": _pending.resolve(request_id, response)}))
