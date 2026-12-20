"""Read-only settings state that lives only in the Electron Host: whether
agents may control the browser, and how many Navide plugins hold which
permissions. The request goes to the Host on its authenticated socket
(src/main/settings-state-host.ts); only switches and counts come back, never
plugin ids, shell executables or paths."""

from __future__ import annotations

import secrets
from typing import TYPE_CHECKING, Any

from .ipc import make_error, make_event, make_response
from .pending_registry import TIMEOUT, PendingRegistry

if TYPE_CHECKING:
    from .app import Session

REQUEST_TYPE = "app.settings_state.request"
RESULT_TYPE = "app.settings_state.result"
ANSWER_TIMEOUT_S = 10.0

_pending: PendingRegistry[dict[str, Any]] = PendingRegistry()


async def request_state() -> dict[str, Any]:
    """``{"ok": True, "browser": {...}, "plugins": {...}}`` from the Host, or
    ``error: "no-host"`` when no Host answers in time."""
    from . import app

    request_id = f"state:{secrets.token_hex(16)}"
    future = _pending.register(request_id)
    try:
        if not await app.unicast_host(make_event(REQUEST_TYPE, {"request_id": request_id})):
            return {"ok": False, "error": "no-host"}
        answer = await _pending.wait(request_id, future, timeout=ANSWER_TIMEOUT_S)
    finally:
        _pending.discard(request_id)
    if answer is TIMEOUT or not isinstance(answer, dict):
        return {"ok": False, "error": "no-host"}
    return answer


async def handle_result(session: "Session", msg_id: str, msg_type: str, payload: dict) -> None:
    """``app.settings_state.result`` from the Host: wake the request waiting on it."""
    if not getattr(session, "host_authenticated", False):
        await session.send_json(make_error(msg_id, msg_type, "UNAUTHORIZED", "Host session is not authenticated"))
        return
    request_id = payload.get("request_id") if isinstance(payload, dict) else None
    response = payload.get("response") if isinstance(payload, dict) else None
    if not isinstance(request_id, str) or not isinstance(response, dict):
        await session.send_json(make_error(msg_id, msg_type, "BAD_REQUEST", f"{msg_type} is malformed"))
        return
    await session.send_json(make_response(msg_id, msg_type, {"delivered": _pending.resolve(request_id, response)}))
