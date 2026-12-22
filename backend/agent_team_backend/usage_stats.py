"""Local usage statistics: Settings → General → Usage statistics.

Everything here stays on this computer. The page is built from data Navide
already keeps for itself (the cost ledger's calls and sessions, quota cycles,
scheduler runs, pipeline runs, self-evolution runs, the ship log and the error
ledger), plus one record of its own: how many times a day each of a fixed set
of features was used.

``feature_use`` (global navide.db) holds ``(feature, day, count)`` and nothing
else. ``feature`` is one of :data:`FEATURES`, fixed in code; ``day`` is the
local date. No prompt, path, cwd, workspace or pane name, account, email or
key is ever stored or returned. :func:`count` is the one writer; it is a no-op
while the user's switch is off, and never raises.

The switch and the retention live in the kv row :data:`SETTINGS_KEY`.
Retention and "Clear statistics" touch ``feature_use`` only; the stores the
rest of the app reads are never deleted from here.

``usage_stats.get`` ``{period: "7d" | "30d" | "all"}`` answers the page;
``usage_stats.settings_set`` ``{record?, retention_days?}`` and
``usage_stats.clear`` ``{}`` change it. Main windows only.
"""

from __future__ import annotations

import logging
import sqlite3
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable

from .db import Database
from .ipc import make_error, make_response

log = logging.getLogger(__name__)

#: The features counted, by id. Fixed here; anything else is refused.
FEATURES = (
    "pane_opened",
    "message_sent",
    "account_switched",
    "schedule_run",
    "pipeline_run",
    "share_link_created",
)
PERIODS = {"7d": 7, "30d": 30, "all": None}
SETTINGS_KEY = "usage_stats.settings"
DEFAULT_RECORD = True
DEFAULT_RETENTION_DAYS = 90
MAX_RETENTION_DAYS = 36500
#: Error ledger codes, by the words they carry, in the few groups the page shows.
ERROR_GROUPS = (
    ("timeout", ("timeout", "timed_out", "timedout")),
    ("quota", ("quota", "rate_limit", "ratelimit", "usage_limit")),
    ("login", ("login", "auth", "expired", "unauthorized")),
)
_COMPONENT = "usage_stats"
_UNSET = object()


def _create_schema(cur: sqlite3.Cursor) -> None:
    cur.execute(
        "CREATE TABLE feature_use ("
        " feature TEXT NOT NULL,"
        " day TEXT NOT NULL,"         # local date, YYYY-MM-DD
        " count INTEGER NOT NULL,"
        " PRIMARY KEY (feature, day))"
    )
    cur.execute("CREATE INDEX feature_use_day ON feature_use (day)")


def _today() -> date:
    return datetime.now().date()


def _check_retention(days: Any) -> int | None:
    if days is None:
        return None
    if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= MAX_RETENTION_DAYS:
        raise ValueError(f"retention_days must be 1..{MAX_RETENTION_DAYS} or null")
    return days


class UsageStats:
    """The feature counts and the page's two settings."""

    def __init__(self, db: Database) -> None:
        self._db = db
        self.disabled_reason = ""
        try:
            db.migrate(_COMPONENT, 1, _create_schema)
        except sqlite3.Error as err:
            self.disabled_reason = str(err)
            log.warning("usage statistics disabled: %s", err)
        self._record: bool | None = None
        self._pruned_day: date | None = None

    # ── settings ──────────────────────────────────────────────────────

    def settings(self) -> dict[str, Any]:
        raw = self._db.kv_get(SETTINGS_KEY, None)
        raw = raw if isinstance(raw, dict) else {}
        record = raw.get("record", DEFAULT_RECORD)
        days = raw.get("retention_days", DEFAULT_RETENTION_DAYS)
        try:
            days = _check_retention(days)
        except ValueError:
            days = DEFAULT_RETENTION_DAYS
        out = {"record": record if isinstance(record, bool) else DEFAULT_RECORD, "retention_days": days}
        self._record = out["record"]
        return out

    def set_settings(self, *, record: Any = _UNSET, retention_days: Any = _UNSET) -> dict[str, Any]:
        """Store either setting; raises ValueError for a value out of range.
        A shorter retention deletes the counts past it at once."""
        current = self.settings()
        if record is not _UNSET:
            if not isinstance(record, bool):
                raise ValueError("record must be true or false")
            current["record"] = record
        if retention_days is not _UNSET:
            current["retention_days"] = _check_retention(retention_days)
        self._db.kv_set(SETTINGS_KEY, current, now=int(time.time()))
        self._record = current["record"]
        self.prune()
        return current

    def recording(self) -> bool:
        return self.settings()["record"] if self._record is None else self._record

    # ── the counts ────────────────────────────────────────────────────

    def increment(self, feature: str, day: date | None = None) -> bool:
        """Add one use of ``feature`` today; False when it was not counted."""
        if feature not in FEATURES or self.disabled_reason or not self.recording():
            return False
        day = day or _today()
        with self._db.transaction() as cur:
            cur.execute(
                "INSERT INTO feature_use (feature, day, count) VALUES (?, ?, 1)"
                " ON CONFLICT(feature, day) DO UPDATE SET count = count + 1",
                (feature, day.isoformat()),
            )
        # The first count of a day also drops the days past the retention.
        if self._pruned_day != day:
            self._pruned_day = day
            self.prune(day)
        return True

    def prune(self, today: date | None = None) -> int:
        """Delete the counts older than the retention; returns the rows deleted."""
        days = self.settings()["retention_days"]
        if days is None or self.disabled_reason:
            return 0
        cutoff = ((today or _today()) - timedelta(days=days - 1)).isoformat()
        with self._db.transaction() as cur:
            cur.execute("DELETE FROM feature_use WHERE day < ?", (cutoff,))
            return max(cur.rowcount, 0)

    def clear(self) -> int:
        """Delete every feature count; nothing else. Returns the rows deleted."""
        if self.disabled_reason:
            return 0
        with self._db.transaction() as cur:
            cur.execute("DELETE FROM feature_use")
            return max(cur.rowcount, 0)

    def feature_counts(self, since_day: str | None) -> list[dict[str, Any]]:
        if self.disabled_reason:
            return []
        with self._db.transaction() as cur:
            rows = cur.execute(
                "SELECT feature, SUM(count) FROM feature_use WHERE day >= ? GROUP BY feature",
                (since_day or "",),
            ).fetchall()
        counts = {r[0]: int(r[1] or 0) for r in rows if r[0] in FEATURES}
        return sorted(({"id": f, "count": counts.get(f, 0)} for f in FEATURES),
                      key=lambda e: (-e["count"], FEATURES.index(e["id"])))


_instance: UsageStats | None = None


_remove_listener: Any = None


def install(stats: UsageStats | None) -> None:
    """Make ``stats`` the one :func:`count` writes to (None stops counting)."""
    global _instance, _remove_listener
    _instance = stats
    if stats is not None and _remove_listener is None:
        # An account switch the quota failover made (automatic, or the quota
        # card's switch and switch back); a switch by hand is counted where the
        # window's account switch completes.
        from .quota_failover import add_commit_listener

        _remove_listener = add_commit_listener(_on_failover_commit)


async def _on_failover_commit(event: dict[str, Any]) -> None:
    count("account_switched")


def count(feature: str) -> None:
    """Count one use of ``feature``. Safe from any thread and the event loop:
    the write is queued on the db thread. Never raises."""
    stats = _instance
    if stats is None:
        return
    if feature not in FEATURES:
        log.warning("usage statistics: unknown feature %r", feature)
        return
    try:
        from .db_executor import submit_to_db_thread

        future = submit_to_db_thread(stats.increment, feature)
        future.add_done_callback(_log_failure)
    except Exception as err:  # noqa: BLE001 — counting must never break the action
        log.debug("usage statistics: count failed: %s", err)


def _log_failure(future: Any) -> None:
    err = future.exception()
    if err is not None:
        log.debug("usage statistics: count failed: %s", err)


# ── the page ──────────────────────────────────────────────────────────────


def _since(period: str, today: date) -> tuple[str | None, float | None]:
    """The first local day of ``period`` and its midnight as unix seconds;
    (None, None) for all of it."""
    days = PERIODS[period]
    if days is None:
        return None, None
    first = today - timedelta(days=days - 1)
    return first.isoformat(), datetime(first.year, first.month, first.day).timestamp()


def _utc_iso(seconds: float) -> str:
    """``seconds`` as the UTC ISO text the token stats and the error ledger
    write, without a zone, for comparing as text; '' for 0 (everything)."""
    if not seconds:
        return ""
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


def _rows(db: Database, sql: str, params: tuple[Any, ...] = ()) -> list[Any]:
    """A read that answers nothing when the store's tables are not there."""
    try:
        with db.transaction() as cur:
            return cur.execute(sql, params).fetchall()
    except sqlite3.Error:
        return []


def _one(db: Database, sql: str, params: tuple[Any, ...] = ()) -> int:
    rows = _rows(db, sql, params)
    return int(rows[0][0] or 0) if rows else 0


def _pipeline_runs(db: Database, since_iso: str) -> int:
    """Pipeline runs, from each workspace's run history in the token stats."""
    total = 0
    for path in ("$.runs", "$.suspended_runs"):
        total += _one(
            db,
            "SELECT COUNT(*) FROM kv, json_each(kv.value, ?) r"
            " WHERE kv.key LIKE 'tokens.workspace.%' AND json_valid(kv.value)"
            " AND COALESCE(json_extract(r.value, '$.started_at'), '') >= ?",
            (path, since_iso),
        )
    total += _one(
        db,
        "SELECT COUNT(*) FROM kv WHERE key LIKE 'tokens.workspace.%' AND json_valid(value)"
        " AND COALESCE(json_extract(value, '$.current_run.started_at'), '') >= ?"
        " AND json_extract(value, '$.current_run') IS NOT NULL",
        (since_iso,),
    )
    return total


def error_group(code: str) -> str:
    low = (code or "").lower()
    for group, words in ERROR_GROUPS:
        if any(w in low for w in words):
            return group
    return "other"


def report(
    period: str,
    *,
    db: Database,
    stats: UsageStats | None,
    workspace_dbs: Iterable[Database] = (),
    errors: Iterable[dict[str, Any]] = (),
    today: date | None = None,
) -> dict[str, Any]:
    """Everything the page shows for ``period``: counts and names of CLIs and
    models only."""
    if period not in PERIODS:
        raise ValueError(f"period must be one of {', '.join(PERIODS)}")
    today = today or _today()
    since_day, since_s = _since(period, today)
    since_s = since_s or 0.0
    since_ms = int(since_s * 1000)
    since_utc = _utc_iso(since_s)
    tokens = "input + cache_read + cache_write_5m + cache_write_1h + output"

    daily = [
        {"day": r[0], "vendor": r[1], "calls": int(r[2])}
        for r in _rows(
            db,
            "SELECT date(ts, 'unixepoch', 'localtime') AS d, vendor, COUNT(*) FROM usage_calls"
            " WHERE ts >= ? GROUP BY d, vendor ORDER BY d",
            (since_s,),
        )
    ]
    models = [
        {"vendor": r[0], "model": r[1], "calls": int(r[2]), "tokens": int(r[3] or 0)}
        for r in _rows(
            db,
            f"SELECT vendor, model, COUNT(*) AS n, SUM({tokens}) FROM usage_calls WHERE ts >= ?"
            " GROUP BY vendor, model ORDER BY n DESC LIMIT 20",
            (since_s,),
        )
    ]
    calls = _one(db, "SELECT COUNT(*) FROM usage_calls WHERE ts >= ?", (since_s,))
    token_sum = _one(db, f"SELECT SUM({tokens}) FROM usage_calls WHERE ts >= ?", (since_s,))
    sessions = _one(db, "SELECT COUNT(*) FROM (SELECT DISTINCT vendor, session_id FROM usage_calls"
                        " WHERE ts >= ? AND session_id != '')", (since_s,))
    panes = _one(db, "SELECT COUNT(DISTINCT pane) FROM pane_sessions WHERE last_ts >= ? AND pane != ''",
                 (since_s,))
    quota_cycles = _one(db, "SELECT COUNT(*) FROM quota_cycles WHERE resets_at >= ? AND resets_at <= ?",
                        (since_s, time.time()))
    schedule_runs = _one(db, "SELECT COUNT(*) FROM scheduler_runs WHERE started_at >= ? AND status != 'skipped'",
                         (since_ms,))
    pipeline_runs = _pipeline_runs(db, since_utc)
    ships = evolve_runs = 0
    seen: set[int] = set()
    for wdb in workspace_dbs:
        if id(wdb) in seen:
            continue
        seen.add(id(wdb))
        ships += _one(wdb, "SELECT COUNT(*) FROM ship_log WHERE at >= ?", (since_s,))
        evolve_runs += _one(wdb, "SELECT COUNT(*) FROM evolve_runs WHERE started_at >= ?", (since_ms,))

    groups = {g: 0 for g, _ in ERROR_GROUPS} | {"other": 0}
    for entry in errors:
        if entry.get("level") != "error":
            continue
        try:
            at = datetime.fromisoformat(str(entry.get("ts") or "").replace("Z", "+00:00")).timestamp()
        except ValueError:
            continue
        if at < since_s:
            continue
        groups[error_group(str(entry.get("code") or ""))] += 1

    return {
        "period": period,
        "since_day": since_day,
        "today": today.isoformat(),
        "totals": {
            "calls": calls,
            "tokens": token_sum,
            "panes": panes,
            "sessions": sessions,
            "automation": schedule_runs + pipeline_runs,
            "errors": sum(groups.values()),
        },
        "daily": daily,
        "models": models,
        "features": stats.feature_counts(since_day) if stats is not None else [],
        "other": {
            "quota_cycles": quota_cycles,
            "ships": ships,
            "evolve_runs": evolve_runs,
            "schedule_runs": schedule_runs,
            "pipeline_runs": pipeline_runs,
        },
        "errors": [{"group": g, "count": n} for g, n in groups.items()],
        "settings": stats.settings() if stats is not None else
        {"record": DEFAULT_RECORD, "retention_days": DEFAULT_RETENTION_DAYS},
    }


# ── the window's usage_stats.* messages ───────────────────────────────────


async def _main_only(session: Any, msg_id: str, msg_type: str) -> bool:
    from . import app

    if app.is_main_window(session):
        return True
    await session.send_json(make_error(msg_id, msg_type, "FORBIDDEN", "Only a Navide main window can ask this."))
    return False


def _workspace_dbs() -> list[Database]:
    from . import app

    out: list[Database] = []
    try:
        entries = app.recent_workspaces_store.list()
    except Exception as err:  # noqa: BLE001 — the page shows zero rather than fail
        log.debug("usage statistics: recent workspaces unreadable: %s", err)
        return out
    for entry in entries:
        path = entry.get("path")
        if entry.get("exists") and isinstance(path, str):
            wdb = app.workspace_databases.peek(path)
            if wdb is not None:
                out.append(wdb)
    return out


def _errors(since: float) -> list[dict[str, Any]]:
    from . import error_ledger

    try:
        return error_ledger.get().read(limit=1_000_000, since_ts=_utc_iso(since))
    except Exception as err:  # noqa: BLE001
        log.debug("usage statistics: error ledger unreadable: %s", err)
        return []


async def usage_stats_get(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    from . import app
    from .db_executor import run_in_db_thread

    if not await _main_only(session, msg_id, msg_type):
        return
    period = payload.get("period", "7d") if isinstance(payload, dict) else "7d"
    if period not in PERIODS:
        await session.send_json(make_error(msg_id, msg_type, "BAD_REQUEST", "period must be 7d, 30d or all"))
        return

    def build() -> dict[str, Any]:
        _, since_s = _since(period, _today())
        return report(period, db=app.database, stats=app.usage_stats, workspace_dbs=_workspace_dbs(),
                      errors=_errors(since_s or 0.0))

    await session.send_json(make_response(msg_id, msg_type, await run_in_db_thread(build)))


async def usage_stats_settings_set(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    from . import app
    from .db_executor import run_in_db_thread

    if not await _main_only(session, msg_id, msg_type):
        return
    payload = payload if isinstance(payload, dict) else {}
    changes = {k: payload[k] for k in ("record", "retention_days") if k in payload}
    try:
        settings = await run_in_db_thread(lambda: app.usage_stats.set_settings(**changes))
    except ValueError as err:
        await session.send_json(make_error(msg_id, msg_type, "BAD_REQUEST", str(err)))
        return
    await session.send_json(make_response(msg_id, msg_type, {"ok": True, "settings": settings}))


async def usage_stats_clear(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    from . import app
    from .db_executor import run_in_db_thread

    if not await _main_only(session, msg_id, msg_type):
        return
    deleted = await run_in_db_thread(app.usage_stats.clear)
    await session.send_json(make_response(msg_id, msg_type, {"ok": True, "deleted": deleted}))


HANDLERS = {
    "usage_stats.get": usage_stats_get,
    "usage_stats.settings_set": usage_stats_settings_set,
    "usage_stats.clear": usage_stats_clear,
}
