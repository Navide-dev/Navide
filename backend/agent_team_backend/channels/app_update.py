"""Restart-to-update from the owner's chat.

Main pushes the in-app updater's state on the Host socket (``app.update.state``) whenever
it changes and when the session registers. Once an update is downloaded, the main bot's
direct chats are told once per version, with a button. Pressing it, typing ``/update``, or
replying with the approval word shortly after that notice asks main to run the same
install the in-app "Restart to update" button runs (``app.update_install.request``).
Only the owner's direct chats can ask (manager._from_owner_chat); there is no MCP tool.

Before the install the request is remembered on disk, so the relaunched app's first state
push can report the new version. An install that did not take the app down (a window
kept it from closing) comes back as ``app.update_install.abandoned`` with the windows'
titles, and the chat is told which one.
"""

from __future__ import annotations

import json
import logging
import secrets
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..ipc import make_error, make_event, make_response
from ..pending_registry import TIMEOUT, PendingRegistry

if TYPE_CHECKING:
    from ..app import Session

log = logging.getLogger(__name__)

STATE_TYPE = "app.update.state"
REQUEST_TYPE = "app.update_install.request"
RESULT_TYPE = "app.update_install.result"
ABANDONED_TYPE = "app.update_install.abandoned"

#: How long the Host gets to accept an install request.
ANSWER_TIMEOUT_S = 10.0
#: How long after the "update downloaded" notice the bare approval word installs.
APPROVAL_WINDOW_S = 30 * 60
#: A remembered request older than this is dropped instead of reported.
REPORT_MAX_AGE_S = 24 * 3600

#: The bare approval word in each Navide language; the zh-TW word is accepted in all.
APPROVE_WORDS = {
    "zh-TW": "核准", "en-US": "approve", "ja-JP": "承認", "zh-CN": "批准", "ko-KR": "승인",
    "es-ES": "aprobar", "fr-FR": "approuver", "de-DE": "genehmigen", "pt-BR": "aprovar",
    "ru-RU": "одобрить", "vi-VN": "duyệt",
}

_pending: PendingRegistry[dict[str, Any]] = PendingRegistry()
_state: dict[str, Any] | None = None
#: When the ready notice for the current download went out (monotonic), or None.
_notified_at: float | None = None


def _file() -> Path:
    from ..applog import app_data_dir

    return app_data_dir() / "app-update.json"


def _read() -> dict[str, Any]:
    try:
        data = json.loads(_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(data: dict[str, Any]) -> None:
    try:
        path = _file()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        tmp.replace(path)
    except OSError as exc:
        log.warning("app update: could not save %s: %s", _file().name, exc)


def current_state() -> dict[str, Any] | None:
    """The updater state main last pushed, or None while no Host has pushed one."""
    return dict(_state) if _state is not None else None


def is_approval(text: str, lang: str) -> bool:
    """Whether ``text`` is the bare approval word and a ready notice went out recently
    for the update that is still downloaded."""
    word = (text or "").strip().lower()
    if word not in {APPROVE_WORDS["zh-TW"], APPROVE_WORDS.get(lang, "")}:
        return False
    if _notified_at is None or time.monotonic() - _notified_at > APPROVAL_WINDOW_S:
        return False
    return bool(_state and _state.get("status") == "downloaded")


def remember_request(from_version: str) -> None:
    """Note that the chat asked for an install from ``from_version``, for the report
    after the relaunch."""
    data = _read()
    data["report"] = {"from_version": from_version, "at": time.time()}
    _write(data)


def forget_request() -> None:
    data = _read()
    if data.pop("report", None) is not None:
        _write(data)


async def request_install() -> dict[str, Any]:
    """Ask the Host to restart to update. ``{"ok": bool, "state": {...}?}``;
    ``error: "no-host"`` when no Host is connected or it did not answer."""
    from .. import app

    request_id = f"update:{secrets.token_hex(16)}"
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


def _authenticated(session: "Session") -> bool:
    return bool(getattr(session, "host_authenticated", False))


async def _on_state(state: dict[str, Any]) -> None:
    global _notified_at
    from . import get_manager

    manager = get_manager()
    status = state.get("status")
    current = str(state.get("currentVersion") or "")
    data = _read()
    report = data.get("report")
    if isinstance(report, dict):
        too_old = time.time() - float(report.get("at") or 0) > REPORT_MAX_AGE_S
        if current and current != report.get("from_version") and not too_old:
            if manager is not None:
                await manager.notify_owner("update_done", version=current)
            data.pop("report", None)
            _write(data)
        elif too_old:
            data.pop("report", None)
            _write(data)
    if status != "downloaded":
        _notified_at = None
        return
    version = str(state.get("availableVersion") or "")
    # Once per version. A notice from an earlier run leaves the bare word off; the
    # button and /update still work.
    if not version or data.get("notified_version") == version:
        return
    data["notified_version"] = version
    _write(data)
    _notified_at = time.monotonic()
    if manager is not None:
        await manager.notify_update_ready(version)


async def handle_state(session: "Session", msg_id: str, msg_type: str, payload: dict) -> None:
    """``app.update.state`` from the Host: remember it, notify, report."""
    global _state
    if not _authenticated(session):
        await session.send_json(make_error(msg_id, msg_type, "UNAUTHORIZED", "Host session is not authenticated"))
        return
    if not isinstance(payload, dict) or not isinstance(payload.get("status"), str):
        await session.send_json(make_error(msg_id, msg_type, "BAD_REQUEST", f"{msg_type} is malformed"))
        return
    _state = dict(payload)
    await session.send_json(make_response(msg_id, msg_type, {"ok": True}))
    try:
        await _on_state(_state)
    except Exception as exc:  # noqa: BLE001 - a notice failing must not fail the push
        log.warning("app update: handling the state push failed: %s", exc)


async def handle_result(session: "Session", msg_id: str, msg_type: str, payload: dict) -> None:
    """``app.update_install.result`` from the Host: wake the request waiting on it."""
    if not _authenticated(session):
        await session.send_json(make_error(msg_id, msg_type, "UNAUTHORIZED", "Host session is not authenticated"))
        return
    request_id = payload.get("request_id") if isinstance(payload, dict) else None
    response = payload.get("response") if isinstance(payload, dict) else None
    if not isinstance(request_id, str) or not isinstance(response, dict):
        await session.send_json(make_error(msg_id, msg_type, "BAD_REQUEST", f"{msg_type} is malformed"))
        return
    await session.send_json(make_response(msg_id, msg_type, {"delivered": _pending.resolve(request_id, response)}))


async def handle_abandoned(session: "Session", msg_id: str, msg_type: str, payload: dict) -> None:
    """``app.update_install.abandoned`` from the Host: the app did not go down."""
    from . import get_manager

    if not _authenticated(session):
        await session.send_json(make_error(msg_id, msg_type, "UNAUTHORIZED", "Host session is not authenticated"))
        return
    raw = payload.get("windows") if isinstance(payload, dict) else None
    windows = [str(w) for w in raw if isinstance(w, str) and w] if isinstance(raw, list) else []
    await session.send_json(make_response(msg_id, msg_type, {"ok": True}))
    if "report" not in _read():
        return  # not asked for from a chat: the window shows it
    forget_request()
    manager = get_manager()
    if manager is not None:
        await manager.notify_update_blocked(windows)
