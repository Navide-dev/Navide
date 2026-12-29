"""Which conversation /clear moved a pane to, kept on disk until Navide has heard of it.

Claude Code's SessionStart hook tells the backend. With Navide quitting at that
moment, or a machine too busy to answer in time, nobody hears it, and the pane
reopened on the conversation from before /clear. So the hook first writes the new
session id into a file named after its pane (the path is in the pane's
environment), then asks as before; the backend deletes the file once it has the
answer, and what is still there when a workspace is opened is taken up then
(app.take_up_clear_marks).

A file holds one session id, or, in ``<former id>.now``, the id a window reload
gave the pane. Nothing said in a conversation, no credential, and no transcript is
ever opened here. Anything else found in one is dropped.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Iterable
from pathlib import Path

from .applog import app_data_dir
from .osplat import secret_files

log = logging.getLogger(__name__)

ENV = "NAVIDE_SESSION_MARK"
#: Claude Code's own default for deleting old transcripts: past it there may be
#: nothing left to go back to.
MAX_AGE_S = 30 * 86_400
_NOW = ".now"
_PANE_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
_SESSION_ID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")


def folder() -> Path:
    return app_data_dir() / "session-marks"


def spawn_env(pane_id: str) -> dict[str, str]:
    """What a claude started in ``pane_id`` needs to leave its mark; a mark of the CLI
    before it is dropped. Empty when that is not possible: the pane starts either way."""
    if not _PANE_ID.fullmatch(pane_id):
        return {}
    try:
        secret_files.make_private_dir(folder())
    except OSError as err:
        log.warning("no folder for session marks: %s", err)
        return {}
    drop([pane_id], ended=True)
    return {ENV: str(folder() / pane_id)}


def follow(pane_id: str, former_ids: Iterable[str]) -> None:
    """The CLIs started as ``former_ids`` run in ``pane_id`` now: they go on writing
    to the file they were given."""
    if not _PANE_ID.fullmatch(pane_id) or not folder().is_dir():
        return
    for former in former_ids:
        if _PANE_ID.fullmatch(former) and former != pane_id:
            try:
                secret_files.write_private_plain(folder() / (former + _NOW), pane_id.encode())
            except OSError as err:
                log.warning("could not note the new id of pane=%s: %s", former, err)


def drop(pane_ids: Iterable[str], *, ended: bool = False) -> None:
    """Forget the marks of these panes; with ``ended`` (their CLI is gone) also what
    id they go by now. Never raises."""
    for pane_id in pane_ids:
        if _PANE_ID.fullmatch(pane_id):
            _remove(folder() / pane_id)
            if ended:
                _remove(folder() / (pane_id + _NOW))


def _remove(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError as err:
        log.warning("could not remove session mark %s: %s", path.name, err)


def _read(path: Path, shape: re.Pattern[str]) -> str:
    """The one id in ``path``, "" when it holds anything else or has expired."""
    try:
        if time.time() - path.stat().st_mtime > MAX_AGE_S:
            return ""
        with path.open("rb") as fh:
            text = fh.read(256).decode("ascii").strip()
    except (OSError, UnicodeDecodeError):
        return ""
    return text if shape.fullmatch(text) else ""


def pending() -> dict[str, list[tuple[str, str]]]:
    """Pane id -> (id its file is named after, session id) of every mark left.
    Damaged and expired files are removed on the way."""
    try:
        paths = [p for p in folder().iterdir() if p.is_file()]
    except OSError:
        return {}
    found: dict[str, list[tuple[str, str]]] = {}
    for path in paths:
        if path.name.endswith(_NOW):
            if not _read(path, _PANE_ID):
                _remove(path)
            continue
        session_id = _read(path, _SESSION_ID)
        if not session_id:
            _remove(path)
            continue
        now = _read(folder() / (path.name + _NOW), _PANE_ID)
        found.setdefault(now or path.name, []).append((path.name, session_id))
    return found
