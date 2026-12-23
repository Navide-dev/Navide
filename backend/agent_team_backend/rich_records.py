"""Navide's own record of a pane's turns, for the Formatted view of a CLI
whose turn text cannot be read from a log of its own.

Some CLIs keep no log Navide can read (or run where Navide cannot read it:
a remote or SSH pane). For those the window keeps what passes through Navide:
each prompt Navide sent into the pane, and, at each turn end, what the turn
added to the screen, saved as the turn's reply. ``rich.history`` reads them
back, so the pane keeps its conversation across a reopen.

A pane is recorded under its restore record's first spawn (workspace, agent
and ``spawned_at``), which a reopen keeps while the pane id changes; a pane
without one is recorded under its id, for as long as it lives.

Rows age out with the message log's retention setting (app's purge loop).
A sqlite failure is logged and swallowed: the turn was simply not kept.
"""

from __future__ import annotations

import logging
import sqlite3
import time
from threading import RLock
from typing import Any

from .db import Database

log = logging.getLogger("agent_team_backend.rich_records")

_COMPONENT = "rich_records"

#: Characters kept per prompt or reply: a runaway screen must not bloat the
#: db. Far past what a page shows (the reply is read whole on request).
MAX_TEXT_CHARS = 2_000_000


def _create_schema(cur: sqlite3.Cursor) -> None:
    cur.execute(
        "CREATE TABLE rich_records ("
        " id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " record_key TEXT NOT NULL,"
        " prompt TEXT NOT NULL,"
        " reply TEXT NOT NULL,"
        " started_at TEXT NOT NULL,"
        " ended_at TEXT NOT NULL,"
        " created_at INTEGER NOT NULL)"
    )
    cur.execute("CREATE INDEX rich_records_key ON rich_records (record_key, id)")
    cur.execute("CREATE INDEX rich_records_created ON rich_records (created_at, id)")


def _turn(row: tuple) -> dict[str, Any]:
    row_id, prompt, reply, started_at, ended_at = row
    return {
        "index": int(row_id), "prompt": prompt, "reply": reply,
        "started_at": started_at, "ended_at": ended_at, "screen": True,
    }


class RichRecords:
    def __init__(self, db: Database) -> None:
        self._lock = RLock()
        self._db = db
        self._db.migrate(_COMPONENT, 1, _create_schema)

    def add_prompt(self, key: str, text: str, at: str, now_ms: int | None = None) -> dict[str, Any] | None:
        """A prompt opens a turn of its own."""
        now_ms = int(time.time() * 1000) if now_ms is None else now_ms
        text = text[:MAX_TEXT_CHARS]
        with self._lock:
            try:
                with self._db.transaction() as cur:
                    cur.execute(
                        "INSERT INTO rich_records (record_key, prompt, reply, started_at, ended_at, created_at)"
                        " VALUES (?, ?, '', ?, '', ?)",
                        (key, text, at, now_ms),
                    )
                    return _turn((cur.lastrowid, text, "", at, ""))
            except sqlite3.Error as err:
                log.warning("rich record prompt failed: %s", err)
                return None

    def add_reply(self, key: str, text: str, at: str, now_ms: int | None = None) -> dict[str, Any] | None:
        """A turn end fills the newest turn when it has no reply yet, else
        it is a turn of its own (one the person started in the terminal)."""
        now_ms = int(time.time() * 1000) if now_ms is None else now_ms
        text = text[:MAX_TEXT_CHARS]
        with self._lock:
            try:
                with self._db.transaction() as cur:
                    last = cur.execute(
                        "SELECT id, prompt, reply, started_at FROM rich_records"
                        " WHERE record_key = ? ORDER BY id DESC LIMIT 1",
                        (key,),
                    ).fetchone()
                    if last is not None and not last[2]:
                        cur.execute(
                            "UPDATE rich_records SET reply = ?, ended_at = ? WHERE id = ?",
                            (text, at, last[0]),
                        )
                        return _turn((last[0], last[1], text, last[3], at))
                    cur.execute(
                        "INSERT INTO rich_records (record_key, prompt, reply, started_at, ended_at, created_at)"
                        " VALUES (?, '', ?, '', ?, ?)",
                        (key, text, at, now_ms),
                    )
                    return _turn((cur.lastrowid, "", text, "", at))
            except sqlite3.Error as err:
                log.warning("rich record reply failed: %s", err)
                return None

    def page(self, key: str, before: int | None, limit: int, reply_max: int) -> dict[str, Any]:
        """The ``limit`` turns before ``before`` (an index; None: the newest),
        oldest first, each reply cut at ``reply_max`` and marked."""
        with self._lock:
            try:
                with self._db.transaction() as cur:
                    rows = cur.execute(
                        "SELECT id, prompt, reply, started_at, ended_at FROM rich_records"
                        " WHERE record_key = ? AND id < ? ORDER BY id DESC LIMIT ?",
                        (key, before if before is not None else 1 << 62, limit + 1),
                    ).fetchall()
            except sqlite3.Error as err:
                log.warning("rich record read failed: %s", err)
                rows = []
        has_older = len(rows) > limit
        turns = [_turn(r) for r in reversed(rows[:limit])]
        for turn in turns:
            if len(turn["reply"]) > reply_max:
                turn["reply"] = turn["reply"][:reply_max]
                turn["truncated"] = True
        return {
            "start": turns[0]["index"] if turns else (before or 0),
            "has_older": has_older,
            "turns": turns,
        }

    def full(self, key: str, index: int | None, started_at: str, prompt: str) -> dict[str, Any] | None:
        """One turn's reply whole: by its index, else the newest turn whose
        prompt was sent at ``started_at`` (a turn only seen live)."""
        with self._lock:
            try:
                with self._db.transaction() as cur:
                    row = None
                    if index is not None:
                        row = cur.execute(
                            "SELECT id, reply FROM rich_records WHERE record_key = ? AND id = ?",
                            (key, int(index)),
                        ).fetchone()
                    if row is None and started_at:
                        row = cur.execute(
                            "SELECT id, reply FROM rich_records WHERE record_key = ? AND started_at = ?"
                            " AND (? = '' OR prompt = ?) ORDER BY id DESC LIMIT 1",
                            (key, started_at, prompt, prompt),
                        ).fetchone()
            except sqlite3.Error as err:
                log.warning("rich record full read failed: %s", err)
                return None
        return None if row is None else {"index": int(row[0]), "reply": row[1]}

    def purge_before(self, cutoff_ms: int, batch: int) -> int:
        """Delete up to ``batch`` turns recorded before ``cutoff_ms``."""
        with self._lock:
            try:
                with self._db.transaction() as cur:
                    cur.execute(
                        "DELETE FROM rich_records WHERE id IN"
                        " (SELECT id FROM rich_records WHERE created_at < ? ORDER BY created_at, id LIMIT ?)",
                        (cutoff_ms, max(1, int(batch))),
                    )
                    return cur.rowcount
            except sqlite3.Error as err:
                log.warning("rich record purge failed: %s", err)
                return 0
