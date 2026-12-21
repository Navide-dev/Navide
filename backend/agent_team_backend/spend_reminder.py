"""API key accounts: this month's estimated spend, and one reminder when it
passes the amount the user set (plan mcp_98adcf, gap b, option B1).

The estimate is the cost ledger's calls on the account since the first of the
calendar month in this machine's local time, priced at list prices from
``cost_pricing.json``. It is an estimate, not a bill: credits, discounts and
models the table does not price are not in it (those calls are counted as
``unpricedCalls``).

The reminder is told once per account, calendar month and amount — the window
gets ``cli_profiles.spend_reminder`` (a toast) and the main bot's direct chats
a line. Raising the amount above the one set before tells it again when the
new one is reached; lowering it below the one set before tells nothing more
once this month was told. What was told is kept in navide.db
(``spend_reminders``), and the last amount set in ``spend_reminder_amounts``,
so a restart does not tell it again. Only tells: nothing is paused, limited
or switched because of it.

Only an account id, the name the user gave it (masked as the sign-in notices
mask it) and two amounts leave here. No key, no part of one.
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import time
from datetime import datetime
from typing import Any

log = logging.getLogger(__name__)

EVENT = "cli_profiles.spend_reminder"
#: channels.notices key of the chat line.
NOTICE_KEY = "api_key_spend_reminder"
#: A burst of calls is checked once, this long after the first of them.
CHECK_DELAY_S = 30.0

_pending: set[str] = set()
_tasks: set[asyncio.Task[None]] = set()


def month_window(now: float | None = None) -> tuple[str, float]:
    """``("YYYY-MM", epoch seconds of the 1st, 00:00 local time)`` for the
    calendar month ``now`` falls in, on this machine's clock and time zone."""
    local = datetime.fromtimestamp(time.time() if now is None else now)
    return local.strftime("%Y-%m"), datetime(local.year, local.month, 1).timestamp()


def _create_schema_v1(cur: sqlite3.Cursor) -> None:
    cur.execute(
        "CREATE TABLE spend_reminders ("
        " profile_id TEXT NOT NULL,"
        " month TEXT NOT NULL,"          # YYYY-MM, local calendar
        " reminder_usd REAL NOT NULL,"   # the amount set when it was told
        " estimated_usd REAL NOT NULL,"  # the estimate it was told with
        " sent_at INTEGER NOT NULL,"
        " PRIMARY KEY (profile_id, month))"
    )


def _create_schema_v2(cur: sqlite3.Cursor) -> None:
    # One row per amount told: raising the amount is told again at the new one.
    cur.execute("ALTER TABLE spend_reminders RENAME TO spend_reminders_v1")
    cur.execute(
        "CREATE TABLE spend_reminders ("
        " profile_id TEXT NOT NULL,"
        " month TEXT NOT NULL,"
        " reminder_usd REAL NOT NULL,"
        " estimated_usd REAL NOT NULL,"
        " sent_at INTEGER NOT NULL,"
        " PRIMARY KEY (profile_id, month, reminder_usd))"
    )
    cur.execute("INSERT INTO spend_reminders SELECT * FROM spend_reminders_v1")
    cur.execute("DROP TABLE spend_reminders_v1")


def _create_schema_v3(cur: sqlite3.Cursor) -> None:
    # The amount last set per account and month, and whether setting it
    # lowered the one set before: a lowered amount is not told again.
    cur.execute(
        "CREATE TABLE spend_reminder_amounts ("
        " profile_id TEXT NOT NULL,"
        " month TEXT NOT NULL,"
        " amount REAL NOT NULL,"
        " lowered INTEGER NOT NULL,"
        " PRIMARY KEY (profile_id, month))"
    )


def _migrate(db: Any) -> None:
    db.migrate("spend_reminders", 1, _create_schema_v1)
    db.migrate("spend_reminders", 2, _create_schema_v2)
    db.migrate("spend_reminders", 3, _create_schema_v3)


def note_amount(db: Any, profile_id: str, month: str, reminder_usd: float) -> None:
    """Record ``reminder_usd`` as the amount last set on ``profile_id`` in
    ``month``, and whether it is lower than the one set before. Blocking."""
    _migrate(db)
    amount = float(reminder_usd)
    with db.transaction() as cur:
        row = cur.execute(
            "SELECT amount FROM spend_reminder_amounts WHERE profile_id = ? AND month = ?",
            (profile_id, month),
        ).fetchone()
        if row is None:
            # Not seen yet this month (or told before this table existed):
            # the amount set when it was last told is the one set before.
            last_told = cur.execute(
                "SELECT reminder_usd FROM spend_reminders WHERE profile_id = ? AND month = ?"
                " ORDER BY sent_at DESC LIMIT 1",
                (profile_id, month),
            ).fetchone()
            lowered = last_told is not None and amount < last_told[0]
            cur.execute(
                "INSERT INTO spend_reminder_amounts VALUES (?, ?, ?, ?)",
                (profile_id, month, amount, int(lowered)),
            )
        elif row[0] != amount:
            cur.execute(
                "UPDATE spend_reminder_amounts SET amount = ?, lowered = ? WHERE profile_id = ? AND month = ?",
                (amount, int(amount < row[0]), profile_id, month),
            )


def claim(db: Any, profile_id: str, month: str, reminder_usd: float, estimated_usd: float) -> bool:
    """Record that ``profile_id``'s reminder at ``reminder_usd`` for ``month``
    is told; False when this month already told it at that amount, or told it
    at all and the amount was then lowered below the one set before. Blocking."""
    note_amount(db, profile_id, month, reminder_usd)
    amount = float(reminder_usd)
    with db.transaction() as cur:
        told = [r[0] for r in cur.execute(
            "SELECT reminder_usd FROM spend_reminders WHERE profile_id = ? AND month = ?",
            (profile_id, month),
        )]
        if amount in told:
            return False
        lowered = cur.execute(
            "SELECT lowered FROM spend_reminder_amounts WHERE profile_id = ? AND month = ?",
            (profile_id, month),
        ).fetchone()[0]
        if told and lowered:
            return False
        cur.execute(
            "INSERT INTO spend_reminders VALUES (?, ?, ?, ?, ?)",
            (profile_id, month, amount, float(estimated_usd), int(time.time())),
        )
        return True


def _api_key_profiles(store: Any, agent: str = "") -> list[dict[str, Any]]:
    from . import api_key_accounts

    return [
        p for p in store.list()["profiles"]
        if api_key_accounts.is_api_key(p) and (not agent or p.get("agentKey") == agent)
    ]


def estimates(ledger: Any, store: Any, agent: str = "", now: float | None = None) -> dict[str, Any]:
    """This month's estimate for every API key account (of ``agent`` when
    given), as cli_usage reports it. Blocking."""
    from .cost_ledger import load_pricing

    month, since = month_window(now)
    profiles = _api_key_profiles(store, agent)
    pricing = load_pricing()
    answer: dict[str, Any] = {
        "estimate": True,
        "month": month,
        "since": datetime.fromtimestamp(since).astimezone().isoformat(),
        "pricing": {"version": pricing.get("version"), "effective": pricing.get("effective")},
        "available": bool(getattr(ledger, "enabled", False)),
        "accounts": [],
    }
    spend = ledger.account_spend([p["id"] for p in profiles], since) if answer["available"] else {}
    for p in profiles:
        row = spend.get(p["id"])
        answer["accounts"].append({
            "agent": p.get("agentKey"),
            "profileId": p["id"],
            "accountName": p.get("name") or "",
            "estimatedUsd": round(row["usd"], 2) if row else None,
            "calls": row["calls"] if row else None,
            "unpricedCalls": row["unpriced_calls"] if row else None,
            "monthlyReminderUsd": p.get("monthlyReminderUsd"),
        })
    return answer


def usd_text(amount: float) -> str:
    return f"US${amount:,.2f}"


def note_call(profile_id: str) -> None:
    """The token sink recorded a call on ``profile_id`` (on the loop, cheap):
    check that account's month once, a little later, whatever follows."""
    pid = str(profile_id or "")
    if not pid or pid in ("unknown", "__default__") or pid in _pending:
        return
    try:
        task = asyncio.get_running_loop().create_task(_check_later(pid))
    except RuntimeError:
        return
    _pending.add(pid)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def _check_later(profile_id: str) -> None:
    try:
        await asyncio.sleep(CHECK_DELAY_S)
    finally:
        _pending.discard(profile_id)
    try:
        await check(profile_id)
    except Exception as err:  # noqa: BLE001 - a reminder must never reach the sink
        log.warning("spend reminder: check failed (%s)", type(err).__name__)


async def check(profile_id: str, now: float | None = None) -> bool:
    """Tell ``profile_id``'s reminder when this month's estimate has reached
    the amount the user set and it was not told this month. True when told."""
    from . import api_key_accounts, app
    from .db_executor import run_in_db_thread
    from .identity_notice import _mask
    from .ipc import make_event

    profile = await asyncio.to_thread(app.cli_profiles_store.get, profile_id)
    reminder = profile.get("monthlyReminderUsd") if api_key_accounts.is_api_key(profile) else None
    if not isinstance(reminder, (int, float)) or isinstance(reminder, bool) or reminder <= 0:
        return False
    month, since = month_window(now)
    await run_in_db_thread(note_amount, app.database, profile_id, month, reminder)
    spend = await run_in_db_thread(app.cost_ledger.account_spend, [profile_id], since)
    usd = float((spend.get(profile_id) or {}).get("usd") or 0.0)
    if usd < reminder:
        return False
    if not await run_in_db_thread(claim, app.database, profile_id, month, reminder, usd):
        return False
    name = _mask(str(profile.get("name") or ""))
    payload = {
        "profileId": profile_id, "agentKey": profile.get("agentKey") or "", "name": name,
        "month": month, "estimatedUsd": round(usd, 2), "reminderUsd": float(reminder),
    }
    try:
        await app.broadcast_main_windows(make_event(EVENT, payload))
    except Exception as err:  # noqa: BLE001
        log.warning("spend reminder: the window event failed (%s)", type(err).__name__)
    try:
        from .channels import get_manager

        manager = get_manager()
        if manager is not None:
            await manager.notify_main_bot(NOTICE_KEY, name=name, amount=usd_text(usd), limit=usd_text(reminder))
    except Exception as err:  # noqa: BLE001
        log.warning("spend reminder: the chat notice failed (%s)", type(err).__name__)
    return True


def _reset_for_tests() -> None:
    _pending.clear()
    _tasks.clear()
