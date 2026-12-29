"""Sign-in lapses told once: the window and the main bot's direct chat (plan 0-2-51_e543ff, D).

A credential that stops working used to show only as a red dot on the page
that manages it: the Navide Cloud link turned "unauthorized", a Marketplace
developer token ran out, a CLI pane printed "Login expired", a chat bot's
token was refused. Each of those is now one notice — an ``identity.notice``
event for the windows (a toast with a way to sign in again) and a line in the
main bot's direct chats — sent once per lapse. The same lapse reported again
says nothing; a recovery (``ok``) clears it with ``identity.notice_cleared``,
so the next lapse is told again.

Only states are passed around here: a kind, a status and a name the user gave
(a bot's or an account's). No token, error text or part of a credential ever
goes into a notice, and the name is masked before it leaves.

The Cloud link and the chat bots are read here every minute (their existing
state, nothing of theirs is changed); the Marketplace token's expiry lives in
the Electron main process and a pane's "Login expired" in the window, so those
two arrive through ``identity.report``.

Only notifies: nothing is paused, retried or signed out because of a notice.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
import threading
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

EVENT = "identity.notice"
CLEARED_EVENT = "identity.notice_cleared"
DISMISSED_EVENT = "identity.notice_dismissed"

#: What ``identity.report`` may report; cloud and bot are read here.
REPORTED_KINDS = ("marketplace", "cli")
OK = "ok"
NEEDS_LOGIN = "needs-login"
EXPIRED = "expired"
EXPIRING = "expiring"
LAPSES = (NEEDS_LOGIN, EXPIRED, EXPIRING)
#: The lapses each kind can have (each has its own chat and window text).
KIND_LAPSES = {
    "cloud": (NEEDS_LOGIN,),
    "marketplace": (EXPIRING, EXPIRED, NEEDS_LOGIN),
    "cli": (NEEDS_LOGIN, EXPIRING),
    "bot": (NEEDS_LOGIN,),
}

CHECK_INTERVAL_S = 60.0
#: Lets the Cloud link and the bots finish their first connection before the first look.
FIRST_CHECK_DELAY_S = 30.0
LABEL_MAX = 80
SUBJECT_MAX = 200

_STATE_FILE = "identity_notices.json"
#: ``dismissed:<key>`` in that file: the lapse and stage whose card the user closed.
_DISMISSED = "dismissed:"
#: A run that looks like a credential (long, letters and digits): never shown,
#: even when someone pasted one into a name.
_TOKEN_SHAPE = re.compile(r"(?=[\w:.\-]*\d)(?=[\w:.\-]*[A-Za-z])[\w:.\-]{24,}")

_lock = threading.Lock()
_notified: dict[str, str] | None = None
#: The window events of this run's open lapses, by key: a lapse told before
#: any main window was ready (the startup login migration) is told to each
#: window once it is (``replay``).
_shown: dict[str, dict[str, Any]] = {}
_task: asyncio.Task | None = None


def _state_path() -> Path:
    from .applog import app_data_dir

    return app_data_dir() / _STATE_FILE


def _load() -> dict[str, str]:
    global _notified
    if _notified is None:
        try:
            raw = json.loads(_state_path().read_text(encoding="utf-8"))
            _notified = ({str(k): str(v) for k, v in raw.items() if str(v).split("@", 1)[0] in LAPSES}
                         if isinstance(raw, dict) else {})
        except (OSError, ValueError):
            _notified = {}
    return _notified


def _save(notified: dict[str, str]) -> None:
    path = _state_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(notified, fh)
        os.replace(tmp, path)
    except OSError as err:
        log.warning("identity notices: could not save the notified list: %s", err)


def _transition(key: str, status: str, stage: str = "") -> str | None:
    """``"notify"`` for a new lapse (or a different one, or a later ``stage``
    of the same one: the 2-day reminder after the 7-day one), ``"clear"`` for a
    recovery of a told lapse, None when nothing changed."""
    told = f"{status}@{stage}" if stage else status
    with _lock:
        notified = _load()
        before = notified.get(key)
        if status == OK:
            if before is None:
                return None
            del notified[key]
            notified.pop(_DISMISSED + key, None)
            _save(notified)
            return "clear"
        if before == told:
            return None
        notified[key] = told
        _save(notified)
        return "notify"


def _dismiss(key: str, stage: str) -> bool:
    """Remember that the user closed the ``stage`` card of a CLI login nearing
    its end; False for any other notice, or once a later stage was told."""
    with _lock:
        notified = _load()
        told = notified.get(key)
        if not key.startswith("cli:") or told != (f"{EXPIRING}@{stage}" if stage else EXPIRING):
            return False
        notified[_DISMISSED + key] = told
        _save(notified)
        return True


def _dismissed(key: str) -> bool:
    with _lock:
        notified = _load()
        return key in notified and notified.get(_DISMISSED + key) == notified[key]


def _mask(label: str) -> str:
    from .channels import redact

    # An account name is often its email: cut to r***@example.com, as the other chat notices do.
    return _TOKEN_SHAPE.sub("***", redact.mask_emails(redact.redact_text(str(label or "").strip())))[:LABEL_MAX]


def _chat_label(label: str) -> str:
    """The label a chat's notice names: as written while Guard is off, its email cut as ever."""
    from .channels import redact, secret_values

    return _mask(label) if secret_values.on() else redact.mask_emails(str(label or "").strip())[:LABEL_MAX]


async def report(kind: str, subject: str, status: str, label: str = "", *, days: int | None = None,
                 stage: str = "", ends_at: float | None = None) -> str | None:
    """Record ``kind``/``subject`` as ``status``; tell the windows and the chats
    on a new lapse (or a new ``stage`` of it), clear on a recovery. Returns
    what happened. ``ends_at`` (ms) lets the window count the days left itself."""
    if kind not in KIND_LAPSES or status not in (OK, *KIND_LAPSES[kind]):
        raise ValueError(f"unknown identity notice {kind!r}/{status!r}")
    key = f"{kind}:{subject}"
    change = _transition(key, status, stage)
    from . import app
    from .ipc import make_event

    if change is None:
        # A sign-in nearing its end told in an earlier run and still not
        # renewed: the windows are told again once per run (the chats keep
        # their first message, so they are not).
        if kind == "cli" and status == EXPIRING and key not in _shown:
            payload = _window_payload(key, kind, status, label, days, ends_at, stage)
            _shown[key] = payload
            try:
                await app.broadcast_main_windows(make_event(EVENT, payload))
            except Exception as err:  # noqa: BLE001
                log.warning("identity notices: the window event failed: %s", err)
        return None

    if change == "clear":
        _shown.pop(key, None)
        try:
            await app.broadcast_main_windows(make_event(CLEARED_EVENT, {"key": key, "kind": kind}))
        except Exception as err:  # noqa: BLE001 — a notice must never reach the caller
            log.warning("identity notices: the cleared event failed: %s", err)
        return change
    payload = _window_payload(key, kind, status, label, days, ends_at, stage)
    name = _chat_label(label)
    _shown[key] = payload
    try:
        await app.broadcast_main_windows(make_event(EVENT, payload))
    except Exception as err:  # noqa: BLE001
        log.warning("identity notices: the window event failed: %s", err)
    try:
        from .channels import get_manager

        manager = get_manager()
        if manager is not None:
            await manager.notify_identity(kind, status, label=name, platform=subject.split(":", 1)[0],
                                          days=payload.get("days"), relogin=_relogin_target(kind, subject))
    except Exception as err:  # noqa: BLE001
        log.warning("identity notices: the chat notice failed: %s", err)
    return change


def _window_payload(key: str, kind: str, status: str, label: str, days: int | None,
                    ends_at: float | None, stage: str = "") -> dict[str, Any]:
    payload: dict[str, Any] = {"key": key, "kind": kind, "status": status, "label": _mask(label)}
    if days is not None:
        payload["days"] = max(0, int(days))
    if isinstance(ends_at, (int, float)) and not isinstance(ends_at, bool) and math.isfinite(ends_at):
        payload["endsAt"] = int(ends_at)
    if stage:
        payload["stage"] = stage
    if _dismissed(key):  # the window keeps its days-left marks and shows no card
        payload["dismissed"] = True
    return payload


def _relogin_target(kind: str, subject: str) -> tuple[str, str] | None:
    """(agent, profile id) a CLI account's notice can offer a sign-in for:
    ``cli`` subjects are ``<agent>:<profile id>[:<part>]``. None for the
    built-in Default account, which signs in from Settings."""
    if kind != "cli":
        return None
    agent, _, rest = subject.partition(":")
    profile_id = rest.split(":", 1)[0]
    if not agent or not profile_id or profile_id == "__default__":
        return None
    return agent, profile_id


SIGN_IN_REQUESTED_EVENT = "identity.sign_in_requested"


def account_known(agent: str, profile_id: str) -> bool:
    """Whether Navide still has ``profile_id`` as an account of ``agent``."""
    from . import app

    store = getattr(app, "cli_profiles_store", None)
    profile = store.get(profile_id) if store is not None and profile_id else None
    return profile is not None and profile.get("agentKey") == agent


async def request_sign_in(agent: str, profile_id: str) -> bool:
    """A chat notice's "sign in again" was pressed: ask ONE Navide main window
    to open that account's sign-in (the same pane Settings → Accounts opens).
    False when the account is unknown or no main window is open."""
    from . import app
    from .ipc import make_event

    if not account_known(agent, profile_id):
        return False
    windows = [s for s in list(app._SESSIONS) if not s.dead and app.is_main_window(s)]
    if not windows:
        return False
    event = make_event(SIGN_IN_REQUESTED_EVENT, {"agentKey": agent, "profileId": profile_id})
    try:
        await windows[0].send_json(event)
    except Exception as err:  # noqa: BLE001
        log.warning("identity notices: the sign-in request failed: %s", err)
        return False
    return True


# ── What is read here: the Cloud link and the chat bots ─────────────────────

def cloud_status() -> str | None:
    """The Navide Cloud link as a notice status: needs-login once the server
    refused or revoked the token, ok when connected or signed out, None while
    it is still finding out (connecting, offline, waiting on the keychain)."""
    from . import server_link

    link = server_link._link
    if link is None:
        return OK
    state = link.state()
    if state == server_link.STATE_UNAUTHORIZED:
        return NEEDS_LOGIN
    if state == server_link.STATE_CONNECTED:
        return OK
    return None


async def check_once() -> None:
    status = cloud_status()
    if status is not None:
        await report("cloud", "account", status)
    # A claude login nearing its hard limit (read every 30 minutes, timestamps only).
    from . import claude_login_expiry

    await claude_login_expiry.check()
    from .channels import get_manager

    manager = get_manager()
    if manager is None:
        return
    states = manager.bot_login_states()
    with _lock:
        told = [k for k in _load() if k.startswith("bot:")]
    for key in told:  # a told bot that was removed meanwhile
        if key[len("bot:"):] not in states:
            await report("bot", key[len("bot:"):], OK)
    for subject, (state, label) in states.items():
        if state is not None:
            await report("bot", subject, state, label)


async def _loop() -> None:
    await asyncio.sleep(FIRST_CHECK_DELAY_S)
    while True:
        try:
            await check_once()
        except asyncio.CancelledError:
            raise
        except Exception as err:  # noqa: BLE001 — one bad look must not end the watch
            log.warning("identity notices: a check failed: %s", err)
        await asyncio.sleep(CHECK_INTERVAL_S)


def start() -> None:
    global _task
    if _task is None or _task.done():
        _task = asyncio.create_task(_loop())


async def stop() -> None:
    global _task
    task, _task = _task, None
    if task is not None:
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass


# ── identity.report: what the window and the main process see ───────────────

async def handle_report(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """``{kind: "marketplace"|"cli", subject, status, label?, days?}``, from a
    Navide main window only: a plugin or editor session cannot make the chat
    say an account lapsed."""
    from . import app
    from .ipc import make_error, make_response

    if not app.is_main_window(session):
        await session.send_json(make_error(msg_id, msg_type, "FORBIDDEN", "only a Navide main window may do this"))
        return

    kind = str(payload.get("kind") or "")
    subject = str(payload.get("subject") or "")
    status = str(payload.get("status") or "")
    if (kind not in REPORTED_KINDS or status not in (OK, *KIND_LAPSES[kind])
            or not subject or len(subject) > SUBJECT_MAX):
        await session.send_json(make_error(msg_id, msg_type, "BAD_REQUEST", "unknown identity report"))
        return
    raw_days = payload.get("days")
    days = int(raw_days) if isinstance(raw_days, (int, float)) and not isinstance(raw_days, bool) else None
    change = await report(kind, subject, status, str(payload.get("label") or ""), days=days)
    await session.send_json(make_response(msg_id, msg_type, {"ok": True, "change": change}))


async def handle_dismiss(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """``{key, stage}``: the user closed the card of a CLI login nearing its end. It
    goes from every main window and stays away until the next stage."""
    from . import app
    from .ipc import make_error, make_event, make_response

    if not app.is_main_window(session):
        await session.send_json(make_error(msg_id, msg_type, "FORBIDDEN", "only a Navide main window may do this"))
        return
    key = str(payload.get("key") or "")
    dismissed = _dismiss(key, str(payload.get("stage") or ""))
    if dismissed:
        if key in _shown:
            _shown[key] = {**_shown[key], "dismissed": True}
        await app.broadcast_main_windows(make_event(DISMISSED_EVENT, {"key": key}))
    await session.send_json(make_response(msg_id, msg_type, {"ok": True, "dismissed": dismissed}))


async def replay(session: Any) -> None:
    """Tell a main window that just became ready every lapse this run already
    told (the window replaces a notice it still shows). Never raises."""
    from .ipc import make_event

    for key in list(_shown):
        payload = _shown.get(key)  # as it is now: it may have been closed or cleared meanwhile
        if payload is None:
            continue
        try:
            await session.send_json(make_event(EVENT, payload))
        except Exception as err:  # noqa: BLE001
            log.warning("identity notices: the replay failed: %s", err)
            return


HANDLERS = {"identity.report": handle_report, "identity.dismiss": handle_dismiss}


def _reset_for_tests() -> None:
    global _notified, _task
    _notified = None
    _task = None
    _shown.clear()
