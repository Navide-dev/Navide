"""What this machine remembers about each workspace folder.

Kept per folder in Navide's own database and never in the folder:

- ``started_at``: when a pane or a chat first started there after the user
  allowed it, or without a question because there was nothing to ask about. A
  start while Guard is off is not one.
- ``trusted_at`` / ``trusted_by``: when the folder was first trusted, and how.
- ``agreed``: what the folder carried when the user allowed a start there, per
  purpose ("pane", "review"), until it is first started.
- ``reviewed_at``: when an AI review first ran there after the user allowed it,
  or without a question because there was nothing to ask about. It says
  nothing about panes.
- ``running_at``: when a CLI was found running there as Guard was switched on.
  Only the question before a start goes by it, for this very folder, and
  automatic commits, which go on there (``auto_commit``): it is neither
  ``opened_here`` nor ``is_used`` until the user opens a pane there by hand.

Who asks what: ``opened_here`` is for anything that treats the user's own
projects differently (auto-commit, diffs, continuing work); ``is_used`` and the
rest are for the question before a start (``folder_start``).

Folders are keyed by their real path (``key_for``), so a symlink and its target
are one folder, and so are two spellings the disk takes for the same one. Only
the exact folder counts: a parent or a folder inside it is another folder.

Once read, the record is answered from memory: a start does not wait for the
database, and what was read stays known while it cannot be read. A change is
made in memory first and then to the record as the database has it by then, so
that what another Navide wrote there stays. Changes that could not be stored are
kept in order: they go with the next one, are tried again after a while, and
once more before Navide quits.
"""

from __future__ import annotations

import logging
import os
import threading
import time
import unicodedata
from collections.abc import Callable, Iterable
from typing import Any, Literal, TypedDict

from .db import Database

log = logging.getLogger("agent_team_backend.workspace_memory")

_KV_KEY = "workspace_memory"

#: How a folder came to be trusted: the user answered the CLI's question
#: ("user"), it was in the recent list when this record was first made
#: ("earlier"), or Navide answered the question for a plain folder ("navide").
TrustedBy = Literal["user", "earlier", "navide"]
_TRUSTED_BY = ("user", "earlier", "navide")

_Change = Callable[[dict[str, Any]], None]

#: How long storing waits for a busy database.
_STORE_S = 0.5
#: Seconds between tries to store what could not be stored: doubled each time.
_RETRY_S = (5.0, 300.0)
#: After a read that failed, how long the next ones do not wait for the database.
_FAILED_S = 3.0


class WorkspaceFacts(TypedDict):
    started_at: int | None
    trusted_at: int | None
    trusted_by: str | None


def key_for(path: str) -> str:
    """The folder's real path, or "" for anything but an absolute local path."""
    expanded = os.path.expanduser(path)
    return os.path.realpath(expanded) if os.path.isabs(expanded) else ""


def _recorded_as(folders: dict[str, Any], key: str) -> str:
    """The key ``key``'s folder is recorded under: itself, or another spelling
    (case, accents) of the same folder on this disk."""
    if key in folders:
        return key
    plain = unicodedata.normalize("NFC", key).casefold()
    for known in folders:
        if unicodedata.normalize("NFC", known).casefold() == plain:
            try:
                if os.path.samefile(known, key):
                    return known
            except OSError:
                continue
    return key


def _changed(folders: dict[str, dict[str, Any]], key: str, change: _Change | None) -> dict[str, dict[str, Any]]:
    """``folders``, itself left as it is, with one folder changed or gone. A
    change that says nothing about a folder not in it adds none."""
    name = _recorded_as(folders, key)
    if change is None:
        return {k: v for k, v in folders.items() if k != name}
    entry = dict(folders.get(name, {}))
    change(entry)
    return {**folders, name: entry} if entry or name in folders else folders


def _in_use(entry: dict[str, Any]) -> bool:
    """A pane or a chat was opened there, or it was in use before this record."""
    return _time(entry.get("started_at")) is not None or (
        entry.get("trusted_by") == "earlier" and _time(entry.get("trusted_at")) is not None)


def _time(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


class WorkspaceMemory:
    def __init__(self, db: Database, project_opened: Callable[[], bool] = lambda: False) -> None:
        self._db = db
        self._project_opened = project_opened
        self._lock = threading.RLock()
        #: The record as last read or changed, never edited in place. None until
        #: it was read once.
        self._folders: dict[str, dict[str, Any]] | None = None
        self._damaged = False
        #: What the record starts with, as listed at launch (``seed``).
        self._first: dict[str, dict[str, Any]] = {}
        #: Not stored yet, in order: folder, which change (only the last of each
        #: is kept, so this stays short) and the change (None: forget the folder).
        self._pending: list[tuple[str, str, _Change | None]] = []
        #: What those say while the record was not read once.
        self._early: dict[str, dict[str, Any]] = {}
        self._failed: tuple[float, Exception] | None = None
        self._retry_in = _RETRY_S[0]
        self._retry: threading.Timer | None = None

    def _read(self) -> dict[str, dict[str, Any]]:
        if self._folders is not None:
            return self._folders
        with self._lock:
            if self._folders is None:
                if self._failed is not None and time.monotonic() - self._failed[0] < _FAILED_S:
                    raise self._failed[1]
                try:
                    folders, self._damaged = self._stored()
                except Exception as err:
                    self._failed = (time.monotonic(), err)
                    raise
                self._folders = self._with_pending(folders)
            return self._folders

    def _stored(self) -> tuple[dict[str, dict[str, Any]], bool]:
        """The record as the database has it, or as it will start, and whether
        it is damaged."""
        doc = self._db.kv_get(_KV_KEY)
        folders = doc.get("folders") if isinstance(doc, dict) else None
        if not isinstance(folders, dict):
            damaged = self._db.kv_updated_at(_KV_KEY) is not None
            return {} if damaged else self._first, damaged
        return {k: v for k, v in folders.items() if isinstance(v, dict)}, False

    def _with_pending(self, folders: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
        for key, _which, change in self._pending:
            folders = _changed(folders, key, change)
        return folders

    def _change(self, key: str, which: str, change: _Change | None, *, always: bool = False) -> bool:
        """In memory, then in the database. False when it says nothing new, unless
        ``always``: then the database is looked at, as it may say more by now."""
        with self._lock:
            try:
                before = self._read()
            except Exception:  # noqa: BLE001
                # Kept though it says nothing: a no is an answer while nothing else is known.
                self._early = _changed({_recorded_as(self._early, key): {}, **self._early}, key, change)
            else:
                after = _changed(before, key, change)
                if after == before and not always:
                    return False
                self._folders = after
            self._pending = [p for p in self._pending if p[:2] != (key, which)] + [(key, which, change)]
            self._store()
            return True

    def _store(self) -> None:
        try:
            with self._db.waiting(_STORE_S), self._db.transaction():
                stored, damaged = self._stored()
                folders = self._with_pending(stored)
                # Begun even with nothing in it: once it is there, nothing is seeded.
                if folders != stored or self._db.kv_updated_at(_KV_KEY) is None:
                    self._db.kv_set(_KV_KEY, {"version": 1, "folders": folders}, now=int(time.time()))
                    damaged = False
        except Exception as err:  # noqa: BLE001
            self._store_later(err)
            return
        self._folders, self._damaged, self._pending = folders, damaged, []
        self._retry_in = _RETRY_S[0]
        if self._retry is not None:
            self._retry.cancel()
            self._retry = None

    def _store_later(self, err: Exception) -> None:
        """One try at a time is waited for, however many changes there are."""
        if self._retry is not None:
            return
        log.warning("workspace memory could not be stored, tried again in %d s: %s", self._retry_in, err)
        self._retry = threading.Timer(self._retry_in, self._again)
        self._retry.daemon = True
        self._retry.start()
        self._retry_in = min(self._retry_in * 2, _RETRY_S[1])

    def _again(self) -> None:
        with self._lock:
            self._retry = None
            self._store()

    def flush(self) -> None:
        """Before Navide quits: the last try to store what is not stored yet."""
        with self._lock:
            if self._pending or self._retry is not None:
                self._store()
            if self._retry is not None:
                self._retry.cancel()
                self._retry = None

    def seed(self, in_use: Callable[[], Iterable[str]]) -> bool:
        """Once per database: record the folders already in use as started and
        trusted. False when the record exists, readable or not: one that was
        lost is not rebuilt from a list that has grown since. ``in_use`` is
        read only when it is needed, and only once: what could not be stored is
        stored later as it was listed here, unless a record is there by then.
        Either way the record has been read."""
        with self._lock:
            if self._db.kv_updated_at(_KV_KEY) is not None:
                self._read()
                return False
            now = int(time.time())
            keys = {key for key in map(key_for, in_use()) if key}
            folders = {key: {"started_at": now, "trusted_at": now, "trusted_by": "earlier"} for key in sorted(keys)}
            self._first = self._folders = folders
            self._store()
        log.info("workspace memory: recorded %d folders already in use", len(keys))
        return True

    def in_use_before(self) -> list[str]:
        """The folders that were in use before this record began."""
        return [f for f, e in self._read().items() if e.get("trusted_by") == "earlier"]

    def get(self, path: str, *, real: bool = False) -> WorkspaceFacts:
        entry = self._entry(path, real)
        trusted_by = entry.get("trusted_by")
        trusted_at = _time(entry.get("trusted_at")) if trusted_by in _TRUSTED_BY else None
        return {
            "started_at": _time(entry.get("started_at")),
            "trusted_at": trusted_at,
            "trusted_by": trusted_by if trusted_at is not None else None,
        }

    def _entry(self, path: str, real: bool = False) -> dict[str, Any]:
        key = path if real else key_for(path)
        try:
            folders = self._read()
        except Exception:
            if key in self._early:
                return self._early[key]
            raise
        return folders.get(_recorded_as(folders, key), {})

    def opened_here(self, path: str) -> bool:
        """Whether the user has opened a pane or a chat in this folder on this
        machine. False when that cannot be told. Reads the disk: call it off the
        event loop."""
        try:
            return _in_use(self._entry(path))
        except Exception as err:  # noqa: BLE001
            log.warning("workspace memory cannot be read, so no folder counts as opened: %s", err)
            return False

    def is_recorded(self, folder: str) -> bool:
        """``is_used`` for a real path as it is written, without the disk."""
        known = self._early if self._folders is None else self._folders
        try:
            return _in_use(known.get(folder) or self._read().get(folder, {}))
        except Exception as err:  # noqa: BLE001
            return self._used_unread(err)

    def is_used(self, path: str) -> bool:
        """``opened_here`` for the question before a start: True for a damaged
        record, as the user's own projects are not to be held up by that."""
        try:
            entry = self._entry(path)
            if self._damaged:
                raise ValueError("the record is damaged")
            return _in_use(entry)
        except Exception as err:  # noqa: BLE001
            return self._damaged or self._used_unread(err)

    def _used_unread(self, err: Exception) -> bool:
        """The answer while the record was never read: that every folder is used,
        until a project was opened in this run; none from then on."""
        used = not self._project_opened()
        log.warning("workspace memory cannot be read, so %s folder counts as used: %s", "every" if used else "no", err)
        return used

    # The next five take the folder as ``key_for`` gives it and do not look for it.

    def written_as(self, folder: str) -> str:
        """The folder as it is recorded: another spelling of it is the same one."""
        return _recorded_as(self._read(), folder)

    def agreed(self, folder: str, purpose: str) -> str:
        """What the folder carried when the user allowed this, or ''."""
        agreed = self._entry(folder, real=True).get("agreed")
        digest = agreed.get(purpose) if isinstance(agreed, dict) else None
        return digest if isinstance(digest, str) else ""

    def is_reviewed(self, folder: str) -> bool:
        return _time(self._entry(folder, real=True).get("reviewed_at")) is not None

    def was_running(self, folder: str) -> bool:
        return _time(self._entry(folder, real=True).get("running_at")) is not None

    def agree(self, folder: str, purpose: str, digest: str) -> None:
        """The user allowed a start in the folder as it is now."""

        def change(entry: dict[str, Any]) -> None:
            before = entry.get("agreed")
            entry["agreed"] = {**(before if isinstance(before, dict) else {}), purpose: digest}
            if purpose == "pane":
                entry.setdefault("trusted_at", int(time.time()))
                entry["trusted_by"] = "user"

        self._mark(folder, f"agree {purpose}", change, real=True)

    def disagree(self, folder: str, purpose: str) -> None:
        """The user said no now: an earlier yes that was never used is over. One
        to a pane is one to a review too, so a no to a review ends both."""

        def change(entry: dict[str, Any]) -> None:
            before = entry.get("agreed")
            if not isinstance(before, dict):
                return
            entry["agreed"] = {p: d for p, d in before.items() if p not in (purpose, "pane")}
            if entry.get("trusted_by") == "user" and _time(entry.get("started_at")) is None:
                del entry["trusted_by"]
                entry.pop("trusted_at", None)

        self._change(folder, f"disagree {purpose}", change, always=True)

    def mark_reviewed(self, folder: str) -> None:
        def change(entry: dict[str, Any]) -> None:
            if _time(entry.get("reviewed_at")) is None:
                entry["reviewed_at"] = int(time.time())

        self._mark(folder, "reviewed", change, real=True)

    def mark_running(self, folder: str) -> None:
        def change(entry: dict[str, Any]) -> None:
            if _time(entry.get("running_at")) is None:
                entry["running_at"] = int(time.time())

        self._mark(folder, "running", change, real=True)

    # ``real``: the path is already as ``key_for`` gives it, so the folder is not
    # looked for on its disk, which may not answer.

    def mark_started(self, path: str, *, real: bool = False) -> bool:
        """The user started a pane in this folder. The first time is kept, and
        is the only one this is True for."""

        def change(entry: dict[str, Any]) -> None:
            if _time(entry.get("started_at")) is None:
                entry["started_at"] = int(time.time())
                entry.pop("agreed", None)

        return self._mark(path, "started", change, real)

    def mark_trusted(self, path: str, by: TrustedBy, *, real: bool = False) -> None:
        """This folder is trusted. The first time is kept; the user's own
        answer replaces how it was trusted, and nothing replaces that."""
        if by not in _TRUSTED_BY:
            raise ValueError(f"unknown trusted_by {by!r}")

        def change(entry: dict[str, Any]) -> None:
            known = entry.get("trusted_by") in _TRUSTED_BY and _time(entry.get("trusted_at")) is not None
            if not known:
                entry["trusted_at"] = int(time.time())
            if not known or by == "user":
                entry["trusted_by"] = by

        self._mark(path, f"trusted {by}", change, real)

    def forget(self, path: str, *, real: bool = False) -> None:
        """This folder counts as new again."""
        self._change(path if real else key_for(path), "forget", None, always=True)

    def _mark(self, path: str, which: str, change: _Change, real: bool) -> bool:
        key = path if real else key_for(path)
        return bool(key) and self._change(key, which, change)
