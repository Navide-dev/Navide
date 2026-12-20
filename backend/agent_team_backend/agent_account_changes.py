"""Account switching changes agents make directly (0.2.59, plan mcp_98adcf).

The user decided (2026-12-20 12:24, 12:25) that agents may change these on
their own, with no confirmation card and no instruction receipt required:

- an API key account's switches and budget note (cli_account_api_key_set),
- the quota switch policy (cli_failover_set_policy),
- the order accounts are switched in (cli_account_reorder),
- two switching settings through settings_set (DIRECT_SETTINGS).

``DIRECT_APPLY`` is the one place that decision lives. Set it to False and
every one of them goes back through the change gate as before: a receipt
runs the change at once, none asks on a card, and turning on a switch that
lets an API key be billed is always a card only the user's own press
confirms (ui_parity_tools.cli_account_api_key_set).

Every direct change is recorded here (who, when, which account or setting,
which field, before and after) and told to the user in the window (a
toast) and in the main bot's direct chat. Both only tell: a failure to
record or to notify is logged and never stops or undoes the change. Nothing
about a key itself ever goes into a row or a notice.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
import time
from dataclasses import dataclass, field
from threading import RLock
from typing import Any

from .db import Database

log = logging.getLogger(__name__)

#: The user's decision: agents change these directly. False: the change gate decides.
DIRECT_APPLY = True

#: settings_set keys applied directly under DIRECT_APPLY; every other key keeps its tier.
DIRECT_SETTINGS = ("agentTeam.loopFailoverResume", "agentTeam.accounts.followSwitch")

#: The window event a toast is drawn from.
EVENT = "accounts.agent_change"

_COMPONENT = "agent_account_changes"
RETENTION_S = 90 * 24 * 3600
LIST_MAX = 200
_TEXT_MAX = 200
#: Receipt sources that are chat apps (change_gate.CHAT_SOURCES).
_CHAT_SOURCES = ("telegram", "discord", "slack")

_COLUMNS = ("id", "created_at", "source", "requester", "pane_id", "kind", "agent_key", "target_id",
            "target_name", "field", "before", "after")


def direct_setting(key: str) -> bool:
    """Whether settings_set applies ``key`` directly."""
    return DIRECT_APPLY and key in DIRECT_SETTINGS


@dataclass
class Change:
    """One field one tool changed. ``notice`` names the sentence the user is
    told (account_change_<notice> in channels.notices, usage.agent-change-*
    in the window), ``words`` its values."""

    kind: str
    agent_key: str
    target_id: str
    target_name: str
    field: str
    before: Any
    after: Any
    notice: str
    words: dict[str, Any] = field(default_factory=dict)


def _create_schema(cur: sqlite3.Cursor) -> None:
    cur.execute(
        "CREATE TABLE agent_account_changes ("
        " id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " created_at REAL NOT NULL,"
        " source TEXT NOT NULL,"
        " requester TEXT NOT NULL,"
        " pane_id TEXT,"
        " kind TEXT NOT NULL,"
        " agent_key TEXT NOT NULL,"
        " target_id TEXT NOT NULL,"
        " target_name TEXT,"
        " field TEXT NOT NULL,"
        " before TEXT,"
        " after TEXT)"
    )
    cur.execute("CREATE INDEX agent_account_changes_created ON agent_account_changes (created_at)")


def _text(value: Any, limit: int = _TEXT_MAX) -> str:
    return " ".join(str(value or "").split())[:limit]


class ChangeLog:
    """The record, in navide.db; rows older than 90 days go on every write."""

    def __init__(self, db: Database, *, clock: Any = time.time) -> None:
        self._lock = RLock()
        self._db = db
        self._clock = clock
        self._db.migrate(_COMPONENT, 1, _create_schema)

    def record(self, who: dict[str, str], changes: list[Change]) -> None:
        now = self._clock()
        with self._lock:
            try:
                with self._db.transaction() as cur:
                    cur.execute("DELETE FROM agent_account_changes WHERE created_at < ?", (now - RETENTION_S,))
                    for c in changes:
                        cur.execute(
                            "INSERT INTO agent_account_changes (created_at, source, requester, pane_id, kind,"
                            " agent_key, target_id, target_name, field, before, after)"
                            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (now, _text(who.get("source"), 32) or "agent", _text(who.get("requester")),
                             _text(who.get("pane_id")) or None, c.kind, _text(c.agent_key, 64),
                             _text(c.target_id), _text(c.target_name) or None, c.field,
                             json.dumps(c.before, ensure_ascii=False), json.dumps(c.after, ensure_ascii=False)),
                        )
            except sqlite3.Error:
                log.exception("agent_account_changes: could not record a change")

    def recent(self, limit: int = 20) -> list[dict[str, Any]]:
        """Newest first, within the retention window."""
        limit = max(1, min(int(limit or 20), LIST_MAX))
        with self._lock:
            try:
                with self._db.transaction() as cur:
                    rows = cur.execute(
                        f"SELECT {', '.join(_COLUMNS)} FROM agent_account_changes"
                        " WHERE created_at >= ? ORDER BY created_at DESC, id DESC LIMIT ?",
                        (self._clock() - RETENTION_S, limit),
                    ).fetchall()
            except sqlite3.Error:
                log.exception("agent_account_changes: could not list changes")
                return []
        out = []
        for row in rows:
            item = dict(row)
            for name in ("before", "after"):
                try:
                    item[name] = json.loads(item[name]) if item[name] is not None else None
                except ValueError:
                    pass
            out.append(item)
        return out


_logs: dict[int, ChangeLog] = {}
_test_log: ChangeLog | None = None


def change_log() -> ChangeLog:
    """The record of the running app's database."""
    from . import app

    if _test_log is not None:
        return _test_log
    db = app.database
    found = _logs.get(id(db))
    if found is None or found._db is not db:  # noqa: SLF001
        found = _logs[id(db)] = ChangeLog(db)
    return found


def who(actor: dict[str, Any], user_instruction: str = "") -> dict[str, str]:
    """Who made a change: the pane by name (``actor`` is caller_actor's), and
    where the instruction came from when a valid receipt came with it (a chat
    app, or ``local`` for the user typing in the pane); ``agent`` with none."""
    from . import user_commands

    pane_id = str(actor.get("pane_id") or "")
    source = "agent" if actor.get("kind") == "pane" else "external"
    if user_instruction and pane_id:
        receipt = user_commands.verify(user_instruction, pane_id)
        if isinstance(receipt, user_commands.Receipt):
            source = receipt.source
    return {"source": source, "requester": str(actor.get("pane_name") or ""), "pane_id": pane_id}


async def record_and_notify(who_: dict[str, str], changes: list[Change], *, window: bool = True) -> None:
    """Record the changes and tell the user. Never raises. ``window=False``:
    the window already shows the change itself (a setting's change notice,
    with its undo button), so only the chat is told."""
    if not changes:
        return
    try:
        await asyncio.to_thread(change_log().record, who_, changes)
    except Exception as err:  # noqa: BLE001 - the record is a notice; the change stands
        log.warning("agent_account_changes: record failed (%s)", type(err).__name__)
    from . import app
    from .ipc import make_event

    for c in changes:
        payload = {"notice": c.notice, "pane": who_.get("requester") or "", **c.words}
        try:
            if window:
                await app.broadcast_main_windows(make_event(EVENT, payload))
        except Exception as err:  # noqa: BLE001
            log.warning("agent_account_changes: window notice failed (%s)", type(err).__name__)
        try:
            await _tell_chats(payload)
        except Exception as err:  # noqa: BLE001
            log.warning("agent_account_changes: chat notice failed (%s)", type(err).__name__)


async def _tell_chats(payload: dict[str, Any]) -> None:
    from .channels import get_manager

    manager = get_manager()
    if manager is None:
        return
    lang = await manager._lang()  # noqa: SLF001 - the chat language, as every notice reads it
    await manager.notify_main_bot(f"account_change_{payload['notice']}", **chat_words(lang, payload))


def chat_words(lang: str, payload: dict[str, Any]) -> dict[str, Any]:
    """The values a chat sentence takes, in ``lang``."""
    from .channels import notices
    from .settings_registry import display_name

    pane = _text(payload.get("pane"))
    words = {
        "who": notices.text(lang, "account_change_by_pane", pane=pane) if pane
        else notices.text(lang, "account_change_by_outside"),
        "name": _text(payload.get("name")), "amount": payload.get("amount", ""), "cli": payload.get("cli", ""),
        "mode": "", "setting": "",
    }
    if payload.get("mode") in ("off", "notify", "auto"):
        words["mode"] = notices.text(lang, f"account_change_mode_{payload['mode']}")
    if payload.get("setting"):
        words["setting"] = display_name(str(payload["setting"]), "en" if lang == "en-US" else lang)
    return words


async def apply_directly(actor: dict[str, Any], user_instruction: str, apply_one: Any,
                         changes_of: Any) -> dict[str, Any]:
    """Run one tool's change now, as DIRECT_APPLY says: ``apply_one()``
    answers {ok, before?, after?, ...}; on success ``changes_of(answer)``
    names what changed, which is recorded and told to the user."""
    out = await apply_one()
    if not out.get("ok"):
        return out
    await record_and_notify(who(actor, user_instruction), list(changes_of(out)))
    return {**out, "status": "executed"}


def recent_rows(limit: int = 20) -> list[dict[str, Any]]:
    """The latest changes as an MCP answer shows them: ids, never names."""
    rows = change_log().recent(limit)
    return [{"at": row["created_at"], "source": row["source"], "pane": row["requester"],
             "kind": row["kind"], "agentKey": row["agent_key"], "targetId": row["target_id"],
             "field": row["field"], "before": row["before"], "after": row["after"]} for row in rows]


def _set_log_for_test(found: ChangeLog | None) -> None:
    global _test_log
    _test_log = found


def _reset_for_test() -> None:
    _logs.clear()
    _set_log_for_test(None)
