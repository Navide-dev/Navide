"""Group chats: several panes talking in one shared thread.

A group chat is a record in the global ``navide.db`` (component
``group_chats``): its members in join order, an optional commander, a budget,
the message thread, a rolling summary and the moderated segments a commander
inserted. Delivery and the speaking rules live in ``group_chat_engine``; this
module only stores.

What is stored is deliberately narrow:

- no credential of any kind: members are pane ids, a commander is a pane id or
  a commander id. Message text is masked for anything credential-shaped
  before it is written, as a commander's duty is;
- the chat only relays. It never grants, revokes or changes a member's
  permissions, account or mode.

Synchronous: every caller on the event loop goes through ``to_thread``.
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any

from .commander_store import mask_secrets
from .db import Database

_COMPONENT = "group_chats"
SCHEMA_VERSION = 1

#: budget_per_hour values with a meaning of their own: "auto" sizes the hour's
#: budget from the member count (``auto_budget``), "unlimited" has none.
BUDGET_AUTO = -1
BUDGET_UNLIMITED = 0
#: Old chats keep the number they were created with; new ones start on auto.
LEGACY_BUDGET_PER_HOUR = 50_000
DEFAULT_BUDGET_PER_HOUR = BUDGET_AUTO
MIN_BUDGET_PER_HOUR = 1_000
MAX_BUDGET_PER_HOUR = 10_000_000
#: Auto budget: this much per member, never under the floor.
AUTO_BUDGET_PER_MEMBER = 25_000
AUTO_BUDGET_FLOOR = 50_000
DEFAULT_MAX_ROUNDS = 3
#: max_rounds 0: no round limit (a segment still ends when nobody adds anything).
ROUNDS_UNLIMITED = 0
DEFAULT_SEGMENT_WORD_LIMIT = 150
#: How the values above are stored. 0.2.53 and older read budget_per_hour,
#: max_rounds and a segment's budget_tokens as plain caps, where -1 and 0 stop
#: the chat at once; these are past every real value and never run out there.
STORED_UNLIMITED = 2**31 - 1
STORED_BUDGET_AUTO = 2**31 - 2
MAX_NAME = 64
MAX_TEXT = 20_000

#: Message kinds. "pass" is a member choosing not to speak: one line, never
#: summarised. "moderation" is a commander's segment notice, "conclusion" the
#: text that closes a segment, "summary" a rolling-summary update.
KINDS = ("message", "pass", "system", "moderation", "conclusion", "summary")
#: What the chat does when its commander goes offline: fall back to free
#: discussion (default) or ask the user to pick another commander.
OFFLINE_POLICIES = ("free", "ask")
#: "" no commander, "commander" a commander record (follows its body across
#: panes), "pane" a member who moderates this chat only, "plugin" a plugin
#: (commander_ref is its plugin id) that moderates without a pane.
COMMANDER_KINDS = ("", "commander", "pane", "plugin")
#: "all" receives every message it is not filtered out of; "mention" only
#: messages that @-mention it.
MEMBER_MODES = ("all", "mention")
SEGMENT_STATES = ("active", "paused", "closing", "ended")

#: Sender id for the user typing in the window.
USER_SENDER = "user"


class GroupChatInvalid(ValueError):
    pass


class GroupChatNotFound(LookupError):
    pass


@dataclass
class GroupChat:
    id: str
    name: str
    workspace: str = ""
    commander_kind: str = ""
    commander_ref: str = ""
    budget_per_hour: int = DEFAULT_BUDGET_PER_HOUR
    max_rounds: int = DEFAULT_MAX_ROUNDS
    offline_policy: str = "free"
    #: Member pane id that writes the summary when there is no commander; ""
    #: means the first member.
    summary_writer: str = ""
    summary: str = ""
    #: Highest message seq the summary covers.
    summary_seq: int = 0
    created_at: int = 0
    updated_at: int = 0
    #: The plugin that created this chat, or "" (made in the window or by an agent).
    owner_plugin: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class GroupMember:
    chat_id: str
    pane_id: str
    position: int = 0
    mode: str = "all"
    #: Consecutive PASS answers; reset by a real message.
    pass_streak: int = 0
    #: Highest seq delivered to (or written by) this member.
    seen_seq: int = 0
    joined_at: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class GroupMessage:
    chat_id: str
    seq: int
    kind: str
    sender: str
    sender_name: str
    text: str
    tokens: int = 0
    segment_id: str = ""
    created_at: int = 0
    #: The one member a commander's note is addressed to; "" for everyone.
    to_pane: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class GroupSegment:
    id: str
    chat_id: str
    topic: str
    order: list[str] = field(default_factory=list)
    word_limit: int = DEFAULT_SEGMENT_WORD_LIMIT
    max_rounds: int = DEFAULT_MAX_ROUNDS
    budget_tokens: int = 0
    used_tokens: int = 0
    round: int = 1
    turn: int = 0
    state: str = "active"
    reason: str = ""
    conclusion: str = ""
    started_at: int = 0
    ended_at: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# ── text ───────────────────────────────────────────────────────────────────

# Every line break Python's str.splitlines knows.
_BREAKS_RE = re.compile(r"[\r\n\v\f\x1c\x1d\x1e\x85\u2028\u2029]+")


def one_line(text: str) -> str:
    """``text`` on a single line. Every message in a packet is exactly one line
    that starts with ``#<seq> <sender>：``, so neither a member's text nor a
    pane or chat name may carry a line break: it could forge a line that reads
    as the user's or someone else's message."""
    return _BREAKS_RE.sub(" ", text or "").strip()


# ── token estimate ─────────────────────────────────────────────────────────


def estimate_tokens(text: str) -> int:
    """A cheap, tokenizer-free estimate: one token per CJK character, one per
    four other characters. Good enough for budgets and packet caps."""
    if not text:
        return 0
    wide = sum(1 for ch in text if ord(ch) >= 0x2E80)
    return wide + (len(text) - wide + 3) // 4


# ── schema ─────────────────────────────────────────────────────────────────


def _create_schema(cur: sqlite3.Cursor) -> None:
    cur.execute(
        "CREATE TABLE group_chats ("
        " id TEXT PRIMARY KEY,"
        " name TEXT NOT NULL,"
        " workspace TEXT NOT NULL DEFAULT '',"
        " commander_kind TEXT NOT NULL DEFAULT '',"
        " commander_ref TEXT NOT NULL DEFAULT '',"
        f" budget_per_hour INTEGER NOT NULL DEFAULT {LEGACY_BUDGET_PER_HOUR},"
        f" max_rounds INTEGER NOT NULL DEFAULT {DEFAULT_MAX_ROUNDS},"
        " offline_policy TEXT NOT NULL DEFAULT 'free',"
        " summary_writer TEXT NOT NULL DEFAULT '',"
        " summary TEXT NOT NULL DEFAULT '',"
        " summary_seq INTEGER NOT NULL DEFAULT 0,"
        " created_at INTEGER NOT NULL,"
        " updated_at INTEGER NOT NULL)"
    )
    cur.execute(
        "CREATE TABLE group_chat_members ("
        " chat_id TEXT NOT NULL,"
        " pane_id TEXT NOT NULL,"
        " position INTEGER NOT NULL,"
        " mode TEXT NOT NULL DEFAULT 'all',"
        " pass_streak INTEGER NOT NULL DEFAULT 0,"
        " seen_seq INTEGER NOT NULL DEFAULT 0,"
        " joined_at INTEGER NOT NULL,"
        " PRIMARY KEY (chat_id, pane_id))"
    )
    cur.execute("CREATE INDEX group_chat_members_pane ON group_chat_members (pane_id)")
    cur.execute(
        "CREATE TABLE group_chat_messages ("
        " chat_id TEXT NOT NULL,"
        " seq INTEGER NOT NULL,"
        " kind TEXT NOT NULL,"
        " sender TEXT NOT NULL DEFAULT '',"
        " sender_name TEXT NOT NULL DEFAULT '',"
        " text TEXT NOT NULL DEFAULT '',"
        " tokens INTEGER NOT NULL DEFAULT 0,"
        " segment_id TEXT NOT NULL DEFAULT '',"
        " created_at INTEGER NOT NULL,"
        " PRIMARY KEY (chat_id, seq))"
    )
    cur.execute(
        "CREATE TABLE group_chat_deliveries ("
        " chat_id TEXT NOT NULL,"
        " pane_id TEXT NOT NULL,"
        " tokens INTEGER NOT NULL,"
        " segment_id TEXT NOT NULL DEFAULT '',"
        " created_at INTEGER NOT NULL)"
    )
    cur.execute("CREATE INDEX group_chat_deliveries_chat ON group_chat_deliveries (chat_id, created_at)")
    cur.execute(
        "CREATE TABLE group_chat_segments ("
        " id TEXT PRIMARY KEY,"
        " chat_id TEXT NOT NULL,"
        " topic TEXT NOT NULL,"
        " speaking_order TEXT NOT NULL DEFAULT '[]',"
        f" word_limit INTEGER NOT NULL DEFAULT {DEFAULT_SEGMENT_WORD_LIMIT},"
        f" max_rounds INTEGER NOT NULL DEFAULT {DEFAULT_MAX_ROUNDS},"
        " budget_tokens INTEGER NOT NULL DEFAULT 0,"
        " used_tokens INTEGER NOT NULL DEFAULT 0,"
        " round INTEGER NOT NULL DEFAULT 1,"
        " turn INTEGER NOT NULL DEFAULT 0,"
        " state TEXT NOT NULL DEFAULT 'active',"
        " reason TEXT NOT NULL DEFAULT '',"
        " conclusion TEXT NOT NULL DEFAULT '',"
        " started_at INTEGER NOT NULL,"
        " ended_at INTEGER NOT NULL DEFAULT 0)"
    )
    cur.execute("CREATE INDEX group_chat_segments_chat ON group_chat_segments (chat_id, started_at)")


# ── helpers ────────────────────────────────────────────────────────────────


def _row(row: Any, cur: sqlite3.Cursor) -> dict[str, Any]:
    return {d[0]: row[i] for i, d in enumerate(cur.description)}


def _stored_budget(value: int) -> int:
    return {BUDGET_AUTO: STORED_BUDGET_AUTO, BUDGET_UNLIMITED: STORED_UNLIMITED}.get(value, value)


def _read_budget(value: int) -> int:
    return {STORED_BUDGET_AUTO: BUDGET_AUTO, STORED_UNLIMITED: BUDGET_UNLIMITED}.get(value, value)


def _stored_unlimited(value: int) -> int:
    """max_rounds or a segment's budget_tokens: 0 (none) as STORED_UNLIMITED."""
    return STORED_UNLIMITED if value == 0 else value


def _read_unlimited(value: int) -> int:
    return 0 if value == STORED_UNLIMITED else value


def _store_limits_readably(cur: sqlite3.Cursor) -> None:
    """v2: auto and "no limit" already stored as -1 and 0 move to the stored
    values above, so an older app does not stop the chat at once."""
    cur.execute("UPDATE group_chats SET budget_per_hour = ? WHERE budget_per_hour = ?",
                (STORED_BUDGET_AUTO, BUDGET_AUTO))
    cur.execute("UPDATE group_chats SET budget_per_hour = ? WHERE budget_per_hour = ?",
                (STORED_UNLIMITED, BUDGET_UNLIMITED))
    cur.execute("UPDATE group_chats SET max_rounds = ? WHERE max_rounds = 0", (STORED_UNLIMITED,))
    cur.execute("UPDATE group_chat_segments SET max_rounds = ? WHERE max_rounds = 0", (STORED_UNLIMITED,))
    cur.execute("UPDATE group_chat_segments SET budget_tokens = ? WHERE budget_tokens = 0", (STORED_UNLIMITED,))


def _add_plugin_commander_and_briefs(cur: sqlite3.Cursor) -> None:
    """v3: the plugin that owns a chat, the member a note is addressed to, and
    each member's private brief. Old chats keep "" in both new columns."""
    cur.execute("ALTER TABLE group_chats ADD COLUMN owner_plugin TEXT NOT NULL DEFAULT ''")
    cur.execute("ALTER TABLE group_chat_messages ADD COLUMN to_pane TEXT NOT NULL DEFAULT ''")
    cur.execute(
        "CREATE TABLE group_chat_briefs ("
        " chat_id TEXT NOT NULL,"
        " pane_id TEXT NOT NULL,"
        " text TEXT NOT NULL,"
        " updated_at INTEGER NOT NULL,"
        " PRIMARY KEY (chat_id, pane_id))"
    )


def _chat(r: dict[str, Any]) -> GroupChat:
    values = {k: r[k] for k in GroupChat.__dataclass_fields__}
    values["budget_per_hour"] = _read_budget(values["budget_per_hour"])
    values["max_rounds"] = _read_unlimited(values["max_rounds"])
    return GroupChat(**values)


def _member(r: dict[str, Any]) -> GroupMember:
    return GroupMember(**{k: r[k] for k in GroupMember.__dataclass_fields__})


def _message(r: dict[str, Any]) -> GroupMessage:
    return GroupMessage(**{k: r[k] for k in GroupMessage.__dataclass_fields__})


def _segment(r: dict[str, Any]) -> GroupSegment:
    values = {k: r[k] for k in GroupSegment.__dataclass_fields__ if k != "order"}
    values["max_rounds"] = _read_unlimited(values["max_rounds"])
    values["budget_tokens"] = _read_unlimited(values["budget_tokens"])
    return GroupSegment(order=json.loads(r["speaking_order"] or "[]"), **values)


def _check_name(name: Any) -> str:
    if not isinstance(name, str) or not name.strip():
        raise GroupChatInvalid("a group chat needs a name")
    name = name.strip()
    if len(name) > MAX_NAME:
        raise GroupChatInvalid(f"name is longer than {MAX_NAME} characters")
    return name


def _check_int(value: Any, what: str, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError) as err:
        raise GroupChatInvalid(f"{what} must be a number") from err
    if not low <= number <= high:
        raise GroupChatInvalid(f"{what} must be {low}-{high}")
    return number


def _check_budget(value: Any) -> int:
    if value in (BUDGET_AUTO, BUDGET_UNLIMITED, "auto", "unlimited"):
        return BUDGET_AUTO if value in (BUDGET_AUTO, "auto") else BUDGET_UNLIMITED
    return _check_int(value, "budget_per_hour", MIN_BUDGET_PER_HOUR, MAX_BUDGET_PER_HOUR)


def _check_rounds(value: Any) -> int:
    return _check_int(value, "max_rounds", ROUNDS_UNLIMITED, 2**31 - 1)


def auto_budget(member_count: int) -> int:
    """The hour's budget a chat on "auto" gets: grows with its members."""
    return max(AUTO_BUDGET_FLOOR, AUTO_BUDGET_PER_MEMBER * max(0, member_count))


def effective_budget(budget_per_hour: int, member_count: int) -> int:
    """Tokens the chat may spend this hour; 0 means no budget."""
    if budget_per_hour == BUDGET_AUTO:
        return auto_budget(member_count)
    return max(0, budget_per_hour)


def _check_choice(value: Any, what: str, choices: tuple[str, ...]) -> str:
    value = str(value or "")
    if value not in choices:
        raise GroupChatInvalid(f"{what} must be one of {', '.join(c or '(empty)' for c in choices)}")
    return value


#: Settings group_chat.update may change.
UPDATABLE = ("name", "commander_kind", "commander_ref", "budget_per_hour", "max_rounds",
             "offline_policy", "summary_writer")


class GroupChatStore:
    def __init__(self, db: Database) -> None:
        self.db = db
        db.migrate(_COMPONENT, 1, _create_schema)
        db.migrate(_COMPONENT, 2, _store_limits_readably)
        db.migrate(_COMPONENT, 3, _add_plugin_commander_and_briefs)

    # ── chats ──

    def _validated(self, values: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if "name" in values:
            out["name"] = _check_name(values["name"])
        if "commander_kind" in values:
            out["commander_kind"] = _check_choice(values["commander_kind"], "commander_kind", COMMANDER_KINDS)
        if "commander_ref" in values:
            out["commander_ref"] = str(values["commander_ref"] or "").strip()[:128]
        if "budget_per_hour" in values:
            out["budget_per_hour"] = _check_budget(values["budget_per_hour"])
        if "max_rounds" in values:
            out["max_rounds"] = _check_rounds(values["max_rounds"])
        if "offline_policy" in values:
            out["offline_policy"] = _check_choice(values["offline_policy"], "offline_policy", OFFLINE_POLICIES)
        if "summary_writer" in values:
            out["summary_writer"] = str(values["summary_writer"] or "").strip()[:128]
        return out

    def create(
        self,
        *,
        name: str,
        members: list[str],
        workspace: str = "",
        commander_kind: str = "",
        commander_ref: str = "",
        budget_per_hour: int = DEFAULT_BUDGET_PER_HOUR,
        max_rounds: int = DEFAULT_MAX_ROUNDS,
        offline_policy: str = "free",
        summary_writer: str = "",
        owner_plugin: str = "",
        now: int | None = None,
    ) -> GroupChat:
        now = int(time.time()) if now is None else now
        if not isinstance(members, list) or not all(isinstance(m, str) and m for m in members):
            raise GroupChatInvalid("members must be a list of pane ids")
        members = list(dict.fromkeys(members))
        values = self._validated({
            "name": name, "commander_kind": commander_kind, "commander_ref": commander_ref,
            "budget_per_hour": budget_per_hour, "max_rounds": max_rounds,
            "offline_policy": offline_policy, "summary_writer": summary_writer,
        })
        if values["commander_kind"] and not values["commander_ref"]:
            raise GroupChatInvalid("a commander needs a reference")
        if values["commander_kind"] == "pane" and values["commander_ref"] not in members:
            raise GroupChatInvalid("a chat-only commander must be a member")
        chat = GroupChat(id=uuid.uuid4().hex, workspace=str(workspace or ""), created_at=now, updated_at=now,
                         owner_plugin=str(owner_plugin or "").strip()[:128], **values)
        with self.db.transaction() as cur:
            cur.execute(
                "INSERT INTO group_chats (id, name, workspace, commander_kind, commander_ref, budget_per_hour,"
                " max_rounds, offline_policy, summary_writer, summary, summary_seq, created_at, updated_at,"
                " owner_plugin) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '', 0, ?, ?, ?)",
                (chat.id, chat.name, chat.workspace, chat.commander_kind, chat.commander_ref,
                 _stored_budget(chat.budget_per_hour), _stored_unlimited(chat.max_rounds), chat.offline_policy,
                 chat.summary_writer, now, now, chat.owner_plugin),
            )
            for pane_id in members:
                self._add_member(cur, chat.id, pane_id, now)
        return chat

    def get(self, chat_id: str) -> GroupChat:
        with self.db.transaction() as cur:
            row = cur.execute("SELECT * FROM group_chats WHERE id = ?", (chat_id,)).fetchone()
            if row is None:
                raise GroupChatNotFound(chat_id)
            return _chat(_row(row, cur))

    def list(self) -> list[GroupChat]:
        with self.db.transaction() as cur:
            rows = cur.execute("SELECT * FROM group_chats ORDER BY created_at, id").fetchall()
            return [_chat(_row(r, cur)) for r in rows]

    def update(self, chat_id: str, changes: dict[str, Any], *, now: int | None = None) -> GroupChat:
        unknown = set(changes) - set(UPDATABLE)
        if unknown:
            raise GroupChatInvalid(f"cannot change {', '.join(sorted(unknown))}")
        values = self._validated(changes)
        if not values:
            return self.get(chat_id)
        now = int(time.time()) if now is None else now
        with self.db.transaction() as cur:
            self.get(chat_id)
            stored = dict(values)
            if "budget_per_hour" in stored:
                stored["budget_per_hour"] = _stored_budget(stored["budget_per_hour"])
            if "max_rounds" in stored:
                stored["max_rounds"] = _stored_unlimited(stored["max_rounds"])
            sets = ", ".join(f"{k} = ?" for k in stored)
            cur.execute(f"UPDATE group_chats SET {sets}, updated_at = ? WHERE id = ?",
                        (*stored.values(), now, chat_id))
        return self.get(chat_id)

    def set_summary(self, chat_id: str, summary: str, upto_seq: int, *, now: int | None = None) -> None:
        now = int(time.time()) if now is None else now
        with self.db.transaction() as cur:
            cur.execute("UPDATE group_chats SET summary = ?, summary_seq = ?, updated_at = ? WHERE id = ?",
                        (mask_secrets(summary), int(upto_seq), now, chat_id))

    def delete(self, chat_id: str) -> None:
        with self.db.transaction() as cur:
            self.get(chat_id)
            for table in ("group_chat_members", "group_chat_messages", "group_chat_deliveries",
                          "group_chat_segments", "group_chat_briefs"):
                cur.execute(f"DELETE FROM {table} WHERE chat_id = ?", (chat_id,))
            cur.execute("DELETE FROM group_chats WHERE id = ?", (chat_id,))

    # ── members ──

    def _add_member(self, cur: sqlite3.Cursor, chat_id: str, pane_id: str, now: int) -> None:
        row = cur.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM group_chat_members WHERE chat_id = ?",
                          (chat_id,)).fetchone()
        seen = cur.execute("SELECT COALESCE(MAX(seq), 0) FROM group_chat_messages WHERE chat_id = ?",
                           (chat_id,)).fetchone()
        cur.execute(
            "INSERT OR IGNORE INTO group_chat_members (chat_id, pane_id, position, mode, pass_streak, seen_seq,"
            " joined_at) VALUES (?, ?, ?, 'all', 0, ?, ?)",
            (chat_id, pane_id, int(row[0]), int(seen[0]), now),
        )

    def add_member(self, chat_id: str, pane_id: str, *, now: int | None = None) -> None:
        if not pane_id:
            raise GroupChatInvalid("a member needs a pane id")
        now = int(time.time()) if now is None else now
        with self.db.transaction() as cur:
            self.get(chat_id)
            self._add_member(cur, chat_id, pane_id, now)

    def remove_member(self, chat_id: str, pane_id: str) -> None:
        with self.db.transaction() as cur:
            cur.execute("DELETE FROM group_chat_members WHERE chat_id = ? AND pane_id = ?", (chat_id, pane_id))
            cur.execute("DELETE FROM group_chat_briefs WHERE chat_id = ? AND pane_id = ?", (chat_id, pane_id))

    def members(self, chat_id: str) -> list[GroupMember]:
        with self.db.transaction() as cur:
            rows = cur.execute("SELECT * FROM group_chat_members WHERE chat_id = ? ORDER BY position",
                               (chat_id,)).fetchall()
            return [_member(_row(r, cur)) for r in rows]

    def chats_of(self, pane_id: str) -> list[str]:
        with self.db.transaction() as cur:
            rows = cur.execute("SELECT chat_id FROM group_chat_members WHERE pane_id = ?", (pane_id,)).fetchall()
            return [r[0] for r in rows]

    def set_member(self, chat_id: str, pane_id: str, **changes: Any) -> None:
        allowed = {"mode", "pass_streak", "seen_seq"}
        if set(changes) - allowed:
            raise GroupChatInvalid(f"cannot change {', '.join(sorted(set(changes) - allowed))}")
        if "mode" in changes:
            changes["mode"] = _check_choice(changes["mode"], "mode", MEMBER_MODES)
        if not changes:
            return
        with self.db.transaction() as cur:
            sets = ", ".join(f"{k} = ?" for k in changes)
            cur.execute(f"UPDATE group_chat_members SET {sets} WHERE chat_id = ? AND pane_id = ?",
                        (*changes.values(), chat_id, pane_id))

    def rename_member(self, former: str, pane_id: str) -> int:
        """A pane rebuilt under a new id keeps its seats (agent_messaging aliases)."""
        with self.db.transaction() as cur:
            cur.execute("UPDATE OR IGNORE group_chat_members SET pane_id = ? WHERE pane_id = ?", (pane_id, former))
            moved = cur.rowcount
            cur.execute("UPDATE OR IGNORE group_chat_briefs SET pane_id = ? WHERE pane_id = ?", (pane_id, former))
            cur.execute("UPDATE group_chats SET commander_ref = ? WHERE commander_kind = 'pane'"
                        " AND commander_ref = ?", (pane_id, former))
            cur.execute("UPDATE group_chats SET summary_writer = ? WHERE summary_writer = ?", (pane_id, former))
            # Segments name speakers by pane id too, and the alias that maps the
            # old id lives only in memory: rewrite them now, while it is known.
            rows = cur.execute("SELECT id, speaking_order FROM group_chat_segments WHERE speaking_order LIKE ?",
                               (f"%{former}%",)).fetchall()
            for seg_id, raw in rows:
                order = [pane_id if p == former else p for p in json.loads(raw or "[]")]
                cur.execute("UPDATE group_chat_segments SET speaking_order = ? WHERE id = ?",
                            (json.dumps(list(dict.fromkeys(order))), seg_id))
            return moved

    # ── private briefs ──

    def brief(self, chat_id: str, pane_id: str) -> str:
        """A member's private brief: only ever put in that member's own packets."""
        with self.db.transaction() as cur:
            row = cur.execute("SELECT text FROM group_chat_briefs WHERE chat_id = ? AND pane_id = ?",
                              (chat_id, pane_id)).fetchone()
            return str(row[0]) if row is not None else ""

    def briefed(self, chat_id: str) -> set[str]:
        """The members of ``chat_id`` that have a private brief."""
        with self.db.transaction() as cur:
            rows = cur.execute("SELECT pane_id FROM group_chat_briefs WHERE chat_id = ?", (chat_id,)).fetchall()
            return {r[0] for r in rows}

    def set_brief(self, chat_id: str, pane_id: str, text: str, *, now: int | None = None) -> None:
        """Set a member's private brief; empty text clears it."""
        text = str(text or "").strip()
        if len(text) > MAX_TEXT:
            raise GroupChatInvalid(f"a brief is at most {MAX_TEXT} characters")
        now = int(time.time()) if now is None else now
        with self.db.transaction() as cur:
            self.get(chat_id)
            if not text:
                cur.execute("DELETE FROM group_chat_briefs WHERE chat_id = ? AND pane_id = ?", (chat_id, pane_id))
                return
            cur.execute(
                "INSERT INTO group_chat_briefs (chat_id, pane_id, text, updated_at) VALUES (?, ?, ?, ?)"
                " ON CONFLICT(chat_id, pane_id) DO UPDATE SET text = excluded.text, updated_at = excluded.updated_at",
                (chat_id, pane_id, mask_secrets(text), now),
            )

    # ── messages ──

    def append(
        self, chat_id: str, *, kind: str, sender: str, sender_name: str, text: str,
        segment_id: str = "", to_pane: str = "", now: int | None = None,
    ) -> GroupMessage:
        kind = _check_choice(kind, "kind", KINDS)
        if len(text) > MAX_TEXT:
            text = text[:MAX_TEXT]
        text = mask_secrets(text)
        now = int(time.time()) if now is None else now
        with self.db.transaction() as cur:
            self.get(chat_id)
            row = cur.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM group_chat_messages WHERE chat_id = ?",
                              (chat_id,)).fetchone()
            msg = GroupMessage(chat_id=chat_id, seq=int(row[0]), kind=kind, sender=sender,
                               sender_name=sender_name, text=text, tokens=estimate_tokens(text),
                               segment_id=segment_id, created_at=now, to_pane=to_pane)
            cur.execute(
                "INSERT INTO group_chat_messages (chat_id, seq, kind, sender, sender_name, text, tokens, segment_id,"
                " created_at, to_pane) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (msg.chat_id, msg.seq, msg.kind, msg.sender, msg.sender_name, msg.text, msg.tokens,
                 msg.segment_id, msg.created_at, msg.to_pane),
            )
            cur.execute("UPDATE group_chats SET updated_at = ? WHERE id = ?", (now, chat_id))
        return msg

    def messages(self, chat_id: str, *, after_seq: int = 0, limit: int = 200) -> list[GroupMessage]:
        """Messages after ``after_seq``, oldest first; at most ``limit`` (the newest)."""
        with self.db.transaction() as cur:
            rows = cur.execute(
                "SELECT * FROM (SELECT * FROM group_chat_messages WHERE chat_id = ? AND seq > ?"
                " ORDER BY seq DESC LIMIT ?) ORDER BY seq",
                (chat_id, int(after_seq), int(limit)),
            ).fetchall()
            return [_message(_row(r, cur)) for r in rows]

    def last_seq(self, chat_id: str) -> int:
        with self.db.transaction() as cur:
            row = cur.execute("SELECT COALESCE(MAX(seq), 0) FROM group_chat_messages WHERE chat_id = ?",
                              (chat_id,)).fetchone()
            return int(row[0])

    # ── deliveries / budget ──

    def record_delivery(self, chat_id: str, pane_id: str, tokens: int, *, segment_id: str = "",
                        now: int | None = None) -> int:
        """Bill a packet to the chat; returns the row id (for undo_delivery)."""
        now = int(time.time()) if now is None else now
        with self.db.transaction() as cur:
            cur.execute("INSERT INTO group_chat_deliveries (chat_id, pane_id, tokens, segment_id, created_at)"
                        " VALUES (?, ?, ?, ?, ?)", (chat_id, pane_id, int(tokens), segment_id, now))
            row_id = int(cur.lastrowid or 0)
            if segment_id:
                cur.execute("UPDATE group_chat_segments SET used_tokens = used_tokens + ? WHERE id = ?",
                            (int(tokens), segment_id))
            # Rows older than a day are no use to an hourly budget.
            cur.execute("DELETE FROM group_chat_deliveries WHERE chat_id = ? AND created_at < ?",
                        (chat_id, now - 86_400))
        return row_id

    def undo_delivery(self, row_id: int) -> None:
        """A packet that never reached its pane is not billed."""
        with self.db.transaction() as cur:
            row = cur.execute("SELECT tokens, segment_id FROM group_chat_deliveries WHERE rowid = ?",
                              (int(row_id),)).fetchone()
            if row is None:
                return
            cur.execute("DELETE FROM group_chat_deliveries WHERE rowid = ?", (int(row_id),))
            if row[1]:
                cur.execute("UPDATE group_chat_segments SET used_tokens = MAX(0, used_tokens - ?) WHERE id = ?",
                            (int(row[0]), row[1]))

    def used_last_hour(self, chat_id: str, *, now: int | None = None) -> int:
        now = int(time.time()) if now is None else now
        with self.db.transaction() as cur:
            row = cur.execute("SELECT COALESCE(SUM(tokens), 0) FROM group_chat_deliveries"
                              " WHERE chat_id = ? AND created_at > ?", (chat_id, now - 3600)).fetchone()
            return int(row[0])

    def used_by_member(self, chat_id: str) -> dict[str, int]:
        with self.db.transaction() as cur:
            rows = cur.execute("SELECT pane_id, SUM(tokens) FROM group_chat_deliveries WHERE chat_id = ?"
                               " GROUP BY pane_id", (chat_id,)).fetchall()
            return {r[0]: int(r[1]) for r in rows}

    # ── segments ──

    def start_segment(
        self, chat_id: str, *, topic: str, order: list[str], word_limit: int = DEFAULT_SEGMENT_WORD_LIMIT,
        max_rounds: int = DEFAULT_MAX_ROUNDS, budget_tokens: int = 0, reason: str = "",
        now: int | None = None,
    ) -> GroupSegment:
        topic = mask_secrets(str(topic or "").strip())
        if not topic:
            raise GroupChatInvalid("a segment needs a topic")
        if not order:
            raise GroupChatInvalid("a segment needs a speaking order")
        now = int(time.time()) if now is None else now
        seg = GroupSegment(
            id=uuid.uuid4().hex, chat_id=chat_id, topic=topic[:500], order=list(dict.fromkeys(order)),
            word_limit=_check_int(word_limit, "word_limit", 20, 2000),
            max_rounds=_check_rounds(max_rounds),
            budget_tokens=max(0, int(budget_tokens)), reason=mask_secrets(reason)[:500], started_at=now,
        )
        with self.db.transaction() as cur:
            if self.active_segment(chat_id) is not None:
                raise GroupChatInvalid("a segment is already open in this chat")
            cur.execute(
                "INSERT INTO group_chat_segments (id, chat_id, topic, speaking_order, word_limit, max_rounds,"
                " budget_tokens, used_tokens, round, turn, state, reason, conclusion, started_at, ended_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, 0, 1, 0, 'active', ?, '', ?, 0)",
                (seg.id, chat_id, seg.topic, json.dumps(seg.order), seg.word_limit,
                 _stored_unlimited(seg.max_rounds), _stored_unlimited(seg.budget_tokens), seg.reason, now),
            )
        return seg

    def segment(self, segment_id: str) -> GroupSegment:
        with self.db.transaction() as cur:
            row = cur.execute("SELECT * FROM group_chat_segments WHERE id = ?", (segment_id,)).fetchone()
            if row is None:
                raise GroupChatNotFound(segment_id)
            return _segment(_row(row, cur))

    def active_segment(self, chat_id: str) -> GroupSegment | None:
        """The open (active, paused or closing) segment, if any."""
        with self.db.transaction() as cur:
            row = cur.execute("SELECT * FROM group_chat_segments WHERE chat_id = ? AND state != 'ended'"
                              " ORDER BY started_at DESC LIMIT 1", (chat_id,)).fetchone()
            return _segment(_row(row, cur)) if row is not None else None

    def segments(self, chat_id: str) -> list[GroupSegment]:
        with self.db.transaction() as cur:
            rows = cur.execute("SELECT * FROM group_chat_segments WHERE chat_id = ? ORDER BY started_at",
                               (chat_id,)).fetchall()
            return [_segment(_row(r, cur)) for r in rows]

    def update_segment(self, segment_id: str, **changes: Any) -> GroupSegment:
        allowed = {"round", "turn", "state", "conclusion", "ended_at", "order"}
        if set(changes) - allowed:
            raise GroupChatInvalid(f"cannot change {', '.join(sorted(set(changes) - allowed))}")
        if "order" in changes:
            changes["speaking_order"] = json.dumps(list(changes.pop("order")))
        if "state" in changes:
            _check_choice(changes["state"], "state", SEGMENT_STATES)
        if "conclusion" in changes:
            changes["conclusion"] = mask_secrets(str(changes["conclusion"]))
        if changes:
            with self.db.transaction() as cur:
                sets = ", ".join(f"{k} = ?" for k in changes)
                cur.execute(f"UPDATE group_chat_segments SET {sets} WHERE id = ?", (*changes.values(), segment_id))
        return self.segment(segment_id)


__all__ = [
    "BUDGET_AUTO", "BUDGET_UNLIMITED", "COMMANDER_KINDS", "DEFAULT_BUDGET_PER_HOUR", "DEFAULT_MAX_ROUNDS", "KINDS",
    "MEMBER_MODES", "OFFLINE_POLICIES", "ROUNDS_UNLIMITED", "USER_SENDER", "GroupChat", "GroupChatInvalid",
    "GroupChatNotFound", "GroupChatStore", "GroupMember", "GroupMessage", "GroupSegment", "auto_budget",
    "effective_budget", "estimate_tokens", "one_line",
]
