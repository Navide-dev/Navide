"""Which ACP session each ACP pane had last, so a pane brought back (Navide
restarted, the window reloaded, the pane rebuilt) can ask its agent to reopen it.

One owner-only JSON file in the data dir, ``acp-sessions.json``:
``{pane id: ACP session id}``. Nothing else is kept — no credential, no
prompt, no transcript, no path. A pane's entry is written when its agent
opens (or reopens) a session and removed when the pane is closed. Only ACP
panes ever write here; terminal panes have nothing to do with this file.

A file that cannot be read or parsed reads as empty: the pane then opens a
new session, as it would with nothing recorded.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import uuid
from pathlib import Path

from .applog import app_data_dir

log = logging.getLogger("agent_team_backend.acp_session_store")

FILE_NAME = "acp-sessions.json"
_LOCK = threading.Lock()


def _path() -> Path:
    return app_data_dir() / FILE_NAME


def _read() -> dict[str, str]:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as err:
        log.warning("ACP session record unreadable, treated as empty: %s", err)
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, str) and k and v}


def _write(data: dict[str, str]) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{FILE_NAME}.{uuid.uuid4().hex}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, json.dumps(data, sort_keys=True).encode("utf-8"))
    finally:
        os.close(fd)
    try:
        os.replace(tmp, path)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise


def last_session(pane_id: str) -> str:
    """The ACP session id the pane had last, or ""."""
    if not pane_id:
        return ""
    with _LOCK:
        return _read().get(pane_id, "")


def remember(pane_id: str, acp_session_id: str) -> None:
    """Record the pane's current ACP session id. Never raises."""
    if not pane_id or not acp_session_id:
        return
    try:
        with _LOCK:
            data = _read()
            if data.get(pane_id) == acp_session_id:
                return
            data[pane_id] = acp_session_id
            _write(data)
    except OSError as err:
        log.warning("ACP session record not written: %s", err)


def forget(pane_id: str) -> None:
    """Drop the pane's entry (the pane was closed). Never raises."""
    if not pane_id:
        return
    try:
        with _LOCK:
            data = _read()
            if data.pop(pane_id, None) is None:
                return
            _write(data)
    except OSError as err:
        log.warning("ACP session record not updated: %s", err)
