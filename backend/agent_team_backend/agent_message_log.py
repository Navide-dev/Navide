"""Append-only persistence for the inter-CLI message log.

The renderer's message log (`useAgentMessaging`) is a capped in-memory list
that dies with the window. This store mirrors it into the global
``<app_data>/navide.db`` so it survives a reload or a restart. The log is
cross-workspace by construction (a message can address a pane in another
workspace), so it lives in the global database, not a per-workspace one.

``uid`` is supplied by the renderer (``<boot-hex>:<local-seq>``) and is
globally unique; the backend never mints ids, which keeps re-sending the same
row idempotent (upsert). ``uid`` is an opaque key — it is *not* ordered, so
every read and the prune order by ``created_at`` plus the backend-assigned
``seq`` insertion counter, which breaks the ties that ``created_at``
(millisecond resolution) produces for a fan-out queued in one tick.
``from``/``to`` are reserved-ish words in SQL, hence the
``sender``/``recipient`` columns.

Rows are kept for the user's retention setting (``retention_days``: 30 days
by default, or no limit), not by count: ``purge_expired`` removes what has aged
out in small batches from a background loop, so a write never pays for it.
Every read is an index range with a LIMIT (see ``_add_lookup_indexes``), so its
cost does not grow with the number of rows kept.

Surviving a backend restart is this store's entire purpose, so — unlike
history_store, which serves hot per-run tails — there is no in-memory mirror:
``tail()`` always reads the database, and what it returns is exactly what is
persisted. A sqlite failure is logged and swallowed, never raised at the
caller; it simply means the data was not persisted.
"""

from __future__ import annotations

import heapq
import logging
import sqlite3
from threading import RLock
from typing import Any

from .db import Database

log = logging.getLogger("agent_team_backend.agent_message_log")

_COMPONENT = "agent_message_log"

MAX_ROWS = 500  # the most rows one read returns (a page, not what is kept)
# Cap a batch so a renderer bug cannot block the event loop (append() is a
# synchronous sqlite call made from an async handler). The renderer sends a
# handful of rows at a time; its whole in-memory log is 500 rows.
MAX_APPEND_ROWS = MAX_ROWS * 2

#: kv key of the retention setting: days as an int, JSON null for "keep
#: everything". Absent means DEFAULT_RETENTION_DAYS.
RETENTION_KV_KEY = "agent_message_log.retention_days"
DEFAULT_RETENTION_DAYS = 30
MAX_RETENTION_DAYS = 36500
DAY_MS = 86_400_000
#: Rows one purge batch deletes. Small enough that a batch holds the write lock
#: for milliseconds, so a purge of a large backlog never stalls a send.
PURGE_BATCH_ROWS = 1000
_UNSET = object()
# Characters, not bytes: a CJK message can occupy ~3x this in UTF-8.
MAX_CONTENT_CHARS = 64 * 1024  # one runaway message must not bloat the db
_TRUNCATION_MARKER = "…[truncated]"

_STATUSES = ("queued", "delivering", "delivered", "failed", "cancelled")
# Message kinds Navide writes itself. NULL means an ordinary agent-sent message,
# which is what every row written before this column existed is.
#
# "fallback" is a spawned pane's turn forwarded by Navide because the pane ended
# it without writing the report it was asked for. Unlike a notice it is an
# ordinary message in every other respect — it has a real sender and can be
# resent — so only the label is Navide's.
#
# "ack" is a bare acknowledgement an agent sent through cli_send(kind="ack"):
# it is written to this log for the user to read and is never injected into the
# recipient's pane, so it is the one kind the recipient never sees.
_KINDS = ("notice", "fallback", "ack")
# Mirrors the frontend's clearMessageLog rule: in-flight messages survive.
DEFAULT_KEEP_STATUSES = ("queued", "delivering")

_COLUMNS = (
    "uid",
    "created_at",
    "status",
    "sender",
    "recipient",
    "content",
    "reason",
    "delivered_at",
    "remote",
    "remote_workspace",
    "sender_agent",
    "recipient_agent",
    "kind",
    "reply_to",
    "correlation_id",
    "sender_workspace",
    "recipient_workspace",
    "envelope_flags",
)

# Final at the uid's first insert, NULL included: a re-append must neither
# erase a stamp (the pane may have closed since) nor fill in a missing one (a
# same-name pane may have appeared since and would claim the row).
_STAMP_ONCE = ("sender_workspace", "recipient_workspace")

# Upsert: everything but the primary key, ``seq`` and the stamps is refreshed.
# Keeping the original ``seq`` is what makes a re-append (the frontend folds a
# pending status patch into a pending append row) keep its place in the log.
_CONFLICT_UPDATE = ", ".join(
    f"{c} = excluded.{c}" for c in _COLUMNS if c != "uid" and c not in _STAMP_ONCE
)


def _create_schema(cur: sqlite3.Cursor) -> None:
    cur.execute(
        "CREATE TABLE agent_message_log ("
        " uid TEXT PRIMARY KEY,"
        " created_at INTEGER NOT NULL,"
        " status TEXT NOT NULL,"
        " sender TEXT NOT NULL,"
        " recipient TEXT NOT NULL,"
        " content TEXT NOT NULL,"
        " reason TEXT,"
        " delivered_at INTEGER,"
        " remote TEXT,"
        " remote_workspace TEXT)"
    )
    cur.execute(
        "CREATE INDEX agent_message_log_created ON agent_message_log (created_at, uid)"
    )


def _add_seq(cur: sqlite3.Cursor) -> None:
    """v2: the insertion counter that breaks ``created_at`` ties.

    Existing rows are backfilled in ``created_at`` order — the best order
    available for data written before the counter existed.
    """
    cur.execute(
        "ALTER TABLE agent_message_log ADD COLUMN seq INTEGER NOT NULL DEFAULT 0"
    )
    existing = cur.execute(
        "SELECT uid FROM agent_message_log ORDER BY created_at ASC, uid ASC"
    ).fetchall()
    for seq, row in enumerate(existing, start=1):
        cur.execute(
            "UPDATE agent_message_log SET seq = ? WHERE uid = ?", (seq, row["uid"])
        )
    cur.execute("DROP INDEX IF EXISTS agent_message_log_created")
    cur.execute(
        "CREATE INDEX agent_message_log_created ON agent_message_log (created_at, seq)"
    )


def _add_agent_keys(cur: sqlite3.Cursor) -> None:
    """v3: which CLI vendor each side of a message is.

    Rows written before these columns existed keep NULL — the log panel shows a
    handle with no vendor rather than guessing one, because a pane can be
    rebuilt onto a different CLI and the registry only knows what is running
    now, not what sent the message back then.
    """
    cur.execute("ALTER TABLE agent_message_log ADD COLUMN sender_agent TEXT")
    cur.execute("ALTER TABLE agent_message_log ADD COLUMN recipient_agent TEXT")


def _add_kind(cur: sqlite3.Cursor) -> None:
    """v4: who authored a message — Navide itself, or an agent.

    Rows written before this column keep NULL, which reads as "an ordinary
    message". That is right for every one of them: the only kind is the
    delivery-failure notice, which did not exist when they were written.
    """
    cur.execute("ALTER TABLE agent_message_log ADD COLUMN kind TEXT")


def _add_threading(cur: sqlite3.Cursor) -> None:
    """v5: how a message names itself, and what it answers.

    Both were renderer-memory-only, which made the MCP tools weaker than the
    bare-line protocol they mirror: a reply linked to its original in the log
    panel, but a recipient reading its own mail over MCP could not see either
    the link or the id the sender knows the message by.

    ``reply_to`` is the ``uid`` of the row this message answers, in this
    table's own namespace. ``correlation_id`` is the routing key the sending
    side minted (``<paneId>:<seq>`` for a window-to-window send,
    ``<paneId>:mcp:<hex>`` for one from ``cli_send``) and is the ONE string
    both ends hold. It is NULL for a message between two panes of a single
    window: that message is never routed, so no such key is ever minted, and
    both ends already share this row's ``uid``.

    Rows written before this migration keep NULL for both. Nothing can be
    backfilled — neither value was ever persisted, so the link a pre-existing
    reply had is simply not recoverable.
    """
    cur.execute("ALTER TABLE agent_message_log ADD COLUMN reply_to TEXT")
    cur.execute("ALTER TABLE agent_message_log ADD COLUMN correlation_id TEXT")


def _add_workspaces(cur: sqlite3.Cursor) -> None:
    """v6: which workspace each side of a message belonged to.

    Stamped by the backend as a row is written (see
    ``agent_messaging.workspace_of_name``), never taken from the renderer. A
    name alone cannot say this: a bare name is unique only inside one window,
    and a qualified one only while no other workspace shares its folder name.

    Rows written before this migration keep NULL and belong to no workspace —
    nothing scoped by workspace (the plugin ``agents`` API) ever returns them.
    """
    cur.execute("ALTER TABLE agent_message_log ADD COLUMN sender_workspace TEXT")
    cur.execute("ALTER TABLE agent_message_log ADD COLUMN recipient_workspace TEXT")


#: Tokens ``envelope_flags`` may hold; anything else is dropped on write.
_ENVELOPE_FLAGS = ("routed", "external", "no-reply-route", "opening")


def _add_envelope_flags(cur: sqlite3.Cursor) -> None:
    """v9: how the renderer fenced a routed row's envelope.

    Space-separated tokens from ``_ENVELOPE_FLAGS``: ``routed`` on every row the
    backend routed, plus ``external`` (fenced as outside content) and
    ``no-reply-route`` (the sender has no inbox), and ``opening`` on a pane's
    first task that had to wait. A renderer that revives a
    row it left queued before an App restart rebuilds the same envelope from
    them. NULL on older rows, which the renderer then fences as external.
    """
    cur.execute("ALTER TABLE agent_message_log ADD COLUMN envelope_flags TEXT")


def _coerce_envelope_flags(value: Any) -> str | None:
    if value is None:
        return None
    tokens = [t for t in str(value).split() if t in _ENVELOPE_FLAGS]
    return " ".join(dict.fromkeys(tokens)) or None


def _add_lookup_indexes(cur: sqlite3.Cursor) -> None:
    """v7: an index for every way a row is looked up, now that the table is no
    longer capped at 500 rows.

    Each read is an equality on one leading column followed by the
    ``(created_at, seq)`` order it pages in, so SQLite walks the index
    backwards from the newest row and stops at the LIMIT — the cost is the
    page size, not the table size. Indexes only: no row is moved or rewritten.
    """
    cur.execute(
        "CREATE INDEX IF NOT EXISTS agent_message_log_sender"
        " ON agent_message_log (sender, created_at, seq)"
    )
    cur.execute(
        "CREATE INDEX IF NOT EXISTS agent_message_log_recipient"
        " ON agent_message_log (recipient, created_at, seq)"
    )
    cur.execute(
        "CREATE INDEX IF NOT EXISTS agent_message_log_recipient_status"
        " ON agent_message_log (recipient, status, created_at, seq)"
    )
    cur.execute(
        "CREATE INDEX IF NOT EXISTS agent_message_log_correlation"
        " ON agent_message_log (correlation_id)"
    )


#: Rows 0.2.53 and older keep; they prune everything past it on every append.
LEGACY_KEPT_ROWS = 500
_DELETE_PERMIT_TABLE = "agent_message_log_delete_permit"


def _guard_rows_from_old_prune(cur: sqlite3.Cursor) -> None:
    """v8: rows past the newest LEGACY_KEPT_ROWS survive an older app.

    0.2.53 and older keep only the newest 500 rows and delete the rest on
    every append, so going back to one would erase everything this version
    kept by retention instead. The trigger lives in the database file, so it
    runs under the old app too: it skips the delete of any row with at least
    LEGACY_KEPT_ROWS newer rows (the rows an old app cannot show anyway)
    unless the permit row is present. This store's own deletes (retention,
    clear) write the permit inside their transaction, so they are unaffected;
    an old app's clear still removes what it shows.
    """
    cur.execute(f"CREATE TABLE IF NOT EXISTS {_DELETE_PERMIT_TABLE} (id INTEGER PRIMARY KEY CHECK (id = 1))")
    cur.execute(
        "CREATE TRIGGER IF NOT EXISTS agent_message_log_keep_hidden_rows"
        " BEFORE DELETE ON agent_message_log"
        f" WHEN NOT EXISTS (SELECT 1 FROM {_DELETE_PERMIT_TABLE})"
        " AND (SELECT COUNT(*) FROM (SELECT 1 FROM agent_message_log AS newer"
        "  WHERE (newer.created_at, newer.seq) > (OLD.created_at, OLD.seq)"
        f"  LIMIT {LEGACY_KEPT_ROWS})) >= {LEGACY_KEPT_ROWS}"
        " BEGIN SELECT RAISE(IGNORE); END"
    )


def _delete_permitted(cur: sqlite3.Cursor, sql: str, params: tuple[Any, ...] = ()) -> int:
    """Run one DELETE on agent_message_log past the v8 guard; returns rows deleted.

    Call inside the caller's transaction: a failure rolls the permit back too.
    """
    cur.execute(f"INSERT OR IGNORE INTO {_DELETE_PERMIT_TABLE} (id) VALUES (1)")
    cur.execute(sql, params)
    deleted = cur.rowcount if cur.rowcount > 0 else 0
    cur.execute(f"DELETE FROM {_DELETE_PERMIT_TABLE}")
    return deleted


def parse_cursor(value: Any) -> tuple[int, int] | None:
    """A ``before`` cursor (``"<created_at>:<seq>"``) as a tuple, or None."""
    if not value:
        return None
    created, _, seq = str(value).partition(":")
    try:
        return int(created), int(seq)
    except ValueError:
        return None


def _cursor_of(row: dict[str, Any]) -> str:
    return f"{row['created_at']}:{row['seq']}"


def _clamp_content(content: str) -> str:
    if len(content) <= MAX_CONTENT_CHARS:
        return content
    keep = MAX_CONTENT_CHARS - len(_TRUNCATION_MARKER)
    return content[:keep] + _TRUNCATION_MARKER


def _coerce_status(value: Any) -> str:
    text = str(value)
    return text if text in _STATUSES else "failed"


def _coerce_kind(value: Any) -> str | None:
    """Only a kind this app writes survives; anything else stores as NULL.

    The panel reads this to decide what a row *is* (it suppresses Resend on a
    notice), so an unrecognized value must degrade to "ordinary message" rather
    than reach the UI.
    """
    if value is None:
        return None
    text = str(value)
    return text if text in _KINDS else None


def _optional_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        # OverflowError: json.loads accepts the non-standard `Infinity`
        # literal, and int(inf) raises.
        return None


def _optional_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value)
    return text or None


def _normalize(row: Any) -> dict[str, Any] | None:
    """A storable row, or None when the input is unusable."""
    if not isinstance(row, dict):
        return None
    uid = str(row.get("uid") or "")
    created_at = _optional_int(row.get("created_at"))
    if not uid or created_at is None:
        return None
    if row.get("status") is None or row.get("content") is None:
        return None
    return {
        "uid": uid,
        "created_at": created_at,
        "status": _coerce_status(row.get("status")),
        "sender": str(row.get("sender") or ""),
        "recipient": str(row.get("recipient") or ""),
        "content": _clamp_content(str(row.get("content"))),
        "reason": _optional_text(row.get("reason")),
        "delivered_at": _optional_int(row.get("delivered_at")),
        "remote": _optional_text(row.get("remote")),
        "remote_workspace": _optional_text(row.get("remote_workspace")),
        "sender_agent": _optional_text(row.get("sender_agent")),
        "recipient_agent": _optional_text(row.get("recipient_agent")),
        "kind": _coerce_kind(row.get("kind")),
        "reply_to": _optional_text(row.get("reply_to")),
        "correlation_id": _optional_text(row.get("correlation_id")),
        "sender_workspace": _optional_text(row.get("sender_workspace")),
        "recipient_workspace": _optional_text(row.get("recipient_workspace")),
        "envelope_flags": _coerce_envelope_flags(row.get("envelope_flags")),
    }


def _safe_normalize(row: Any) -> dict[str, Any] | None:
    """``_normalize`` that can never take the rest of the batch down."""
    try:
        return _normalize(row)
    except Exception as err:  # one hostile value must skip only its own row
        log.warning("agent message log row skipped: %s", err)
        return None


def _index_queued_rows(cur: sqlite3.Cursor) -> None:
    """v10: every row still waiting, however old, without a table scan."""
    cur.execute(
        "CREATE INDEX IF NOT EXISTS agent_message_log_queued"
        " ON agent_message_log (created_at, seq) WHERE status = 'queued'"
    )


class AgentMessageLog:
    """Thread-safe append-only message log backed only by the database."""

    def __init__(self, db: Database) -> None:
        self._lock = RLock()
        self._db = db
        self._db.migrate(_COMPONENT, 1, _create_schema)
        self._db.migrate(_COMPONENT, 2, _add_seq)
        self._db.migrate(_COMPONENT, 3, _add_agent_keys)
        self._db.migrate(_COMPONENT, 4, _add_kind)
        self._db.migrate(_COMPONENT, 5, _add_threading)
        self._db.migrate(_COMPONENT, 6, _add_workspaces)
        self._db.migrate(_COMPONENT, 7, _add_lookup_indexes)
        self._db.migrate(_COMPONENT, 8, _guard_rows_from_old_prune)
        self._db.migrate(_COMPONENT, 9, _add_envelope_flags)
        self._db.migrate(_COMPONENT, 10, _index_queued_rows)
        self._seq = self._read_max_seq()

    def _read_max_seq(self) -> int:
        try:
            with self._db.transaction() as cur:
                row = cur.execute(
                    "SELECT MAX(seq) AS n FROM agent_message_log"
                ).fetchone()
        except sqlite3.Error as err:
            log.warning("agent message log seq seed failed: %s", err)
            return 0
        return int(row["n"] or 0) if row is not None else 0

    # ───────────────────────── Writing ──────────────────────────────
    def append(self, rows: list[dict[str, Any]]) -> int:
        """Persist a batch of rows; returns how many were written.

        Unusable rows are skipped, a uid repeated inside the batch keeps only
        its last occurrence, and anything beyond ``MAX_APPEND_ROWS`` is
        dropped. A failed write is logged and 0 is returned — nothing was
        persisted, and ``tail()`` will say so.
        """
        rows = list(rows or [])
        if len(rows) > MAX_APPEND_ROWS:
            log.warning(
                "agent message log batch of %d rows truncated to %d",
                len(rows),
                MAX_APPEND_ROWS,
            )
            rows = rows[-MAX_APPEND_ROWS:]  # the newest are the ones kept anyway
        # dict keyed by uid: a duplicate inside one batch would otherwise be
        # inserted twice, with the later status lost to the upsert.
        clean: dict[str, dict[str, Any]] = {}
        for row in rows:
            normalized = _safe_normalize(row)
            if normalized is not None:
                clean[normalized["uid"]] = normalized
        if not clean:
            return 0
        with self._lock:
            seq = self._seq
            values = []
            for row in clean.values():
                seq += 1
                values.append(tuple(row[col] for col in _COLUMNS) + (seq,))
            try:
                with self._db.transaction() as cur:
                    cur.executemany(
                        "INSERT INTO agent_message_log"
                        f" ({', '.join(_COLUMNS)}, seq)"
                        f" VALUES ({', '.join('?' * (len(_COLUMNS) + 1))})"
                        f" ON CONFLICT(uid) DO UPDATE SET {_CONFLICT_UPDATE}",
                        values,
                    )
            except sqlite3.Error as err:
                log.warning("agent message log append failed: %s", err)
                return 0
            self._seq = seq
        return len(clean)

    def update(self, updates: list[dict[str, Any]]) -> int:
        """Apply ``{uid, status, reason?, delivered_at?}`` patches.

        Only the provided fields are written. An unknown uid is a silent
        no-op — its row may have been pruned. Returns the rows touched.
        """
        touched = 0
        with self._lock:
            try:
                with self._db.transaction() as cur:
                    for update in updates or []:
                        if not isinstance(update, dict):
                            continue
                        uid = str(update.get("uid") or "")
                        if not uid:
                            continue
                        fields: dict[str, Any] = {}
                        if update.get("status") is not None:
                            fields["status"] = _coerce_status(update["status"])
                        if "reason" in update:
                            fields["reason"] = _optional_text(update["reason"])
                        if "delivered_at" in update:
                            fields["delivered_at"] = _optional_int(update["delivered_at"])
                        if not fields:
                            continue
                        cur.execute(
                            "UPDATE agent_message_log SET"
                            f" {', '.join(f'{k} = ?' for k in fields)}"
                            # A window that lost a row must not undo another's delivery.
                            " WHERE uid = ? AND NOT (status = 'delivered' AND ?)",
                            (*fields.values(), uid, "window-reloaded" in (fields.get("reason") or "")),
                        )
                        touched += cur.rowcount if cur.rowcount > 0 else 0
            except sqlite3.Error as err:
                log.warning("agent message log update failed: %s", err)
                return 0
        return touched

    def clear(self, keep_statuses: list[str] | None = None) -> int:
        """Delete every row whose status is not in ``keep_statuses``.

        Defaults to keeping ``queued``/``delivering``, mirroring the
        frontend's clearMessageLog rule. Returns the rows deleted.
        """
        keep = [str(s) for s in (
            DEFAULT_KEEP_STATUSES if keep_statuses is None else keep_statuses
        )]
        with self._lock:
            try:
                with self._db.transaction() as cur:
                    if keep:
                        return _delete_permitted(
                            cur,
                            "DELETE FROM agent_message_log WHERE status NOT IN"
                            f" ({', '.join('?' * len(keep))})",
                            tuple(keep),
                        )
                    return _delete_permitted(cur, "DELETE FROM agent_message_log")
            except sqlite3.Error as err:
                log.warning("agent message log clear failed: %s", err)
                return 0

    # ───────────────────────── Reading ──────────────────────────────
    def pending_incoming(self, recipient: str, limit: int = MAX_ROWS) -> list[dict[str, Any]]:
        """Messages addressed to `recipient` that have not been delivered yet.

        The recipient's view of the queue, which nothing else here offers: every
        other read is the sender's. An agent deep in its own work is exactly the
        one that cannot be typed into, so "is anything waiting for me?" had no
        answer at all — the queue itself lives in the receiving window's memory,
        and this table was only ever read back as one flat tail.

        Matched on the recipient's messaging name, which is what the renderer
        wrote: a pane renamed since a message was queued stops matching it, and
        reports nothing rather than someone else's mail.

        "delivering" counts as pending on purpose — it means the injection is in
        flight, not that it landed.
        """
        recipient = str(recipient or "")
        if not recipient:
            return []
        limit = max(1, min(int(limit), MAX_ROWS))
        with self._lock:
            try:
                with self._db.transaction() as cur:
                    found = self._newest_by_status(
                        cur, _COLUMNS, recipient, ("queued", "delivering"), limit
                    )
            except sqlite3.Error as err:
                log.warning("agent message log pending read failed: %s", err)
                return []
        return found

    def incoming(
        self,
        recipient: str,
        include_delivered: bool = False,
        limit: int = MAX_ROWS,
    ) -> list[dict[str, Any]]:
        """Full-text version of ``pending_incoming``: what was actually said.

        ``pending_incoming`` exists to answer "is anything waiting?", so its
        caller flattens each body to a short one-line excerpt. That left the
        recipient as the one party who could not read its own mail, while it
        could read another pane's raw log wholesale. This closes that gap: the
        ``content`` here is the stored body verbatim — never shortened, and
        never whitespace-collapsed, so indentation, blank lines and code blocks
        arrive as the sender wrote them.

        "Verbatim" means as stored, which is not always as sent: ``append``
        clamps a body longer than ``MAX_CONTENT_CHARS`` (64K *characters*, so a
        CJK message costs ~3x that in UTF-8) down to that length with a
        ``…[truncated]`` marker. Nothing here can recover what the write threw
        away, so a body ending in that marker was cut at ingest, not by this
        read.

        ``include_delivered`` off (the default) selects the same statuses as
        ``pending_incoming`` — ``queued`` and ``delivering``, the second being
        an injection in flight rather than one that landed. Turning it on adds
        ``delivered``, which is how a recipient re-reads a message it has
        already been handed; ``failed`` and ``cancelled`` stay out either way,
        since neither was ever put in front of this agent.

        Ordered by ``created_at`` then ``seq``, oldest first — the same order
        every other read here uses, and for the same reason: ``uid`` is minted
        by the renderer as ``<boot-hex>:<local-seq>``, an opaque key that sorts
        lexically (``a3f9:100`` before ``a3f9:2``) and restarts at each boot, so
        it says nothing about when a row was written. ``created_at`` alone is
        not enough either, because it is millisecond-resolution ``Date.now()``
        and a fan-out queued in one tick ties on it; ``seq``, the backend's
        insertion counter, breaks those ties. ``limit`` keeps the *newest*
        matching rows (then returns that window oldest first), matching
        ``pending_incoming`` and ``tail``.

        Each row carries ``uid``, ``sender``, ``status``, ``content``, ``kind``,
        ``created_at``, ``reply_to`` and ``correlation_id`` (see
        ``_add_threading`` for the last two — both NULL for a message between
        two panes of one window, which is never routed and so never named by
        anything but its ``uid``). ``kind`` is what separates a peer's message (NULL)
        from something Navide wrote about the caller's own traffic
        (``notice``) or a spawned pane's unreported turn (``fallback``) — a
        caller that treats every row as peer mail will answer Navide.

        A caller must not read too much into an empty list: a sqlite failure
        is logged and swallowed, as everywhere else in this module, and comes
        back as ``[]`` — indistinguishable from a genuinely empty inbox, so
        "no rows" is never proof that nothing was sent. Rows older than the
        retention setting are gone, too.
        """
        recipient = str(recipient or "")
        if not recipient:
            return []
        limit = max(1, min(int(limit), MAX_ROWS))
        statuses = ("queued", "delivering", "delivered") if include_delivered else (
            "queued", "delivering"
        )
        columns = (
            "uid",
            "sender",
            "status",
            "content",
            "kind",
            "created_at",
            "reply_to",
            "correlation_id",
        )
        with self._lock:
            try:
                with self._db.transaction() as cur:
                    found = self._newest_by_status(cur, columns, recipient, statuses, limit)
            except sqlite3.Error as err:
                log.warning("agent message log incoming read failed: %s", err)
                return []
        return found

    @staticmethod
    def _newest(
        cur: sqlite3.Cursor,
        columns: tuple[str, ...],
        where: str,
        params: tuple[Any, ...],
        limit: int,
        before: tuple[int, int] | None = None,
    ) -> list[dict[str, Any]]:
        """The newest ``limit`` rows matching ``where`` (equalities on an
        index's leading columns), newest first, each with its ``seq``.
        ``before`` keeps only rows older than that ``(created_at, seq)``."""
        if before is not None:
            where += " AND (created_at, seq) < (?, ?)"
            params = (*params, *before)
        cols = ", ".join(dict.fromkeys((*columns, "seq")))
        return [
            dict(row)
            for row in cur.execute(
                f"SELECT {cols} FROM agent_message_log WHERE {where}"
                " ORDER BY created_at DESC, seq DESC LIMIT ?",
                (*params, limit),
            ).fetchall()
        ]

    @classmethod
    def _merge_newest(cls, parts: list[list[dict[str, Any]]], limit: int) -> list[dict[str, Any]]:
        """Merge newest-first lists into one newest-first list of ``limit``,
        each uid once."""
        seen: set[str] = set()
        out: list[dict[str, Any]] = []
        for row in heapq.merge(*parts, key=lambda r: (r["created_at"], r["seq"]), reverse=True):
            if row["uid"] in seen:
                continue
            seen.add(row["uid"])
            out.append(row)
            if len(out) >= limit:
                break
        return out

    @classmethod
    def _newest_by_status(
        cls,
        cur: sqlite3.Cursor,
        columns: tuple[str, ...],
        recipient: str,
        statuses: tuple[str, ...],
        limit: int,
    ) -> list[dict[str, Any]]:
        """One indexed read per status, merged; oldest first, without ``seq``
        unless it was asked for."""
        parts = [
            cls._newest(cur, (*columns, "uid"), "recipient = ? AND status = ?", (recipient, status), limit)
            for status in statuses
        ]
        rows = cls._merge_newest(parts, limit)
        keep = set(columns)
        return [{k: v for k, v in row.items() if k in keep} for row in reversed(rows)]

    def history(
        self, names: list[str], limit: int = 50, before: Any = None
    ) -> tuple[list[dict[str, Any]], str | None]:
        """Rows ``names`` sent or received, newest ``limit`` older than the
        ``before`` cursor, returned oldest first, plus the cursor of the next
        (older) page or None when there is none.

        Two indexed reads per name (as sender, as recipient), each stopping at
        ``limit + 1`` rows, so a page costs the same however long the history.
        """
        names = sorted({str(n) for n in names if n})
        if not names:
            return [], None
        limit = max(1, min(int(limit), MAX_ROWS))
        cursor = parse_cursor(before)
        with self._lock:
            try:
                with self._db.transaction() as cur:
                    parts = [
                        self._newest(cur, _COLUMNS, f"{side} = ?", (name,), limit + 1, cursor)
                        for name in names
                        for side in ("sender", "recipient")
                    ]
            except sqlite3.Error as err:
                log.warning("agent message log history read failed: %s", err)
                return [], None
        rows = self._merge_newest(parts, limit + 1)
        more = len(rows) > limit
        rows = rows[:limit]
        next_cursor = _cursor_of(rows[-1]) if more and rows else None
        return list(reversed(rows)), next_cursor

    # ───────────────────────── Retention ────────────────────────────
    def retention_days(self) -> int | None:
        """Days a row is kept; None keeps everything. 30 until the user sets it."""
        value = self._db.kv_get(RETENTION_KV_KEY, _UNSET)
        if value is _UNSET:
            return DEFAULT_RETENTION_DAYS
        if value is None:
            return None
        try:
            days = int(value)
        except (TypeError, ValueError, OverflowError):
            return DEFAULT_RETENTION_DAYS
        return min(max(days, 1), MAX_RETENTION_DAYS)

    def set_retention_days(self, days: int | None, *, now: int) -> int | None:
        """Store the setting (None = keep everything); raises ValueError for a
        value outside 1..MAX_RETENTION_DAYS."""
        if days is not None:
            if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= MAX_RETENTION_DAYS:
                raise ValueError(f"retention_days must be 1..{MAX_RETENTION_DAYS} or null")
        self._db.kv_set(RETENTION_KV_KEY, days, now=now)
        return days

    def cutoff_ms(self, now_ms: int) -> int | None:
        """Rows created before this are expired; None when nothing expires."""
        days = self.retention_days()
        return None if days is None else now_ms - days * DAY_MS

    def purge_expired(self, now_ms: int, batch: int = PURGE_BATCH_ROWS) -> int:
        """Delete up to ``batch`` rows older than the retention setting, oldest
        first; returns how many. The caller repeats while a full batch comes
        back, yielding in between (see app._message_log_purge_loop)."""
        cutoff = self.cutoff_ms(now_ms)
        if cutoff is None:
            return 0
        with self._lock:
            try:
                with self._db.transaction() as cur:
                    return _delete_permitted(
                        cur,
                        "DELETE FROM agent_message_log WHERE uid IN"
                        " (SELECT uid FROM agent_message_log WHERE created_at < ?"
                        "  ORDER BY created_at, seq LIMIT ?)",
                        (cutoff, max(1, int(batch))),
                    )
            except sqlite3.Error as err:
                log.warning("agent message log purge failed: %s", err)
                return 0

    def by_correlation(self, keys: list[str]) -> dict[str, dict[str, Any]]:
        """``sender``, ``content``, ``created_at`` and ``status`` of the newest row per
        routing key (both windows of a routed message log it under the same
        key). A key the log has pruned — or a sqlite failure, logged and
        swallowed — is simply absent from the result."""
        keys = sorted({str(k) for k in keys if k})[:MAX_ROWS]
        if not keys:
            return {}
        with self._lock:
            try:
                with self._db.transaction() as cur:
                    found = cur.execute(
                        "SELECT correlation_id, sender, content, created_at, status FROM agent_message_log"
                        f" WHERE correlation_id IN ({', '.join('?' * len(keys))})"
                        " ORDER BY created_at ASC, seq ASC",
                        keys,
                    ).fetchall()
            except sqlite3.Error as err:
                log.warning("agent message log correlation read failed: %s", err)
                return {}
        return {
            row["correlation_id"]: {"sender": row["sender"], "content": row["content"],
                                    "created_at": row["created_at"], "status": row["status"]}
            for row in found
        }

    def receipts(self, keys: list[str], since_ms: int = 0) -> dict[str, dict[str, Any]] | None:
        """Each routed message as the window that took it logged it, by
        routing key. A key no window has taken is absent; None means the log
        could not be read. Only the taking window's row carries the ``routed``
        flag; the sender's own row has the same key. ``since_ms`` is when the
        message was sent: a window's own keys start over when it reloads."""
        keys = sorted({str(k) for k in keys if k})[:MAX_ROWS]
        with self._lock:
            try:
                with self._db.transaction() as cur:
                    found = cur.execute(
                        "SELECT correlation_id, status, created_at FROM agent_message_log"
                        f" WHERE correlation_id IN ({', '.join('?' * len(keys))})"
                        " AND created_at >= ? AND ' ' || envelope_flags || ' ' LIKE '% routed %'"
                        " ORDER BY created_at ASC, seq ASC",
                        (*keys, int(since_ms)),
                    ).fetchall()
            except sqlite3.Error as err:
                log.warning("agent message log receipt read failed: %s", err)
                return None
        return {row["correlation_id"]: dict(row) for row in found}

    def cancel_queued(self, correlation_id: str) -> bool:
        """Withdraw a message no window holds, so no restart revives it.

        False, and nothing changed, unless the log shows it still waiting for a
        pane here: it may be on another machine (no row of a pane here), or on
        its way in (``delivering``)."""
        with self._lock:
            try:
                with self._db.transaction() as cur:
                    cur.execute(
                        "UPDATE agent_message_log SET status = 'cancelled'"
                        " WHERE correlation_id = ? AND status = 'queued'"
                        " AND EXISTS (SELECT 1 FROM agent_message_log WHERE correlation_id = ?"
                        "  AND status = 'queued' AND recipient_workspace > '')"
                        " AND NOT EXISTS (SELECT 1 FROM agent_message_log WHERE correlation_id = ?"
                        "  AND status = 'delivering')",
                        (correlation_id,) * 3,
                    )
                    return cur.rowcount > 0
            except sqlite3.Error as err:
                log.warning("agent message log cancel failed: %s", err)
                return False

    def tail(self, limit: int = MAX_ROWS, *, with_queued: bool = False) -> list[dict[str, Any]]:
        """The most recent rows, newest last — the renderer's array order.

        ``with_queued`` adds the older rows still waiting for a known pane: a
        restarted window must find them however many messages came after.

        Always a database read: this store exists to survive restarts, so a
        read must never report anything but what is actually persisted.
        """
        limit = max(1, min(int(limit), MAX_ROWS))
        with self._lock:
            try:
                with self._db.transaction() as cur:
                    found = cur.execute(
                        f"SELECT {', '.join(_COLUMNS)} FROM agent_message_log"
                        " ORDER BY created_at DESC, seq DESC LIMIT ?",
                        (limit,),
                    ).fetchall()
                    if with_queued:
                        seen = {row["uid"] for row in found}
                        found += [row for row in cur.execute(
                            f"SELECT {', '.join(_COLUMNS)} FROM agent_message_log"
                            " WHERE status = 'queued' AND recipient_workspace > ''"
                            " ORDER BY created_at DESC, seq DESC LIMIT ?",
                            (MAX_ROWS,),
                        ).fetchall() if row["uid"] not in seen]
            except sqlite3.Error as err:
                log.warning("agent message log read failed: %s", err)
                return []
        return [dict(row) for row in reversed(found)]
