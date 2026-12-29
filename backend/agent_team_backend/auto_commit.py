"""In which folders the Git panel's automatic commits run.

There is one switch for all folders. While Guard's master switch is on, it
takes effect in a folder once an AI pane or conversation was opened there, or
the user turned the switch on in that very folder, or an AI was running there
as Guard was switched on: there the switch goes on as before. With Guard off it
takes effect everywhere.

What the user turned on is kept apart from what counts as opened
(``workspace_memory``): it says nothing about anything but these commits.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from typing import Any

from . import folder_in_use, folder_start, git_read_settings
from .ipc import make_event
from .workspace_memory import key_for

log = logging.getLogger("agent_team_backend.auto_commit")

#: Broadcast when the answer for some folder may be another one from now on.
CHANGED_EVENT = "git.auto_commit_changed"
_KV_KEY = "git_auto_commit_folders"
#: What the user turned on or off and is not written down yet: that takes the
#: folder's real path, which a disk may be slow to give.
_wanted: dict[str, bool] = {}
_lock = threading.Lock()


def _opened(folder: str) -> bool:
    """What turns the switch on in a folder without the user doing it there."""
    return folder_in_use.opened(folder)


def _folders() -> dict[str, Any]:
    from . import app

    folders = (app.database.kv_get(_KV_KEY) or {}).get("folders")
    return folders if isinstance(folders, dict) else {}


def _write_down(folder: str) -> str:
    """Keep what the user last wanted in *folder*, if that is still to be done.
    Returns the folder as it is kept."""
    from . import app

    key = key_for(folder)
    with _lock:
        on, folders = _wanted.pop(folder, None), _folders()
        if key and on is not None and on != (key in folders):
            if on:
                folders[key] = int(time.time())
            else:
                del folders[key]
            app.database.kv_set(_KV_KEY, {"version": 1, "folders": folders}, now=int(time.time()))
    return key


def _known(folder: str) -> bool:
    from . import app

    key = _write_down(folder)
    return key in _folders() or _opened(folder) or bool(key) and app.workspace_memory.was_running(key)


def _known_above(repository: str) -> bool:
    """For a folder inside: what lies in the home folder or among the downloads
    is no part of it, as for the question before an AI is started."""
    return not folder_start._gathers(repository) and _known(repository)


async def turned(folder: str, on: bool) -> None:
    """The user turned automatic commits on or off in this folder. Written down
    as soon as the folder answers."""
    _wanted[folder] = on
    folder_in_use.forget()
    if git_read_settings.on():
        return  # by the question that follows
    # Nobody waits for the answer then.
    task = asyncio.ensure_future(folder_in_use.holds(_known, folder, above=_known_above))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


_tasks: set[asyncio.Future[Any]] = set()


def _changed_later(folder: str) -> None:
    task = asyncio.ensure_future(changed(folder))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def changed(folder: str | None = None) -> None:
    """Tell the windows to ask again: those of *folder*, or all."""
    from . import app

    await app.broadcast(make_event(CHANGED_EVENT, {} if folder is None else {"folder": folder}))


async def allowed(folder: str) -> bool:
    """Whether automatic commits run in *folder*, the one that was opened: a
    folder inside a project goes with the project. False when it cannot be told,
    or not in time; the windows of that folder are told once it turns out so."""
    return not git_read_settings.on() or await folder_in_use.holds(
        _known, folder, lambda: _changed_later(folder), _known_above)
