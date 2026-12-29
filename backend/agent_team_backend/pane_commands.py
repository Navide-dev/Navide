"""Which panes' own commands were set on this machine.

A project's record of its panes lies in the project folder, commands included,
so a folder that comes from somewhere else brings commands nobody here chose.
This keeps, in Navide's own database, which pane had which command when a window
of this app wrote it down; the window asks before it restores a pane.

Only a hash of the command is kept, by the pane's id, by the folder's real path
and by the folder's number on its disk (another folder put in the same place is
another one). Two things add to it: a spawn a main window sends
(``manual_pane.spawn``) and the user's own yes (``pane_commands.confirm``).
Folders in use before this existed are read once, one after the other; until one
was read the answer for it is "unavailable", which may be asked again. Which
folders those are is settled at the first launch and never added to: one on a
disk that is not connected waits for it, one that is gone from this machine's
own disk is done with. A folder moved or renamed on that disk stays the same one.
Whatever writes a command into a project's record says so first (``writing``): a
pane written while that record is still to be read is not one from before.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import threading
import time
import unicodedata
from collections.abc import Iterable
from typing import Any

from . import folder_start
from .db import Database
from .db_executor import run_in_db_thread
from .workspace_memory import WorkspaceMemory, key_for

log = logging.getLogger("agent_team_backend.pane_commands")

_KV_KEY = "pane_commands"
#: How long a check waits for the folder's records to be read the first time.
_WAIT_S = 3.0
#: Panes kept per folder; the ones written down first go first.
_PANES_MAX = 2000
#: How long writing it down waits for a busy database.
_STORE_S = 0.5
_SESSION_ID = re.compile(
    r"\s*--session-id[=\s]+[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}(?=\s|$)", re.IGNORECASE)
_OPENCODE = re.compile(r"(?:\S*[/\\])?opencode(?:\.exe|\.cmd)?(?=\s|$)")


def tidy(command: str) -> str:
    """The command without what the window drops or adds by itself on the way: the
    id of the session, and a flag opencode no longer has."""
    command = _SESSION_ID.sub("", command).strip()
    return re.sub(r"\s+--auto(?=\s|$)", "", command).strip() if _OPENCODE.match(command) else command


def _hash(command: str) -> str:
    command = tidy(command)
    return hashlib.sha256(command.encode("utf-8", "surrogatepass")).hexdigest() if command else ""


def _plain(folder: str) -> str:
    """One name for all spellings (case, accents) of a path."""
    return unicodedata.normalize("NFC", folder).casefold()


def _place(path: str) -> tuple[str, int]:
    """The folder's real path and its number on its disk, 0 when there is none to
    go by: another disk can number its folders anew each time it is connected."""
    folder = key_for(path)
    if not folder or not os.path.isdir(folder):
        return "", 0
    return folder, 0 if folder_start._disk(folder) else os.stat(folder).st_ino


def _in_records(folder: str) -> dict[str, str] | None:
    """The commands of the folder's panes by id; None when its disk is not there."""
    from .db import WorkspaceDatabases
    from .projects import PROJECT_DIR_NAME, ProjectStore

    if not os.path.isdir(folder):
        return None if folder_start._disk(folder) else {}
    if not os.path.isdir(os.path.join(folder, PROJECT_DIR_NAME)):
        return {}
    # Of its own, closed right after: the shared ones stay open.
    databases = WorkspaceDatabases()
    try:
        project = ProjectStore(databases).peek(folder)
    finally:
        databases.close_all()
    return {p.pane_id: p.command for p in project.panes if p.command} if project else {}


class PaneCommands:
    def __init__(self, db: Database) -> None:
        self._db = db
        self._lock = threading.RLock()
        self._doc: dict[str, Any] | None = None
        #: The panes written while their folder was still to be read, by the
        #: folder's ``_plain`` path.
        self._new: dict[str, list[str]] = {}
        self._unsaved = False
        self._reading: dict[str, asyncio.Task[None]] = {}

    # --- the record ----------------------------------------------------------

    def _load(self) -> dict[str, Any]:
        if self._doc is None:
            doc = self._db.kv_get(_KV_KEY)
            doc = doc if isinstance(doc, dict) else {}
            unread, folders, new = doc.get("unread"), doc.get("folders"), doc.get("new")
            for name, panes in new.items() if isinstance(new, dict) else ():
                self._new[name] = [*self._new.get(name, []), *(panes if isinstance(panes, list) else [])]
            self._doc = {
                "unread": [f for f in unread if isinstance(f, str)] if isinstance(unread, list) else [],
                "folders": {f: e for f, e in folders.items() if isinstance(e, dict) and isinstance(e.get("panes"), dict)}
                if isinstance(folders, dict) else {},
            }
        return self._doc

    def _save(self) -> None:
        """What is in memory holds either way; what could not be written goes
        with the next write, check or quit."""
        try:
            doc = {"version": 1, **self._load(), "new": self._new}
            with self._db.waiting(_STORE_S):
                self._db.kv_set(_KV_KEY, doc, now=int(time.time()))
            self._unsaved = False
        except Exception:  # noqa: BLE001
            self._unsaved = True
            log.exception("the panes' commands could not be written down; tried again with the next one")

    def flush(self) -> None:
        """What could not be written down yet, tried again; also before Navide quits."""
        with self._lock:
            if self._unsaved:
                self._save()

    def freeze(self, memory: WorkspaceMemory) -> None:
        """Once per database: the folders whose records are still to be read."""
        with self._lock:
            if self._db.kv_updated_at(_KV_KEY) is None:
                self._doc = {"unread": memory.in_use_before(), "folders": {}}
                self._save()
            self._load()  # so that nothing on the event loop has to

    def _panes(self, folder: str, number: int, make: bool = False) -> dict[str, str]:
        folders = self._load()["folders"]
        entry = folders.get(folder)
        if number and (entry is None or entry.get("number") != number):
            # Moved or renamed: the number goes with it.
            before = next((f for f, e in folders.items() if e.get("number") == number), None)
            if before is not None:
                entry = folders[folder] = folders.pop(before)
        if entry is None or (number and entry.get("number") and entry["number"] != number):
            entry = {"number": number, "panes": {}}
            if make:
                folders[folder] = entry
        return entry["panes"]

    def _add(self, folder: str, number: int, commands: dict[str, str]) -> None:
        panes = self._panes(folder, number, make=True)
        panes.update({pane: command for pane, command in commands.items() if command})
        for pane in list(panes)[:-_PANES_MAX]:
            del panes[pane]

    # --- the records from before ----------------------------------------------

    def _unread(self, folder: str) -> bool:
        """Without the lock once loaded: it may be held while the database is busy."""
        if self._doc is None:
            with self._lock:
                self._load()
        return folder in self._doc["unread"]

    def writing(self, path: str, pane_id: str) -> None:
        """Call before a command is written into a project's record, whoever
        sent it: if that is still to be read, this pane is not one from before."""
        name = _plain(key_for(os.path.abspath(path)))  # the folder ProjectStore writes to
        with self._lock:
            try:
                waits = any(_plain(f) == name for f in self._load()["unread"])
            except Exception:  # noqa: BLE001 - not to be told now, so taken as such
                waits = True
            if waits and pane_id not in self._new.get(name, ()):
                self._new.setdefault(name, []).append(pane_id)
                self._save()

    async def _read_once(self, folder: str) -> None:
        try:
            place = await folder_start._off_loop(folder, _place, folder)
            commands = await folder_start._off_loop(folder, _in_records, folder)
        except Exception as err:  # noqa: BLE001 - Unread, or a record that is damaged or locked
            log.warning("a folder's panes could not be read, tried again later: %s", type(err).__name__)
            return
        if commands is None:
            log.info("the disk of a folder in use before is not there; its panes are read once it is")
            return

        def done() -> None:
            with self._lock:
                doc = self._load()
                if folder not in doc["unread"]:
                    return
                doc["unread"] = [f for f in doc["unread"] if f != folder]
                new = self._new.get(_plain(folder), ())
                if place[0]:
                    had = self._panes(folder, place[1])
                    self._add(folder, place[1], {
                        pane: _hash(command) for pane, command in commands.items() if pane not in had and pane not in new})
                if not any(_plain(f) == _plain(folder) for f in doc["unread"]):
                    self._new.pop(_plain(folder), None)
                self._save()

        await run_in_db_thread(done)

    async def _read(self, folder: str, wait: float | None = None) -> None:
        """Read the folder's records unless that was done. Asked for twice, done once."""
        if not self._unread(folder):
            return
        task = self._reading.get(folder)
        if task is None or task.done():
            task = self._reading[folder] = asyncio.ensure_future(self._read_once(folder))
            task.add_done_callback(lambda _t: self._reading.pop(folder, None))
        await asyncio.wait({task}, timeout=wait)

    async def read_all(self) -> None:
        """In the background after launch."""
        self._unread("")
        for folder in list(self._doc["unread"]):
            await self._read(folder)

    # --- what is asked ----------------------------------------------------------

    async def _where(self, path: str) -> tuple[str, int]:
        """The folder, its earlier records read; ('', 0) when that cannot be told now."""
        try:
            folder, number = await folder_start._off_loop(path, _place, path)
        except (folder_start.Unread, OSError):
            return "", 0
        if folder:
            await self._read(folder, _WAIT_S)
        return folder, number

    async def check(self, path: str, items: Iterable[dict[str, Any]]) -> dict[str, Any]:
        """For each pane whether it had this command here. "unavailable" may be
        asked again, and says nothing about any of them; ``rejected`` are the
        panes whose own entry is wrong, which asking again does not mend."""
        from . import app

        entries = [i for i in items if isinstance(i, dict) and i.get("pane_id") and isinstance(i["pane_id"], str)]
        rejected = {i["pane_id"]: "bad-command" for i in entries if not isinstance(i.get("command"), str)}
        asked: dict[str, str] = {}
        for i in entries:
            pane, command = i["pane_id"], "" if i["pane_id"] in rejected else _hash(i["command"])
            # Named twice with two commands: one answer cannot be right for both.
            asked[pane] = command if asked.get(pane, command) == command else ""
        folder, number = await self._where(path)
        if self._unsaved:
            await run_in_db_thread(self.flush)
        if not folder or self._unread(folder):
            return {"status": "unavailable", "folder_used": False, "known": dict.fromkeys(asked, False),
                    "rejected": rejected}

        def look() -> dict[str, bool]:
            with self._lock:
                panes = self._panes(folder, number)
                return {pane: bool(command) and panes.get(pane) == command for pane, command in asked.items()}

        known = await run_in_db_thread(look)
        return {"status": "ok", "folder_used": await asyncio.to_thread(app.workspace_memory.opened_here, folder),
                "known": known, "rejected": rejected}

    async def before_spawn(self, path: str) -> tuple[str, int]:
        """Call before a spawn is written into the project's record, which may
        replace what is still to be read there."""
        return await self._where(path)

    async def spawned(
        self, where: tuple[str, int], pane_id: str, command: str, *, sources: Iterable[str], trusted: bool,
    ) -> None:
        """A main window wrote ``command`` down for this pane. A pane that takes
        over from another keeps what that one had, also while it runs something
        else (a resume). Another command than that one's counts only when the
        window says it is the user's and that one had one here."""
        folder, number = where
        command, sources = _hash(command), [s for s in sources if s]
        if not folder or not command or not pane_id:
            return

        def add() -> None:
            with self._lock:
                panes = self._panes(folder, number)
                had = [panes[s] for s in sources if s in panes]
                if command in had or trusted and (had or not sources):
                    self._add(folder, number, {pane_id: command})
                elif had:
                    self._add(folder, number, {pane_id: had[0]})
                else:
                    return
                self._save()

        await run_in_db_thread(add)

    async def confirm(self, path: str, pane_id: str, command: str) -> bool:
        """The user said yes to this pane's command."""
        folder, number = await self._where(path)
        hashed = _hash(command)
        if not folder or not pane_id or not hashed:
            return False

        def add() -> None:
            with self._lock:
                self._add(folder, number, {pane_id: hashed})
                self._save()

        await run_in_db_thread(add)
        return True
