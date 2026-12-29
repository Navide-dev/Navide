"""Durable record of what became of each cli_send, for cli_check_message.

The MCP server tracks a send's outcome in memory (``_mcp_message_status`` in
mcp_server/server.py): that is where the live parts are — the hold the
receiving window reports, the waiters parked on a key. This table keeps the
part that must outlive the process and the in-memory cache: who sent it, to
whom, and how it ended. ``cli_check_message`` falls back to it for a key the
cache no longer holds, so an answer no longer depends on a restart, an hour
or the last 500 sends.

Rows are written in submission order on the db worker thread (see
db_executor.submit_to_db_thread) and expire with the message log's retention
setting (``AgentMessageLog.retention_days``). Nothing here holds a token or a
credential: the stored text is the 60-character excerpt cli_inbox_summary
already quotes. A sqlite failure is logged and swallowed, like the message log.
"""

from __future__ import annotations

import logging
import sqlite3
from threading import RLock
from typing import Any

from .db import Database

log = logging.getLogger("agent_team_backend.agent_message_status")

_COMPONENT = "agent_message_status"
_COLUMNS = ("msg_key", "created_at", "target", "origin", "excerpt", "status", "reason", "settled_at")


def _create_schema(cur: sqlite3.Cursor) -> None:
    """v1. ``created_at`` / ``settled_at`` are epoch milliseconds."""
    cur.execute(
        "CREATE TABLE agent_message_status ("
        " msg_key TEXT PRIMARY KEY,"
        " created_at INTEGER NOT NULL,"
        " target TEXT NOT NULL,"
        " origin TEXT NOT NULL,"
        " excerpt TEXT NOT NULL,"
        " status TEXT NOT NULL,"
        " reason TEXT,"
        " settled_at INTEGER)"
    )
    # The purge walks it oldest first.
    cur.execute("CREATE INDEX agent_message_status_created ON agent_message_status (created_at)")


#: Older than this, a window never puts a queued row back (REVIVE_MAX_AGE_MS
#: in useAgentMessaging).
STRANDED_AGE_MS = 6 * 3_600_000


def settle_stranded(db: Database, now_ms: int) -> None:
    """Once per database: end the sends earlier versions left "queued" for good.

    Only the stored records change; no window is told, so an update does not
    open with a burst of notices about old messages. Runs after both message
    tables exist.
    """
    def apply(cur: sqlite3.Cursor) -> None:
        cutoff = int(now_ms) - STRANDED_AGE_MS
        cur.execute(
            "UPDATE agent_message_status SET settled_at = ?, status = COALESCE("
            "(SELECT l.status FROM agent_message_log l WHERE l.correlation_id = msg_key"
            " AND l.status IN ('delivered', 'cancelled') LIMIT 1), 'failed')"
            " WHERE status = 'queued' AND created_at < ?",
            (int(now_ms), cutoff),
        )
        cur.execute(
            "UPDATE agent_message_status SET reason = 'window-reloaded'"
            " WHERE status = 'failed' AND reason IS NULL AND settled_at = ?",
            (int(now_ms),),
        )
        cur.execute(
            "UPDATE agent_message_log SET status = 'failed', reason = '{\"key\":\"window-reloaded\"}'"
            " WHERE status = 'queued' AND created_at < ?",
            (cutoff,),
        )

    db.migrate("agent_message_stranded", 1, apply)


class AgentMessageStatus:
    """Thread-safe store of cli_send outcomes, keyed by msg_key."""

    def __init__(self, db: Database) -> None:
        self._lock = RLock()
        self._db = db
        self._db.migrate(_COMPONENT, 1, _create_schema)

    def record_sent(self, msg_key: str, *, created_at: int, target: str, origin: str, excerpt: str) -> None:
        with self._lock:
            try:
                with self._db.transaction() as cur:
                    cur.execute(
                        "INSERT OR IGNORE INTO agent_message_status"
                        f" ({', '.join(_COLUMNS)}) VALUES ({', '.join('?' * len(_COLUMNS))})",
                        (msg_key, int(created_at), target, origin, excerpt, "queued", None, None),
                    )
            except sqlite3.Error as err:
                log.warning("agent message status write failed: %s", err)

    def settle(self, msg_key: str, *, status: str, reason: str | None, settled_at: int) -> None:
        """Record an outcome. A later report replaces an earlier one, as in
        memory: "unconfirmed" may become "delivered"."""
        with self._lock:
            try:
                with self._db.transaction() as cur:
                    cur.execute(
                        "UPDATE agent_message_status SET status = ?, reason = ?, settled_at = ?"
                        " WHERE msg_key = ? AND NOT (status = 'delivered' AND ? = 'failed')",
                        (status, reason, int(settled_at), msg_key, status),
                    )
            except sqlite3.Error as err:
                log.warning("agent message status settle failed: %s", err)

    def fail_queued(self, msg_key: str, *, reason: str, settled_at: int) -> bool:
        """Record a failure unless the message has settled meanwhile. Returns
        whether this call was the one that failed it."""
        with self._lock:
            try:
                with self._db.transaction() as cur:
                    cur.execute(
                        "UPDATE agent_message_status SET status = 'failed', reason = ?, settled_at = ?"
                        " WHERE msg_key = ? AND status = 'queued'",
                        (reason, int(settled_at), msg_key),
                    )
                    return cur.rowcount > 0
            except sqlite3.Error as err:
                log.warning("agent message status settle failed: %s", err)
                return False

    def get(self, msg_key: str) -> dict[str, Any] | None:
        with self._lock:
            try:
                with self._db.transaction() as cur:
                    row = cur.execute(
                        f"SELECT {', '.join(_COLUMNS)} FROM agent_message_status WHERE msg_key = ?",
                        (msg_key,),
                    ).fetchone()
            except sqlite3.Error as err:
                log.warning("agent message status read failed: %s", err)
                return None
        return dict(row) if row is not None else None

    def queued_between(self, since_ms: int, until_ms: int) -> list[dict[str, Any]]:
        """Sends still "queued" that were made in this span, oldest first."""
        with self._lock:
            try:
                with self._db.transaction() as cur:
                    rows = cur.execute(
                        f"SELECT {', '.join(_COLUMNS)} FROM agent_message_status"
                        " WHERE created_at BETWEEN ? AND ? AND status = 'queued' ORDER BY created_at",
                        (int(since_ms), int(until_ms)),
                    ).fetchall()
            except sqlite3.Error as err:
                log.warning("agent message status read failed: %s", err)
                return []
        return [dict(row) for row in rows]

    def purge_before(self, cutoff_ms: int, batch: int) -> int:
        """Delete up to ``batch`` rows created before ``cutoff_ms``, oldest first."""
        with self._lock:
            try:
                with self._db.transaction() as cur:
                    cur.execute(
                        "DELETE FROM agent_message_status WHERE msg_key IN"
                        " (SELECT msg_key FROM agent_message_status WHERE created_at < ?"
                        "  ORDER BY created_at LIMIT ?)",
                        (int(cutoff_ms), max(1, int(batch))),
                    )
                    return cur.rowcount if cur.rowcount > 0 else 0
            except sqlite3.Error as err:
                log.warning("agent message status purge failed: %s", err)
                return 0
