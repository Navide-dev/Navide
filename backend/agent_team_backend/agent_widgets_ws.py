"""The windows' ``agent_widgets.*`` messages: what the account window's Phones
page shows about the agent widgets on this computer, and the recovery code.

The recovery messages answer only a connection that proved it is a Navide
window: the code is the account's root key in the user's hands, so no plugin
or other local client may read, replace or try it.
"""

from __future__ import annotations

import logging
from typing import Any

from .agent_widgets import keys, recovery, service
from .agent_widgets.relay import RelayError, current_relay
from .ipc import make_error, make_response

log = logging.getLogger(__name__)


async def ws_summary(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """``{enabled, count, recoveryPending}``: the publishing switch, how many
    widgets are live, and whether a new recovery code waits to be confirmed."""
    listed = await service.list_widgets()
    await session.send_json(make_response(msg_id, msg_type, {
        "ok": True, "enabled": listed["enabled"], "count": len(listed["widgets"]),
        "recoveryPending": recovery.pending_recovery_code() is not None}))


async def _refuse(session: Any, msg_id: str, msg_type: str, code: str, message: str) -> None:
    await session.send_json(make_error(msg_id, msg_type, code, message))


async def _window_only(session: Any, msg_id: str, msg_type: str) -> bool:
    if getattr(session, "navide_window", False):
        return True
    await _refuse(session, msg_id, msg_type, "UNAUTHORIZED", "only a Navide window may do this")
    return False


async def ws_recovery_pending(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """``{code, createdAt}`` of a new code the user has not confirmed, or
    ``{code: null}``; ``elsewhere`` {deviceId, name, at} when another
    computer's new code waits instead (null otherwise); ``available`` whether
    a code can be entered or replaced at all (the account has widget keys),
    null when that cannot be told now (not linked, or no answer)."""
    if not await _window_only(session, msg_id, msg_type):
        return
    held = recovery.pending_recovery_code()
    out: dict[str, Any] = {"ok": True, "code": None}
    if held is not None:
        out = {"ok": True, "code": recovery.format_code(held["code"]), "createdAt": held["createdAt"]}
    out["elsewhere"] = await keys.recovery_elsewhere()
    out["available"] = keys.recovery_available()
    await session.send_json(make_response(msg_id, msg_type, out))


async def ws_recovery_confirm(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """``{last4}``: the user wrote the code down; erases it when the last four match."""
    if not await _window_only(session, msg_id, msg_type):
        return
    last4 = payload.get("last4") if isinstance(payload, dict) else None
    confirmed = recovery.confirm_recovery_code(last4)
    if confirmed:
        await keys.recovery_confirmed()
    await session.send_json(make_response(msg_id, msg_type, {"ok": True, "confirmed": confirmed}))


async def ws_recovery_join(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """``{code}``: join the account's widget keys with the recovery code."""
    if not await _window_only(session, msg_id, msg_type):
        return
    relay = current_relay()
    if relay is None:
        await _refuse(session, msg_id, msg_type, "no_relay", "this computer is not linked")
        return
    code = payload.get("code") if isinstance(payload, dict) else None
    try:
        joined = await keys.join_with_code(relay, code)
    except recovery.BadRecoveryCode:
        await _refuse(session, msg_id, msg_type, "bad_code", "not a recovery code")
    except recovery.WrongRecoveryCode:
        await _refuse(session, msg_id, msg_type, "wrong_code", "the recovery code does not match")
    except recovery.NoAccountRecovery:
        await _refuse(session, msg_id, msg_type, "no_recovery", "the account has no recovery code yet")
    except ValueError as exc:
        log.warning("agent widgets: joining with the recovery code failed (%s)", type(exc).__name__)
        await _refuse(session, msg_id, msg_type, "bad_keys", "the account's keys do not check out")
    except RelayError as exc:
        log.warning("agent widgets: joining with the recovery code failed (%s)", type(exc).__name__)
        await _refuse(session, msg_id, msg_type, "relay_error", "joining failed")
    else:
        await session.send_json(make_response(msg_id, msg_type, {"ok": True, "ke": joined.ke}))


async def ws_recovery_replace(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """A new recovery code: the old one stops working. Answers the new code,
    which also waits for confirmation (``agent_widgets.recovery.pending``)."""
    if not await _window_only(session, msg_id, msg_type):
        return
    relay = current_relay()
    if relay is None:
        await _refuse(session, msg_id, msg_type, "no_relay", "this computer is not linked")
        return
    try:
        code = await keys.replace_recovery(relay)
    except keys.NeedsRecoveryCode:
        await _refuse(session, msg_id, msg_type, "needs_recovery_code", "join with the recovery code first")
    except recovery.RecoveryChanged:
        await _refuse(session, msg_id, msg_type, "recovery_changed",
                      "another computer just replaced the recovery code")
    except ValueError as exc:
        log.warning("agent widgets: replacing the recovery code failed (%s)", type(exc).__name__)
        await _refuse(session, msg_id, msg_type, "bad_keys", "the account's keys do not check out")
    except RelayError as exc:
        log.warning("agent widgets: replacing the recovery code failed (%s)", type(exc).__name__)
        await _refuse(session, msg_id, msg_type, "relay_error", "replacing failed")
    else:
        await session.send_json(make_response(msg_id, msg_type, {"ok": True, "code": recovery.format_code(code)}))


HANDLERS = {
    "agent_widgets.summary": ws_summary,
    "agent_widgets.recovery.pending": ws_recovery_pending,
    "agent_widgets.recovery.confirm": ws_recovery_confirm,
    "agent_widgets.recovery.join": ws_recovery_join,
    "agent_widgets.recovery.replace": ws_recovery_replace,
}
