"""Channel persistence in the shared global ``navide.db`` (component ``channels``).

Only non-secret data lives here. Bot tokens and app secrets go to
``credential_vault.write_app_secret(f"channel-{platform}-{account}", ...)``.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import time
from dataclasses import dataclass
from typing import Any

from .. import prompt_skills
from ..db import Database
from .base import Location, is_shared_sender
from .inbound import chat_hash

log = logging.getLogger(__name__)

COMPONENT = "channels"
KV_ENABLED = "channels.enabled"
KV_SHARE_OPEN_NOTIFY = "channels.share_open_notify"
# A person's cap on chat lines into one pane per minute; absent or null: no cap (the default).
KV_CHAT_RATE_MAX = "channels.chat_rate_max"
CHAT_RATE_SETTING_MAX = 1000  # the largest cap the setting takes
# The language every chat-side text is written in; absent or null: the App's (the default).
KV_CHAT_LANGUAGE = "channels.chat_language"
# location key -> previews of the messages kept for a wake, so a restart can say which were lost
KV_WAKE_KEPT = "channels.wake_kept"
# the same, carried over from before a restart until each chat's bot is running to be told
KV_WAKE_LOST = "channels.wake_lost"
# location key -> how many replies its chat is still waiting on from the conversation log
KV_AWAITING_REPLIES = "channels.awaiting_replies"
# the same, carried over from before a restart until each chat's bot is running to be told
KV_LOST_REPLIES = "channels.lost_replies"


def _v1(cur: sqlite3.Cursor) -> None:
    cur.execute(
        "CREATE TABLE IF NOT EXISTS channel_accounts ("
        " platform TEXT PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 1,"
        " config_json TEXT NOT NULL DEFAULT '{}', updated_at INTEGER NOT NULL)"
    )
    cur.execute(
        "CREATE TABLE IF NOT EXISTS channel_pairing_requests ("
        " platform TEXT NOT NULL, code TEXT NOT NULL, sender_id TEXT NOT NULL,"
        " sender_name TEXT NOT NULL, chat_id TEXT NOT NULL, created_at INTEGER NOT NULL,"
        " PRIMARY KEY (platform, code))"
    )
    cur.execute(
        "CREATE TABLE IF NOT EXISTS channel_allow ("
        " platform TEXT NOT NULL, sender_id TEXT NOT NULL, sender_name TEXT NOT NULL,"
        " added_at INTEGER NOT NULL, PRIMARY KEY (platform, sender_id))"
    )
    cur.execute(
        "CREATE TABLE IF NOT EXISTS channel_bindings ("
        " pane_id TEXT PRIMARY KEY, platform TEXT NOT NULL, account TEXT NOT NULL,"
        " chat_id TEXT NOT NULL, thread_id TEXT NOT NULL DEFAULT '', title TEXT NOT NULL DEFAULT '',"
        " created_at INTEGER NOT NULL, UNIQUE (platform, account, chat_id, thread_id))"
    )
    cur.execute(
        "CREATE TABLE IF NOT EXISTS channel_offsets ("
        " platform TEXT NOT NULL, account TEXT NOT NULL, bot_id TEXT NOT NULL,"
        " offset INTEGER NOT NULL, PRIMARY KEY (platform, account))"
    )


def _v2(cur: sqlite3.Cursor) -> None:
    # Chats a bot has seen, so the pane picker survives a backend restart.
    cur.execute(
        "CREATE TABLE IF NOT EXISTS channel_chats ("
        " platform TEXT NOT NULL, chat_id TEXT NOT NULL, title TEXT NOT NULL DEFAULT '',"
        " kind TEXT NOT NULL DEFAULT 'group', supports_topics INTEGER NOT NULL DEFAULT 0,"
        " last_seen INTEGER NOT NULL, PRIMARY KEY (platform, chat_id))"
    )


def _v3(cur: sqlite3.Cursor) -> None:
    # Seen chats belong to the bot that saw them: a new token must not offer the
    # old bot's chats. Rows from v2 keep bot '' until their platform next starts.
    cur.execute(
        "CREATE TABLE channel_chats_v3 ("
        " platform TEXT NOT NULL, bot TEXT NOT NULL DEFAULT '', chat_id TEXT NOT NULL,"
        " title TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL DEFAULT 'group',"
        " supports_topics INTEGER NOT NULL DEFAULT 0, last_seen INTEGER NOT NULL,"
        " PRIMARY KEY (platform, bot, chat_id))"
    )
    cur.execute(
        "INSERT INTO channel_chats_v3 (platform, bot, chat_id, title, kind, supports_topics, last_seen)"
        " SELECT platform, '', chat_id, title, kind, supports_topics, last_seen FROM channel_chats"
    )
    cur.execute("DROP TABLE channel_chats")
    cur.execute("ALTER TABLE channel_chats_v3 RENAME TO channel_chats")


def _v4(cur: sqlite3.Cursor) -> None:
    # Two-way mirroring: how much of a pane's activity its chat receives, and
    # which bindings were auto-created for a child pane (parent_pane_id set).
    # Bindings made before mirroring keep what they agreed to: replies to the chat only.
    # New bindings always pass their level, so this default only reaches existing rows.
    cur.execute("ALTER TABLE channel_bindings ADD COLUMN verbosity TEXT NOT NULL DEFAULT 'replies'")
    cur.execute("ALTER TABLE channel_bindings ADD COLUMN parent_pane_id TEXT NOT NULL DEFAULT ''")
    cur.execute("ALTER TABLE channel_bindings ADD COLUMN auto INTEGER NOT NULL DEFAULT 0")


def _v5(cur: sqlite3.Cursor) -> None:
    # Several bots per platform: an account is (platform, account), and who may
    # talk to a bot is that bot's own list. Rows from v4 become account 'default',
    # which bindings, offsets and seen chats already use.
    cur.execute(
        "CREATE TABLE channel_accounts_v5 ("
        " platform TEXT NOT NULL, account TEXT NOT NULL DEFAULT 'default',"
        " enabled INTEGER NOT NULL DEFAULT 1, config_json TEXT NOT NULL DEFAULT '{}',"
        " updated_at INTEGER NOT NULL, PRIMARY KEY (platform, account))"
    )
    cur.execute(
        "INSERT INTO channel_accounts_v5 (platform, account, enabled, config_json, updated_at)"
        " SELECT platform, 'default', enabled, config_json, updated_at FROM channel_accounts"
    )
    cur.execute("DROP TABLE channel_accounts")
    cur.execute("ALTER TABLE channel_accounts_v5 RENAME TO channel_accounts")
    cur.execute(
        "CREATE TABLE channel_allow_v5 ("
        " platform TEXT NOT NULL, account TEXT NOT NULL DEFAULT 'default', sender_id TEXT NOT NULL,"
        " sender_name TEXT NOT NULL, added_at INTEGER NOT NULL, PRIMARY KEY (platform, account, sender_id))"
    )
    cur.execute(
        "INSERT INTO channel_allow_v5 (platform, account, sender_id, sender_name, added_at)"
        " SELECT platform, 'default', sender_id, sender_name, added_at FROM channel_allow"
    )
    cur.execute("DROP TABLE channel_allow")
    cur.execute("ALTER TABLE channel_allow_v5 RENAME TO channel_allow")
    # The bot a pairing request reached: its approval notice goes back through it.
    cur.execute("ALTER TABLE channel_pairing_requests ADD COLUMN account TEXT NOT NULL DEFAULT 'default'")


def _v6(cur: sqlite3.Cursor) -> None:
    # Waking a pane that is not online from its chat: the workspace and the conversation it
    # is resumed onto. Rows from v5 keep '' until their pane is next seen online; until then
    # an offline pane is only reported, as before.
    cur.execute("ALTER TABLE channel_bindings ADD COLUMN workspace_path TEXT NOT NULL DEFAULT ''")
    cur.execute("ALTER TABLE channel_bindings ADD COLUMN session_id TEXT NOT NULL DEFAULT ''")


def _v7(cur: sqlite3.Cursor) -> None:
    # How a sender got on the allowlist: "pairing" (a pairing code) or "invite" (a link
    # code), shown in Settings. Rows from v6 keep NULL: nothing recorded how they came.
    cur.execute("ALTER TABLE channel_allow ADD COLUMN source TEXT")


def _v8(cur: sqlite3.Cursor) -> None:
    # Chat messages taken off a platform (its offset already advanced) but not yet in a pane
    # or answered: what a restart would otherwise lose. Deleted once each one is settled.
    cur.execute(
        "CREATE TABLE IF NOT EXISTS channel_inbound ("
        " id INTEGER PRIMARY KEY AUTOINCREMENT, platform TEXT NOT NULL, account TEXT NOT NULL,"
        " payload TEXT NOT NULL, created_at REAL NOT NULL)"
    )


def _v9(cur: sqlite3.Cursor) -> None:
    # A binding outlives its pane: closing the pane parks it ("dormant") instead of deleting
    # it, so the chat can wake the conversation back or start a new one, until someone
    # unlinks it from the chat or from the window. `agent` is the CLI a wake or a new
    # conversation opens; `closed_at` is when the pane was closed (0 while it is active).
    cur.execute("ALTER TABLE channel_bindings ADD COLUMN state TEXT NOT NULL DEFAULT 'active'")
    cur.execute("ALTER TABLE channel_bindings ADD COLUMN agent TEXT NOT NULL DEFAULT ''")
    cur.execute("ALTER TABLE channel_bindings ADD COLUMN closed_at INTEGER NOT NULL DEFAULT 0")


def _v10(cur: sqlite3.Cursor) -> None:
    # A binding may target a commander (0.2.51) instead of its pane: '' keeps the pane, as
    # before. Only upgrading a pane to a commander sets it. `paused` holds a commander's
    # bindings while it is archived: kept, never deleted, and routed nowhere.
    cur.execute("ALTER TABLE channel_bindings ADD COLUMN commander_id TEXT NOT NULL DEFAULT ''")
    cur.execute("ALTER TABLE channel_bindings ADD COLUMN paused INTEGER NOT NULL DEFAULT 0")


def _v11(cur: sqlite3.Cursor) -> None:
    # Who a direct chat is with (0.2.57): on Discord and Slack its chat id is a channel's,
    # not the person's, so the allowlist is checked against this. '' = not known yet.
    cur.execute("ALTER TABLE channel_chats ADD COLUMN sender_id TEXT NOT NULL DEFAULT ''")


def _v12(cur: sqlite3.Cursor) -> None:
    # Chat messages that did not go out, to be sent again (channels.outbound): the text as it
    # was going out (masked if Guard was on). Never a file, never buttons (a button sent late would
    # answer a question that has moved on).
    cur.execute(
        "CREATE TABLE IF NOT EXISTS channel_outbound ("
        " id INTEGER PRIMARY KEY AUTOINCREMENT, platform TEXT NOT NULL, account TEXT NOT NULL,"
        " chat_id TEXT NOT NULL, thread_id TEXT NOT NULL, owner TEXT NOT NULL, text TEXT NOT NULL,"
        " tries INTEGER NOT NULL, next_at REAL NOT NULL, created_at REAL NOT NULL, expires_at REAL NOT NULL)"
    )


def _v13(cur: sqlite3.Cursor) -> None:
    # A binding may target a group chat (0.2.58) instead of a pane: '' keeps the pane, as
    # before. Such a row's pane_id is GROUP_CHAT_PANE_PREFIX + the chat's id, never a real
    # pane, so it stays out of bindings() and every pane path that reads it.
    cur.execute("ALTER TABLE channel_bindings ADD COLUMN group_chat_id TEXT NOT NULL DEFAULT ''")


def _v14(cur: sqlite3.Cursor) -> None:
    # Telegram updates already handled, so one handled but not yet past the stored offset
    # (a crash in between) is not handed to its pane again after a restart. Kept for
    # SEEN_UPDATE_TTL_S, as long as Telegram itself keeps an unconfirmed update.
    cur.execute(
        "CREATE TABLE IF NOT EXISTS channel_seen_updates ("
        " platform TEXT NOT NULL, account TEXT NOT NULL, bot_id TEXT NOT NULL, update_id INTEGER NOT NULL,"
        " seen_at REAL NOT NULL, PRIMARY KEY (platform, account, bot_id, update_id))"
    )
    cur.execute("CREATE INDEX IF NOT EXISTS channel_seen_updates_seen_at ON channel_seen_updates (seen_at)")


def _drop_outbound_at(cur: sqlite3.Cursor, loc: Location) -> None:
    """Forget the messages kept for ``loc`` (channels.outbound): it was unbound or paused."""
    cur.execute("DELETE FROM channel_outbound WHERE platform = ? AND account = ? AND chat_id = ? AND thread_id = ?",
                (loc.platform, loc.account, loc.chat_id, loc.thread_id))


DEFAULT_ACCOUNT = "default"
SEEN_UPDATE_TTL_S = 24 * 3600

# "replies": only answers to turns the chat started (the pre-mirror behaviour).
VERBOSITIES = ("replies", "minimal", "standard", "full")
# A bind that names no level mirrors nothing the chat did not ask for; the user
# picks a louder level explicitly when binding or later from the pane's chip.
DEFAULT_VERBOSITY = "replies"
# A group chat's chat sees its members' discussion unless the user picks another level.
GROUP_CHAT_DEFAULT_VERBOSITY = "standard"
# The pane_id column of a group chat binding: never a real pane id.
GROUP_CHAT_PANE_PREFIX = "groupchat:"


class LocationTaken(Exception):
    """A bind refused because another binding holds the location (``holder``)."""

    def __init__(self, holder: "Binding") -> None:
        super().__init__(f"location held by {holder.pane_id}")
        self.holder = holder


@dataclass
class PairingRequest:
    platform: str
    code: str
    sender_id: str
    sender_name: str
    chat_id: str
    created_at: int
    account: str = DEFAULT_ACCOUNT  # the bot the sender wrote to

    def public(self) -> dict[str, Any]:
        return {"platform": self.platform, "account": self.account, "code": self.code,
                "sender_id": self.sender_id, "sender_name": self.sender_name, "created_at": self.created_at}


@dataclass
class Binding:
    pane_id: str
    platform: str
    account: str
    chat_id: str
    thread_id: str
    title: str
    created_at: int
    verbosity: str = DEFAULT_VERBOSITY
    parent_pane_id: str = ""
    auto: bool = False
    workspace_path: str = ""  # where the pane lives, for waking it ("" = unknown)
    session_id: str = ""  # the conversation a wake resumes ("" = unknown)
    state: str = "active"  # "dormant": its pane was closed; kept for a wake until unlinked
    agent: str = ""  # the CLI a wake or a new conversation opens ("" = unknown)
    closed_at: int = 0  # when its pane was closed (0 = active)
    commander_id: str = ""  # the commander this chat drives ("" = its pane, as before)
    paused: bool = False  # its commander is archived: kept, routed nowhere
    group_chat_id: str = ""  # the group chat this chat follows ("" = a pane or commander)

    @property
    def dormant(self) -> bool:
        return self.state == "dormant"

    def location(self) -> Location:
        return Location(self.platform, self.account, self.chat_id, self.thread_id, self.title)

    def public(self) -> dict[str, Any]:
        out = {"pane_id": self.pane_id, "platform": self.platform, "account": self.account,
               "chat_id": self.chat_id, "thread_id": self.thread_id, "title": self.title,
               "verbosity": self.verbosity, "parent_pane_id": self.parent_pane_id, "auto": self.auto,
               "state": self.state, "closed_at": self.closed_at}
        if self.commander_id:
            out["commander_id"] = self.commander_id
        if self.group_chat_id:
            out["group_chat_id"] = self.group_chat_id
        return out


class ChannelStore:
    def __init__(self, db: Database) -> None:
        self._db = db
        db.migrate(COMPONENT, 1, _v1)
        db.migrate(COMPONENT, 2, _v2)
        db.migrate(COMPONENT, 3, _v3)
        db.migrate(COMPONENT, 4, _v4)
        db.migrate(COMPONENT, 5, _v5)
        db.migrate(COMPONENT, 6, _v6)
        db.migrate(COMPONENT, 7, _v7)
        db.migrate(COMPONENT, 8, _v8)
        db.migrate(COMPONENT, 9, _v9)
        db.migrate(COMPONENT, 10, _v10)
        db.migrate(COMPONENT, 11, _v11)
        db.migrate(COMPONENT, 12, _v12)
        db.migrate(COMPONENT, 13, _v13)
        db.migrate(COMPONENT, 14, _v14)

    # --- channel_outbound (channels.outbound) ------------------------------------------

    def add_outbound(self, loc: Location, owner: str, text: str, now: float, next_at: float,
                     expires_at: float, tries: int = 0) -> int:
        """Keep a message's text to send again until ``expires_at``; a message with buttons is
        never kept. ``tries``: below zero for a reply (channels.outbound)."""
        with self._db.transaction() as cur:
            cur.execute(
                "INSERT INTO channel_outbound (platform, account, chat_id, thread_id, owner, text,"
                " tries, next_at, created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (loc.platform, loc.account, loc.chat_id, loc.thread_id, owner, text, tries, next_at, now, expires_at))
            return int(cur.lastrowid or 0)

    def due_outbound(self, now: float, limit: int) -> list[dict[str, Any]]:
        return [dict(r) for r in self._rows("SELECT * FROM channel_outbound WHERE next_at <= ? ORDER BY id LIMIT ?",
                                            (now, limit))]

    def bump_outbound(self, row_id: int, tries: int, next_at: float, text: str) -> None:
        self._exec("UPDATE channel_outbound SET tries = ?, next_at = ?, text = ? WHERE id = ?",
                   (tries, next_at, text, row_id))

    def drop_outbound(self, row_id: int) -> None:
        self._exec("DELETE FROM channel_outbound WHERE id = ?", (row_id,))

    def drop_lost_replies(self, loc: Location, now: float, lost: int) -> None:
        """Forget the replies to ``loc`` that will not be sent (channels.outbound): the chat
        knows. Those are at ``lost`` tries or below, or still waiting past their time."""
        self._exec("DELETE FROM channel_outbound WHERE platform = ? AND account = ? AND chat_id = ? AND thread_id = ?"
                   " AND (tries <= ? OR (tries < 0 AND expires_at <= ?))",
                   (loc.platform, loc.account, loc.chat_id, loc.thread_id, lost, now))

    def outbound_count(self) -> int:
        return int(self._rows("SELECT COUNT(*) AS n FROM channel_outbound")[0]["n"])

    def _rows(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        with self._db.transaction() as cur:
            return list(cur.execute(sql, args).fetchall())

    def _exec(self, sql: str, args: tuple = ()) -> int:
        with self._db.transaction() as cur:
            cur.execute(sql, args)
            return cur.rowcount

    # --- kill switch ----------------------------------------------------------

    def global_enabled(self) -> bool:
        return bool(self._db.kv_get(KV_ENABLED, True))

    def set_global_enabled(self, enabled: bool) -> None:
        self._db.kv_set(KV_ENABLED, bool(enabled), now=int(time.time()))

    def share_open_notify(self) -> bool:
        """Tell the chat when a new device opens one of this machine's share links."""
        return bool(self._db.kv_get(KV_SHARE_OPEN_NOTIFY, True))

    def set_share_open_notify(self, enabled: bool) -> None:
        self._db.kv_set(KV_SHARE_OPEN_NOTIFY, bool(enabled), now=int(time.time()))

    def chat_rate_max(self) -> int | None:
        """Lines one chat sender may send into one pane per minute, or None for no cap."""
        value = self._db.kv_get(KV_CHAT_RATE_MAX, None)
        return value if isinstance(value, int) and not isinstance(value, bool) and value >= 1 else None

    def set_chat_rate_max(self, value: int | None) -> None:
        self._db.kv_set(KV_CHAT_RATE_MAX, value, now=int(time.time()))

    def chat_language(self) -> str | None:
        """The language chosen for chat text, or None to follow the App's."""
        value = self._db.kv_get(KV_CHAT_LANGUAGE, None)
        return value if value in prompt_skills.LANGUAGES else None

    def set_chat_language(self, value: str | None) -> None:
        self._db.kv_set(KV_CHAT_LANGUAGE, value, now=int(time.time()))

    def kept_previews(self) -> dict[str, list[str]]:
        kept = self._db.kv_get(KV_WAKE_KEPT, {})
        return {str(k): [str(p) for p in v] for k, v in kept.items() if isinstance(v, list)} \
            if isinstance(kept, dict) else {}

    def set_kept_previews(self, kept: dict[str, list[str]]) -> None:
        self._db.kv_set(KV_WAKE_KEPT, kept, now=int(time.time()))

    def lost_previews(self) -> dict[str, list[str]]:
        lost = self._db.kv_get(KV_WAKE_LOST, {})
        return {str(k): [str(p) for p in v] for k, v in lost.items() if isinstance(v, list)} \
            if isinstance(lost, dict) else {}

    def set_lost_previews(self, lost: dict[str, list[str]]) -> None:
        self._db.kv_set(KV_WAKE_LOST, lost, now=int(time.time()))

    def awaiting_replies(self) -> dict[str, int]:
        return self._counts(KV_AWAITING_REPLIES)

    def set_awaiting_replies(self, awaiting: dict[str, int]) -> None:
        self._db.kv_set(KV_AWAITING_REPLIES, awaiting, now=int(time.time()))

    def lost_replies(self) -> dict[str, int]:
        return self._counts(KV_LOST_REPLIES)

    def set_lost_replies(self, lost: dict[str, int]) -> None:
        self._db.kv_set(KV_LOST_REPLIES, lost, now=int(time.time()))

    def _counts(self, key: str) -> dict[str, int]:
        raw = self._db.kv_get(key, {})
        return {str(k): int(v) for k, v in raw.items() if isinstance(v, int) and v > 0} \
            if isinstance(raw, dict) else {}

    # --- accounts -------------------------------------------------------------

    def accounts(self) -> dict[tuple[str, str], dict[str, Any]]:
        """Every configured bot, keyed by (platform, account)."""
        out: dict[tuple[str, str], dict[str, Any]] = {}
        for r in self._rows("SELECT platform, account, enabled, config_json FROM channel_accounts"
                            " ORDER BY platform, account != 'default', updated_at"):
            try:
                config = json.loads(r["config_json"] or "{}")
            except json.JSONDecodeError:
                config = {}
            out[(r["platform"], r["account"])] = {"enabled": bool(r["enabled"]), "config": config}
        return out

    def upsert_account(self, platform: str, config: dict[str, Any], enabled: bool | None = None,
                       account: str = DEFAULT_ACCOUNT) -> None:
        payload = json.dumps(config, ensure_ascii=False, separators=(",", ":"))
        now = int(time.time())
        with self._db.transaction() as cur:
            cur.execute(
                "INSERT INTO channel_accounts (platform, account, enabled, config_json, updated_at)"
                " VALUES (?, ?, ?, ?, ?) ON CONFLICT(platform, account) DO UPDATE SET"
                " config_json = excluded.config_json, updated_at = excluded.updated_at",
                (platform, account, 1 if enabled is None else int(bool(enabled)), payload, now),
            )
            if enabled is not None:
                cur.execute("UPDATE channel_accounts SET enabled = ? WHERE platform = ? AND account = ?",
                            (int(bool(enabled)), platform, account))

    def set_account_enabled(self, platform: str, enabled: bool, account: str = DEFAULT_ACCOUNT) -> bool:
        return self._exec("UPDATE channel_accounts SET enabled = ?, updated_at = ?"
                          " WHERE platform = ? AND account = ?",
                          (int(bool(enabled)), int(time.time()), platform, account)) > 0

    def remove_account(self, platform: str, account: str) -> None:
        """One bot goes: its row, bindings, polling offset, allowlist and pairing requests."""
        with self._db.transaction() as cur:
            for table in ("channel_accounts", "channel_bindings", "channel_offsets", "channel_allow",
                          "channel_pairing_requests", "channel_outbound"):
                cur.execute(f"DELETE FROM {table} WHERE platform = ? AND account = ?", (platform, account))

    def remove_platform(self, platform: str) -> None:
        with self._db.transaction() as cur:
            for table in ("channel_accounts", "channel_pairing_requests", "channel_allow",
                          "channel_bindings", "channel_offsets", "channel_chats", "channel_outbound"):
                cur.execute(f"DELETE FROM {table} WHERE platform = ?", (platform,))

    # --- seen chats -----------------------------------------------------------

    def remember_chat(self, platform: str, bot: str, chat_id: str, title: str, kind: str,
                      supports_topics: bool, now: int, sender_id: str = "") -> bool:
        """Upsert a chat ``bot`` has seen; True when it (or its topic support) is new."""
        with self._db.transaction() as cur:
            prev = cur.execute("SELECT supports_topics FROM channel_chats"
                               " WHERE platform = ? AND bot = ? AND chat_id = ?",
                               (platform, bot, chat_id)).fetchone()
            cur.execute(
                "INSERT INTO channel_chats (platform, bot, chat_id, title, kind, supports_topics, last_seen, sender_id)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(platform, bot, chat_id) DO UPDATE SET"
                " title = CASE WHEN excluded.title != '' THEN excluded.title ELSE channel_chats.title END,"
                " kind = excluded.kind,"
                " supports_topics = MAX(channel_chats.supports_topics, excluded.supports_topics),"
                " last_seen = excluded.last_seen,"
                " sender_id = CASE WHEN excluded.sender_id != '' THEN excluded.sender_id ELSE channel_chats.sender_id END",
                (platform, bot, chat_id, title, kind, int(bool(supports_topics)), now, sender_id),
            )
        return prev is None or (bool(supports_topics) and not prev["supports_topics"])

    def adopt_chats(self, platform: str, bot: str) -> int:
        """Hand v2 rows (seen before chats had a bot) to the bot now running."""
        return self._exec("UPDATE OR IGNORE channel_chats SET bot = ? WHERE platform = ? AND bot = ''",
                          (bot, platform))

    def chats(self, platform: str, bot: str) -> list[dict[str, Any]]:
        return [{"chat_id": r["chat_id"], "title": r["title"], "kind": r["kind"],
                 "supports_topics": bool(r["supports_topics"]), "last_seen": int(r["last_seen"]),
                 "sender_id": str(r["sender_id"] or "")}
                for r in self._rows("SELECT * FROM channel_chats WHERE platform = ? AND bot = ?"
                                    " ORDER BY last_seen DESC", (platform, bot))]

    def chats_last_seen(self, platform: str, bot: str) -> int | None:
        """When ``bot`` last saw any chat (None if it never did)."""
        rows = self._rows("SELECT MAX(last_seen) AS t FROM channel_chats WHERE platform = ? AND bot = ?",
                          (platform, bot))
        return int(rows[0]["t"]) if rows and rows[0]["t"] is not None else None

    # --- pairing --------------------------------------------------------------

    @staticmethod
    def _pairing(r: sqlite3.Row) -> PairingRequest:
        return PairingRequest(r["platform"], r["code"], r["sender_id"], r["sender_name"],
                              r["chat_id"], int(r["created_at"]), r["account"])

    def list_pairing(self, platform: str | None, account: str | None = None) -> list[PairingRequest]:
        if platform and account is not None:
            rows = self._rows("SELECT * FROM channel_pairing_requests WHERE platform = ? AND account = ?"
                              " ORDER BY created_at", (platform, account))
        elif platform:
            rows = self._rows("SELECT * FROM channel_pairing_requests WHERE platform = ?"
                              " ORDER BY created_at", (platform,))
        else:
            rows = self._rows("SELECT * FROM channel_pairing_requests ORDER BY created_at")
        return [self._pairing(r) for r in rows]

    def add_pairing(self, req: PairingRequest) -> None:
        self._exec("INSERT INTO channel_pairing_requests (platform, code, sender_id, sender_name, chat_id,"
                   " created_at, account) VALUES (?, ?, ?, ?, ?, ?, ?)",
                   (req.platform, req.code, req.sender_id, req.sender_name, req.chat_id, req.created_at,
                    req.account))

    def pop_pairing(self, platform: str, code: str) -> PairingRequest | None:
        with self._db.transaction() as cur:
            r = cur.execute("SELECT * FROM channel_pairing_requests WHERE platform = ? AND code = ?",
                            (platform, code)).fetchone()
            if r is None:
                return None
            cur.execute("DELETE FROM channel_pairing_requests WHERE platform = ? AND code = ?",
                        (platform, code))
            return self._pairing(r)

    def delete_pairing_older_than(self, cutoff: float) -> int:
        return self._exec("DELETE FROM channel_pairing_requests WHERE created_at < ?", (int(cutoff),))

    # --- allowlist (per bot) ----------------------------------------------------

    def is_allowed(self, platform: str, sender_id: str, account: str = DEFAULT_ACCOUNT) -> bool:
        return bool(self._rows("SELECT 1 FROM channel_allow WHERE platform = ? AND account = ? AND sender_id = ?",
                               (platform, account, sender_id)))

    def add_allow(self, platform: str, sender_id: str, sender_name: str, added_at: int,
                  account: str = DEFAULT_ACCOUNT, source: str | None = None) -> None:
        if is_shared_sender(platform, sender_id):
            raise ValueError(f"{platform} sender {sender_id} is shared by many people and cannot be allowed")
        self._exec("INSERT INTO channel_allow (platform, account, sender_id, sender_name, added_at, source)"
                   " VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(platform, account, sender_id)"
                   " DO UPDATE SET sender_name = excluded.sender_name",
                   (platform, account, sender_id, sender_name, added_at, source))

    def list_allow(self, platform: str | None) -> list[dict[str, Any]]:
        if platform:
            rows = self._rows("SELECT * FROM channel_allow WHERE platform = ? ORDER BY added_at", (platform,))
        else:
            rows = self._rows("SELECT * FROM channel_allow ORDER BY added_at")
        return [dict(r) for r in rows]

    def remove_allow(self, platform: str, sender_id: str, account: str = DEFAULT_ACCOUNT) -> bool:
        # Nothing writes a blank account now, but Settings files such a row under the default
        # bot, so removing it there has to reach it.
        accounts = (account, "") if account == DEFAULT_ACCOUNT else (account, account)
        return self._exec("DELETE FROM channel_allow WHERE platform = ? AND account IN (?, ?) AND sender_id = ?",
                          (platform, *accounts, sender_id)) > 0

    # --- bindings -------------------------------------------------------------

    @staticmethod
    def _binding(r: sqlite3.Row) -> Binding:
        return Binding(r["pane_id"], r["platform"], r["account"], r["chat_id"], r["thread_id"],
                       r["title"], int(r["created_at"]), r["verbosity"], r["parent_pane_id"], bool(r["auto"]),
                       r["workspace_path"], r["session_id"], r["state"], r["agent"], int(r["closed_at"]),
                       r["commander_id"], bool(r["paused"]), r["group_chat_id"])

    def bindings(self) -> list[Binding]:
        """Every binding a message or a pane's activity may follow; a paused one (its
        commander archived) is left out until it is resumed."""
        return [self._binding(r) for r in self._rows("SELECT * FROM channel_bindings WHERE paused = 0"
                                                      " AND group_chat_id = '' ORDER BY created_at")]

    def group_chat_bindings(self) -> list[Binding]:
        """The bindings that follow a group chat (left out of bindings())."""
        return [self._binding(r) for r in self._rows("SELECT * FROM channel_bindings WHERE group_chat_id != ''"
                                                      " ORDER BY created_at")]

    def holder_at(self, loc: Location) -> Binding | None:
        """Whatever binding holds ``loc``, a group chat's or a paused one included."""
        rows = self._rows("SELECT * FROM channel_bindings WHERE platform = ? AND account = ? AND chat_id = ?"
                          " AND thread_id = ?", (loc.platform, loc.account, loc.chat_id, loc.thread_id))
        return self._binding(rows[0]) if rows else None

    def bind_group_chat(self, group_chat_id: str, loc: Location, *,
                        verbosity: str = GROUP_CHAT_DEFAULT_VERBOSITY) -> tuple[Binding, Binding | None]:
        """One group chat <-> one location: binding it again moves it. (binding, the
        location it moved from or None). Raises LocationTaken, checked in the same
        transaction as the write, when a pane or another group chat holds ``loc``."""
        pane_id = GROUP_CHAT_PANE_PREFIX + group_chat_id
        now = int(time.time())
        with self._db.transaction() as cur:
            holder = cur.execute("SELECT * FROM channel_bindings WHERE platform = ? AND account = ?"
                                 " AND chat_id = ? AND thread_id = ? AND pane_id != ?",
                                 (loc.platform, loc.account, loc.chat_id, loc.thread_id, pane_id)).fetchone()
            if holder is not None:
                raise LocationTaken(self._binding(holder))
            moved = cur.execute("SELECT * FROM channel_bindings WHERE pane_id = ?", (pane_id,)).fetchone()
            cur.execute("DELETE FROM channel_bindings WHERE pane_id = ?", (pane_id,))
            if moved is not None and self._binding(moved).location().key() != loc.key():
                _drop_outbound_at(cur, self._binding(moved).location())
            cur.execute("INSERT INTO channel_bindings (pane_id, platform, account, chat_id, thread_id, title,"
                        " created_at, verbosity, group_chat_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (pane_id, loc.platform, loc.account, loc.chat_id, loc.thread_id, loc.title, now,
                         verbosity, group_chat_id))
        left = self._binding(moved) if moved is not None else None
        if left is not None and left.location().key() == loc.key():
            left = None
        if left is not None:
            _log_change("removed", left.location(), pane_id, "")
        _log_change("bound", loc, "", pane_id)
        return Binding(pane_id, loc.platform, loc.account, loc.chat_id, loc.thread_id, loc.title, now,
                       verbosity, group_chat_id=group_chat_id), left

    def unbind_group_chat(self, group_chat_id: str) -> Binding | None:
        return self.unbind(GROUP_CHAT_PANE_PREFIX + group_chat_id)

    def set_group_chat_verbosity(self, group_chat_id: str, verbosity: str) -> Binding | None:
        return self.set_verbosity(GROUP_CHAT_PANE_PREFIX + group_chat_id, verbosity)

    def bind(self, pane_id: str, loc: Location, *, verbosity: str = DEFAULT_VERBOSITY,
             parent_pane_id: str = "", auto: bool = False) -> Binding:
        now = int(time.time())
        with self._db.transaction() as cur:
            # A group chat's location is never taken by a pane: checked with the write.
            group = cur.execute("SELECT * FROM channel_bindings WHERE platform = ? AND account = ?"
                                " AND chat_id = ? AND thread_id = ? AND group_chat_id != ''",
                                (loc.platform, loc.account, loc.chat_id, loc.thread_id)).fetchone()
            if group is not None:
                raise LocationTaken(self._binding(group))
            # One pane <-> one location: rebinding either side replaces the old row.
            replaced = cur.execute("SELECT pane_id FROM channel_bindings WHERE platform = ? AND account = ?"
                                   " AND chat_id = ? AND thread_id = ?",
                                   (loc.platform, loc.account, loc.chat_id, loc.thread_id)).fetchone()
            moved = cur.execute("SELECT * FROM channel_bindings WHERE pane_id = ?", (pane_id,)).fetchone()
            cur.execute("DELETE FROM channel_bindings WHERE pane_id = ? OR (platform = ? AND account = ?"
                        " AND chat_id = ? AND thread_id = ?)",
                        (pane_id, loc.platform, loc.account, loc.chat_id, loc.thread_id))
            cur.execute("INSERT INTO channel_bindings (pane_id, platform, account, chat_id, thread_id, title,"
                        " created_at, verbosity, parent_pane_id, auto) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (pane_id, loc.platform, loc.account, loc.chat_id, loc.thread_id, loc.title, now,
                         verbosity, parent_pane_id, int(auto)))
        if moved is not None and self._binding(moved).location().key() != loc.key():
            _log_change("removed", self._binding(moved).location(), pane_id, "")
        _log_change("bound", loc, replaced["pane_id"] if replaced is not None else "", pane_id)
        return Binding(pane_id, loc.platform, loc.account, loc.chat_id, loc.thread_id, loc.title, now,
                       verbosity, parent_pane_id, auto)

    def unbind(self, pane_id: str) -> Binding | None:
        with self._db.transaction() as cur:
            r = cur.execute("SELECT * FROM channel_bindings WHERE pane_id = ?", (pane_id,)).fetchone()
            if r is None:
                return None
            cur.execute("DELETE FROM channel_bindings WHERE pane_id = ?", (pane_id,))
            removed = self._binding(r)
            _drop_outbound_at(cur, removed.location())
        _log_change("removed", removed.location(), pane_id, "")
        return removed

    def rename_pane(self, old_pane_id: str, new_pane_id: str) -> bool:
        with self._db.transaction() as cur:
            cur.execute("UPDATE channel_bindings SET parent_pane_id = ? WHERE parent_pane_id = ?",
                        (new_pane_id, old_pane_id))
            r = cur.execute("SELECT * FROM channel_bindings WHERE pane_id = ?", (old_pane_id,)).fetchone()
            # The binding now follows a live pane: whatever it was parked for is over.
            renamed = cur.execute("UPDATE channel_bindings SET pane_id = ?, state = 'active', closed_at = 0"
                                  " WHERE pane_id = ?", (new_pane_id, old_pane_id)).rowcount > 0
        if renamed and r is not None:
            _log_change("renamed", self._binding(r).location(), old_pane_id, new_pane_id)
        return renamed

    def set_wake_target(self, pane_id: str, workspace_path: str, session_id: str, agent: str = "") -> bool:
        return self._exec("UPDATE channel_bindings SET workspace_path = ?, session_id = ?,"
                          " agent = CASE WHEN ? = '' THEN agent ELSE ? END WHERE pane_id = ?",
                          (workspace_path, session_id, agent, agent, pane_id)) > 0

    def park(self, pane_id: str, *, workspace_path: str = "", session_id: str = "",
             agent: str = "") -> Binding | None:
        """Mark the binding of a closed pane dormant, keeping it for a later wake. What the
        window knows of the pane fills in a wake target the binding has not learnt yet;
        a stored one stays. None when the pane has no binding."""
        with self._db.transaction() as cur:
            cur.execute("UPDATE channel_bindings SET state = 'dormant', closed_at = ?,"
                        " workspace_path = CASE WHEN workspace_path = '' THEN ? ELSE workspace_path END,"
                        " session_id = CASE WHEN session_id = '' THEN ? ELSE session_id END,"
                        " agent = CASE WHEN agent = '' THEN ? ELSE agent END WHERE pane_id = ?",
                        (int(time.time()), workspace_path, session_id, agent, pane_id))
            r = cur.execute("SELECT * FROM channel_bindings WHERE pane_id = ?", (pane_id,)).fetchone()
        if r is None:
            return None
        parked = self._binding(r)
        _log_change("parked", parked.location(), pane_id, "")
        return parked

    def activate(self, pane_id: str) -> bool:
        """A dormant binding whose pane came back under the same id is active again."""
        return self._exec("UPDATE channel_bindings SET state = 'active', closed_at = 0"
                          " WHERE pane_id = ? AND state != 'active'", (pane_id,)) > 0

    def set_verbosity(self, pane_id: str, verbosity: str) -> Binding | None:
        with self._db.transaction() as cur:
            cur.execute("UPDATE channel_bindings SET verbosity = ? WHERE pane_id = ?", (verbosity, pane_id))
            r = cur.execute("SELECT * FROM channel_bindings WHERE pane_id = ?", (pane_id,)).fetchone()
            return self._binding(r) if r is not None else None

    # --- commanders (0.2.51) ---------------------------------------------------------

    def commander_bindings(self, commander_id: str) -> list[Binding]:
        """The bindings that target ``commander_id``, paused ones included."""
        return [self._binding(r) for r in self._rows("SELECT * FROM channel_bindings WHERE commander_id = ?"
                                                      " ORDER BY created_at", (commander_id,))]

    def retarget_to_commander(self, pane_id: str, commander_id: str) -> list[tuple[str, dict[str, Any]]]:
        """Upgrading ``pane_id`` to a commander: its own binding (not a child's) now targets
        the commander. Returns (location key, original values) for each one moved."""
        moved: list[tuple[str, dict[str, Any]]] = []
        with self._db.transaction() as cur:
            rows = cur.execute("SELECT * FROM channel_bindings WHERE pane_id = ? AND commander_id = ''"
                               " AND paused = 0", (pane_id,)).fetchall()
            for r in rows:
                b = self._binding(r)
                cur.execute("UPDATE channel_bindings SET commander_id = ? WHERE pane_id = ?",
                            (commander_id, b.pane_id))
                moved.append((b.location().key(), {
                    "pane_id": b.pane_id, "commander_id": "", "paused": False, "platform": b.platform,
                    "account": b.account, "chat_id": b.chat_id, "thread_id": b.thread_id}))
        for _key, before in moved:
            log.info("channels: binding of pane %s now targets commander %s", before["pane_id"], commander_id)
        return moved

    def restore_from_commander(self, commander_id: str, before: dict[str, Any], pane_id: str) -> bool:
        """Downgrading: the binding moved at upgrade targets ``pane_id`` again, with its
        original commander and paused values. False when it was unbound meanwhile."""
        loc = (str(before.get("platform") or ""), str(before.get("account") or ""),
               str(before.get("chat_id") or ""), str(before.get("thread_id") or ""))
        with self._db.transaction() as cur:
            r = cur.execute("SELECT * FROM channel_bindings WHERE platform = ? AND account = ? AND chat_id = ?"
                            " AND thread_id = ? AND commander_id = ?", (*loc, commander_id)).fetchone()
            if r is None:
                return False
            row_pane = r["pane_id"]
            taken = pane_id and pane_id != row_pane and cur.execute(
                "SELECT 1 FROM channel_bindings WHERE pane_id = ?", (pane_id,)).fetchone() is not None
            target = pane_id if pane_id and not taken else row_pane
            cur.execute("UPDATE channel_bindings SET commander_id = ?, paused = ?, pane_id = ? WHERE pane_id = ?",
                        (str(before.get("commander_id") or ""), int(bool(before.get("paused"))), target, row_pane))
            if target != row_pane:
                cur.execute("UPDATE channel_bindings SET parent_pane_id = ? WHERE parent_pane_id = ?",
                            (target, row_pane))
        log.info("channels: binding back from commander %s to pane %s", commander_id, target)
        return True

    def set_commander_paused(self, commander_id: str, paused: bool) -> int:
        with self._db.transaction() as cur:
            if paused:  # what was kept for its chats is not sent once it resumes
                for r in cur.execute("SELECT * FROM channel_bindings WHERE commander_id = ?",
                                     (commander_id,)).fetchall():
                    _drop_outbound_at(cur, self._binding(r).location())
            cur.execute("UPDATE channel_bindings SET paused = ? WHERE commander_id = ?",
                        (int(bool(paused)), commander_id))
            return cur.rowcount

    # --- offsets (Telegram OffsetStore protocol) --------------------------------

    def get_offset(self, platform: str, account: str, bot_id: str) -> int | None:
        rows = self._rows("SELECT bot_id, offset FROM channel_offsets WHERE platform = ? AND account = ?",
                          (platform, account))
        if not rows or rows[0]["bot_id"] != bot_id:
            return None  # none stored, or it belongs to a previous bot token
        return int(rows[0]["offset"])

    def set_offset(self, platform: str, account: str, bot_id: str, offset: int) -> None:
        self._exec("INSERT INTO channel_offsets VALUES (?, ?, ?, ?) ON CONFLICT(platform, account)"
                   " DO UPDATE SET bot_id = excluded.bot_id, offset = excluded.offset",
                   (platform, account, bot_id, int(offset)))

    def update_seen(self, platform: str, account: str, bot_id: str, update_id: int) -> bool:
        return bool(self._rows("SELECT 1 FROM channel_seen_updates WHERE platform = ? AND account = ?"
                               " AND bot_id = ? AND update_id = ?", (platform, account, bot_id, int(update_id))))

    def mark_update_seen(self, platform: str, account: str, bot_id: str, update_id: int) -> None:
        """Record a handled update; rows older than SEEN_UPDATE_TTL_S go in the same write."""
        now = time.time()
        with self._db.transaction() as cur:
            cur.execute("DELETE FROM channel_seen_updates WHERE seen_at < ?", (now - SEEN_UPDATE_TTL_S,))
            cur.execute("INSERT OR IGNORE INTO channel_seen_updates VALUES (?, ?, ?, ?, ?)",
                        (platform, account, bot_id, int(update_id), now))

    # --- inbound messages not yet settled (survive a restart) -------------------------

    def add_inbound(self, platform: str, account: str, payload: dict[str, Any]) -> int:
        with self._db.transaction() as cur:
            cur.execute("INSERT INTO channel_inbound (platform, account, payload, created_at)"
                        " VALUES (?, ?, ?, ?)", (platform, account, json.dumps(payload), time.time()))
            return int(cur.lastrowid or 0)

    def delete_inbound(self, ids: tuple[int, ...]) -> None:
        if ids:
            self._exec(f"DELETE FROM channel_inbound WHERE id IN ({','.join('?' * len(ids))})", tuple(ids))

    def set_inbound_handed(self, ids: tuple[int, ...], msg_key: str) -> None:
        """Note on each row the msg_key its message was handed to a window under."""
        self.note_inbound(ids, "handed_key", msg_key)

    def note_inbound(self, ids: tuple[int, ...], key: str, value: Any) -> None:
        """Add ``key`` to each row's payload, for the replay after a restart."""
        with self._db.transaction() as cur:
            for row_id in ids:
                row = cur.execute("SELECT payload FROM channel_inbound WHERE id = ?", (row_id,)).fetchone()
                if row is None:
                    continue
                payload = json.loads(row[0])
                payload[key] = value
                cur.execute("UPDATE channel_inbound SET payload = ? WHERE id = ?", (json.dumps(payload), row_id))

    def inbound(self, platform: str, account: str) -> list[tuple[int, float, dict[str, Any]]]:
        """(id, created_at, payload) of one bot's unsettled messages, oldest first."""
        rows = self._rows("SELECT id, created_at, payload FROM channel_inbound"
                          " WHERE platform = ? AND account = ? ORDER BY id", (platform, account))
        return [(int(r["id"]), float(r["created_at"]), json.loads(r["payload"])) for r in rows]


def _log_change(what: str, loc: Location, old_pane_id: str, new_pane_id: str) -> None:
    """A binding change in the log: which pane a chat went from and to, by a hash of the
    chat, never its id. Without it a message for a binding that changed meanwhile
    leaves no trail of where it was meant to go."""
    log.info("channels: binding %s: %s/%s chat=%s: %s -> %s", what, loc.platform, loc.account,
             chat_hash(loc.key()), old_pane_id or "(none)", new_pane_id or "(none)")
