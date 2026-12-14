"""Restart-to-update from the user's direct messages.

Main pushes the in-app updater's state on the Host socket (``app.update.state``) whenever
it changes and when the session registers. Once an update is downloaded, the main bot's
direct chats are told once per version, with a button. Pressing it, typing ``/update``, or
replying with the approval word shortly after that notice asks main to run the same
install the in-app "Restart to update" button runs (``app.update_install.request``).
Any allowed sender's direct message, through any bot, can ask (manager._from_allowed_dm);
group chats cannot. The settings_app_update_* MCP tools reach the same install through
the change gate.

``app.update.request`` asks main to read the updater's state or settings, check, start a
download or change settings through the functions the in-app controls call; main answers
``app.update.result`` the same way it answers an install request.

Before the install the request is remembered on disk with every pane registered then.
After the relaunch each window reports, per workspace, which panes it brought back onto
their conversations (``app.update_restart.outcome``); once every workspace has reported,
or REPORT_WAIT_S after the relaunch, the chat gets the new version, "N/N panes back" and
each pane that did not come back with why. An install that did not take the app down (a
window kept it from closing) comes back as ``app.update_install.abandoned`` with the
windows' titles, and the chat is told which one.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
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
OUTCOME_TYPE = "app.update_restart.outcome"
#: A notice button's ask (notice_actions): download, retry, or install past a plugin.
ACTION_TYPE = "app.update_action.request"
UPDATER_REQUEST_TYPE = "app.update.request"
UPDATER_RESULT_TYPE = "app.update.result"

#: How long the Host gets to accept an install request.
ANSWER_TIMEOUT_S = 10.0
#: How long the Host gets to answer an updater request (a check goes to the network).
UPDATER_TIMEOUT_S = 30.0
#: How long after the "update downloaded" notice the bare approval word installs.
APPROVAL_WINDOW_S = 30 * 60
#: A remembered request older than this is dropped instead of reported.
REPORT_MAX_AGE_S = 24 * 3600
#: How long after the relaunch the report waits for every workspace's outcome.
REPORT_WAIT_S = 15 * 60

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
_finalize_task: asyncio.Task[None] | None = None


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


def _ws(path: str) -> str:
    return os.path.normcase(os.path.normpath(path)) if path else ""


def remember_request(from_version: str, panes: list[dict[str, str]] | None = None) -> None:
    """Note that the chat asked for an install from ``from_version``, with the panes
    registered then ({name, workspace}), for the report after the relaunch."""
    data = _read()
    data["report"] = {"from_version": from_version, "at": time.time(), "panes": panes or [], "outcomes": {}}
    _write(data)


def summarize(report: dict[str, Any]) -> tuple[int, int, list[tuple[str, str, str]]]:
    """(back, total, [(name, reason, detail)]) for the panes remembered before the
    restart. ``reason``: manual, fresh, failed or missing (no window reported it back)."""
    outcomes = report.get("outcomes") if isinstance(report.get("outcomes"), dict) else {}
    expected = [p for p in report.get("panes") or [] if isinstance(p, dict) and p.get("name")]
    back = 0
    problems: list[tuple[str, str, str]] = []
    for pane in expected:
        name = str(pane["name"])
        outcome = outcomes.get(_ws(str(pane.get("workspace") or ""))) or {}
        if name in (outcome.get("resumed") or []):
            back += 1
            continue
        failed = next((f for f in outcome.get("failed") or []
                       if isinstance(f, dict) and f.get("name") == name), None)
        if failed is None:
            problems.append((name, "missing", ""))
        else:
            reason = failed.get("reason") if failed.get("reason") in ("manual", "fresh") else "failed"
            problems.append((name, str(reason), str(failed.get("detail") or "")[:120]))
    return back, len(expected), problems


def _all_reported(report: dict[str, Any]) -> bool:
    outcomes = report.get("outcomes") if isinstance(report.get("outcomes"), dict) else {}
    wanted = {_ws(str(p.get("workspace") or "")) for p in report.get("panes") or [] if isinstance(p, dict)}
    return wanted <= set(outcomes)


async def _finalize() -> None:
    """Send the relaunch report once and forget the request."""
    from . import get_manager

    data = _read()
    report = data.get("report")
    if not isinstance(report, dict) or not report.get("relaunched_version"):
        return
    data.pop("report", None)
    _write(data)
    back, total, problems = summarize(report)
    manager = get_manager()
    if manager is not None:
        await manager.notify_update_done(str(report["relaunched_version"]), back, total, problems)


async def _finalize_later() -> None:
    await asyncio.sleep(REPORT_WAIT_S)
    await _finalize()


def _arm_finalize(report: dict[str, Any]) -> None:
    global _finalize_task
    if _all_reported(report):
        if _finalize_task is not None:
            _finalize_task.cancel()
            _finalize_task = None
        asyncio.get_running_loop().create_task(_finalize())
    elif _finalize_task is None or _finalize_task.done():
        _finalize_task = asyncio.get_running_loop().create_task(_finalize_later())


def forget_request() -> None:
    data = _read()
    if data.pop("report", None) is not None:
        _write(data)


async def request_install() -> dict[str, Any]:
    """Ask the Host to restart to update. ``{"ok": bool, "state": {...}?}``;
    ``error: "no-host"`` when no Host is connected or it did not answer."""
    return await _ask(REQUEST_TYPE, {})


async def request_action(action: str) -> dict[str, Any]:
    """Ask the Host to ``download`` the update offered, as request_install answers."""
    return await _ask(ACTION_TYPE, {"action": action})


async def _ask(event_type: str, extra: dict[str, Any]) -> dict[str, Any]:
    from .. import app

    request_id = f"update:{secrets.token_hex(16)}"
    future = _pending.register(request_id)
    try:
        if not await app.unicast_host(make_event(event_type, {"request_id": request_id, **extra})):
            return {"ok": False, "error": "no-host"}
        answer = await _pending.wait(request_id, future, timeout=ANSWER_TIMEOUT_S)
    finally:
        _pending.discard(request_id)
    if answer is TIMEOUT or not isinstance(answer, dict):
        return {"ok": False, "error": "no-host"}
    return answer


async def request_updater(action: str, patch: dict[str, Any] | None = None) -> dict[str, Any]:
    """Ask the Host to read or drive the updater (action: state, check, download,
    settings or setSettings). Main's answer, or ``error: "no-host"``."""
    from .. import app

    request_id = f"updater:{secrets.token_hex(16)}"
    payload: dict[str, Any] = {"request_id": request_id, "action": action}
    if patch is not None:
        payload["patch"] = patch
    future = _pending.register(request_id)
    try:
        if not await app.unicast_host(make_event(UPDATER_REQUEST_TYPE, payload)):
            return {"ok": False, "error": "no-host"}
        answer = await _pending.wait(request_id, future, timeout=UPDATER_TIMEOUT_S)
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
        if too_old:
            data.pop("report", None)
            _write(data)
        elif current and current != report.get("from_version") and not report.get("relaunched_version"):
            # The relaunched app: wait for the windows to say what came back.
            report["relaunched_version"] = current
            _write(data)
            _arm_finalize(report)
    if status == "available" and state.get("severity") in ("minor", "major"):
        # Only patch releases download on their own: offer the others once per version.
        offered = str(state.get("availableVersion") or "")
        if offered and data.get("offered_version") != offered:
            data["offered_version"] = offered
            _write(data)
            if manager is not None:
                await manager.notify_update_available(offered)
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
    """``app.update_install.result`` or ``app.update.result`` from the Host: wake the
    request waiting on it."""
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


async def handle_outcome(session: "Session", msg_id: str, msg_type: str, payload: dict) -> None:
    """``app.update_restart.outcome`` from a window: what one workspace brought back
    after an update restart. Kept only while a chat's request is waiting for it."""
    if not isinstance(payload, dict) or not isinstance(payload.get("workspace_path"), str):
        await session.send_json(make_error(msg_id, msg_type, "BAD_REQUEST", f"{msg_type} is malformed"))
        return
    await session.send_json(make_response(msg_id, msg_type, {"ok": True}))
    data = _read()
    report = data.get("report")
    if not isinstance(report, dict):
        return
    resumed = [str(n) for n in payload.get("resumed") or [] if isinstance(n, str)]
    failed = [{"name": str(f.get("name")), "reason": str(f.get("reason") or "failed"),
               "detail": str(f.get("detail") or "")[:200]}
              for f in payload.get("failed") or [] if isinstance(f, dict) and f.get("name")]
    outcomes = report.setdefault("outcomes", {})
    key = _ws(payload["workspace_path"])
    known = outcomes.get(key) or {"resumed": [], "failed": []}
    known["resumed"] = sorted(set(known["resumed"]) | set(resumed))
    known["failed"] = [f for f in known["failed"] if f["name"] not in resumed] + failed
    outcomes[key] = known
    _write(data)
    if report.get("relaunched_version"):
        _arm_finalize(report)
