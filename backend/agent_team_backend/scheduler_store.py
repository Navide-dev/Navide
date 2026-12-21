"""SQLite persistence for Navide's in-process scheduler.

Two tables in the global ``navide.db``:

- ``scheduler_jobs`` — one row per job. The definition (schedule / action /
  policy) and the runtime ``state`` are stored as separate JSON columns so a
  state write never rewrites what the user configured.
- ``scheduler_runs`` — append-only run history, trimmed to the newest
  :data:`RUNS_PER_JOB` rows of a job on every append.
- ``scheduler_usage`` (schema v3) held the agents' daily run total. No longer
  read or written since that total was removed; the table and its rows are
  kept as they are. Schema v5 resets the old default run caps (24 / 288 / 300)
  the settings stored, so saved settings follow the new default: no cap.

Schema v2 adds ``owner`` (who created the job) and ``updated_by`` (who
last changed it) to ``scheduler_jobs``. Rows that predate v2 — and any written
by a downgraded build, which leaves ``owner`` NULL — read as the user's.

Every public method is a coroutine that runs its SQLite work through
``asyncio.to_thread``: the scheduler lives on the event loop, and a disk stall
there freezes every PTY reader and WebSocket send (the 2026-08-24 typing-latency
incident). The shared :class:`~.db.Database` connection is used as-is — no
second connection — per the single-writer premise in ``db.py``.
"""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import time
from functools import partial
from typing import Any

from .db import Database

_COMPONENT = "scheduler"
#: The kv row holding the user's run caps (Settings → Scheduler).
SETTINGS_KEY = "scheduler.settings"
#: The kv row holding agents' recent job creations and the burst notices they
#: raised. Kept apart from scheduler_jobs so deleting a job does not erase it.
CREATIONS_KEY = "scheduler.agent_creations"

#: Run-history rows kept per job; older rows are pruned on append.
RUNS_PER_JOB = 200
#: A run recorded while its message still waited (scheduler.outcome_of_send).
_QUEUED_DETAIL = re.compile(r"queued \([^)]*\)")

_JSON_COLUMNS = ("schedule", "action", "policy", "state")
#: The owner of a job saved before owners were recorded.
LEGACY_OWNER: dict[str, Any] = {"kind": "user", "legacy": True}


def _create_scheduler_schema(cur: sqlite3.Cursor) -> None:
    cur.execute(
        "CREATE TABLE scheduler_jobs ("
        " id TEXT PRIMARY KEY,"
        " name TEXT NOT NULL,"
        " enabled INTEGER NOT NULL,"
        " created_at INTEGER NOT NULL,"
        " updated_at INTEGER NOT NULL,"
        " schedule TEXT NOT NULL,"
        " action TEXT NOT NULL,"
        " policy TEXT NOT NULL,"
        " state TEXT NOT NULL)"
    )
    cur.execute(
        "CREATE TABLE scheduler_runs ("
        " id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " job_id TEXT NOT NULL,"
        " started_at INTEGER NOT NULL,"
        " ended_at INTEGER,"
        " status TEXT NOT NULL,"
        " reason TEXT,"
        " detail TEXT)"
    )
    cur.execute("CREATE INDEX scheduler_runs_job ON scheduler_runs (job_id, id)")


def _add_owners(cur: sqlite3.Cursor) -> None:
    cur.execute("ALTER TABLE scheduler_jobs ADD COLUMN owner TEXT")
    cur.execute("ALTER TABLE scheduler_jobs ADD COLUMN updated_by TEXT")
    cur.execute("UPDATE scheduler_jobs SET owner = ?", (_dumps(LEGACY_OWNER),))


def _create_usage(cur: sqlite3.Cursor) -> None:
    cur.execute("CREATE TABLE scheduler_usage (day TEXT PRIMARY KEY, runs INTEGER NOT NULL)")


def _drop_default_run_caps(cur: sqlite3.Cursor) -> None:
    """A job saved before the cap became a setting carries the old default (24)
    in its policy; dropped, it follows the setting, whose default is 24 too."""
    for row in cur.execute("SELECT id, policy FROM scheduler_jobs").fetchall():
        policy = _loads_or(row[1], None)
        if policy is not None and policy.get("max_runs_per_day") == 24:
            policy.pop("max_runs_per_day")
            cur.execute("UPDATE scheduler_jobs SET policy = ? WHERE id = ?", (_dumps(policy), row[0]))


def _drop_daily_totals(cur: sqlite3.Cursor) -> None:
    """No daily total across jobs any more, and no default per-job cap. A value
    the user saved that equals an old default cannot be told from the default
    itself, so it goes too; any other value they chose is kept. The unused
    scheduler_usage table stays."""
    row = cur.execute("SELECT value FROM kv WHERE key = ?", (SETTINGS_KEY,)).fetchone()
    stored = _loads_or(row[0], None) if row is not None else None
    if not isinstance(stored, dict):
        return
    kept = {
        key: value for key, value in stored.items()
        if key != "agent_runs_per_day" and (key, value) not in (("max_runs_per_day", 24), ("agent_max_runs_per_day", 288))
    }
    cur.execute("UPDATE kv SET value = ? WHERE key = ?", (_dumps(kept), SETTINGS_KEY))


#: Daily caps this version no longer applies by default. 0.2.53 and older fill
#: a key left out with their own default (24, 288 and 300 runs a day) and read
#: None as "off", so they are stored as None unless the user set a number.
_LIFTED_CAPS: dict[str, None] = {"max_runs_per_day": None, "agent_max_runs_per_day": None, "agent_runs_per_day": None}


def _store_lifted_caps(cur: sqlite3.Cursor) -> None:
    """v7: write the lifted caps out as None, so an older app does not put its
    old daily caps back. A number the user chose is kept."""
    row = cur.execute("SELECT value FROM kv WHERE key = ?", (SETTINGS_KEY,)).fetchone()
    stored = _loads_or(row[0], None) if row is not None else None
    settings = {**_LIFTED_CAPS, **(stored if isinstance(stored, dict) else {})}
    settings["agent_runs_per_day"] = None
    cur.execute(
        "INSERT INTO kv (key, value, updated_at) VALUES (?, ?, ?)"
        " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (SETTINGS_KEY, _dumps(settings), int(time.time() * 1000)),
    )


def _drop_auto_expiry(cur: sqlite3.Cursor) -> None:
    """Agents' periodic jobs no longer expire by age: drop the expiry stamped
    in each owner (a date, or null where the user chose to keep the job).
    Nothing else changes; a job already disabled by an expiry stays as it is."""
    for row in cur.execute("SELECT id, owner FROM scheduler_jobs").fetchall():
        owner = _loads_or(row[1], None)
        if isinstance(owner, dict) and "expires_at" in owner:
            owner.pop("expires_at")
            cur.execute("UPDATE scheduler_jobs SET owner = ? WHERE id = ?", (_dumps(owner), row[0]))


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _loads_or(value: Any, default: Any) -> Any:
    try:
        loaded = json.loads(value)
    except (TypeError, ValueError):
        return default
    return loaded if isinstance(loaded, dict) else default


def _job_row(row: sqlite3.Row) -> dict[str, Any]:
    job: dict[str, Any] = {
        "id": row["id"],
        "name": row["name"],
        "enabled": bool(row["enabled"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    for column in _JSON_COLUMNS:
        try:
            job[column] = json.loads(row[column])
        except (TypeError, ValueError):
            job[column] = {}
    job["owner"] = _loads_or(row["owner"], dict(LEGACY_OWNER))
    job["updated_by"] = _loads_or(row["updated_by"], None)
    return job


def _run_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "job_id": row["job_id"],
        "started_at": row["started_at"],
        "ended_at": row["ended_at"],
        "status": row["status"],
        "reason": row["reason"],
        "detail": row["detail"],
    }


def _create_trash(cur: sqlite3.Cursor) -> None:
    # A job an agent deleted, kept with its run history for TRASH_KEEP_MS so the
    # user can bring it back; purged after that.
    cur.execute(
        "CREATE TABLE scheduler_trash ("
        " id TEXT PRIMARY KEY, deleted_at INTEGER NOT NULL, job TEXT NOT NULL,"
        " runs TEXT NOT NULL, deleted_by TEXT NOT NULL)"
    )


class SchedulerStore:
    """Jobs and run history in the global database."""

    def __init__(self, db: Database) -> None:
        self.db = db
        db.migrate(_COMPONENT, 1, _create_scheduler_schema)
        db.migrate(_COMPONENT, 2, _add_owners)
        db.migrate(_COMPONENT, 3, _create_usage)
        db.migrate(_COMPONENT, 4, _drop_default_run_caps)
        db.migrate(_COMPONENT, 5, _drop_daily_totals)
        db.migrate(_COMPONENT, 6, _drop_auto_expiry)
        db.migrate(_COMPONENT, 7, _store_lifted_caps)
        db.migrate(_COMPONENT, 8, _create_trash)

    # ── sync bodies (always called through to_thread) ────────────────────

    def _list_jobs(self) -> list[dict[str, Any]]:
        with self.db.transaction() as cur:
            rows = cur.execute("SELECT * FROM scheduler_jobs ORDER BY created_at, id").fetchall()
        return [_job_row(row) for row in rows]

    def _get_job(self, job_id: str) -> dict[str, Any] | None:
        with self.db.transaction() as cur:
            row = cur.execute("SELECT * FROM scheduler_jobs WHERE id = ?", (job_id,)).fetchone()
        return _job_row(row) if row is not None else None

    def _put_job(self, job: dict[str, Any]) -> None:
        with self.db.transaction() as cur:
            cur.execute(
                "INSERT INTO scheduler_jobs"
                " (id, name, enabled, created_at, updated_at, schedule, action, policy, state,"
                " owner, updated_by)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(id) DO UPDATE SET"
                " name = excluded.name, enabled = excluded.enabled,"
                " updated_at = excluded.updated_at, schedule = excluded.schedule,"
                " action = excluded.action, policy = excluded.policy, state = excluded.state,"
                " owner = excluded.owner, updated_by = excluded.updated_by",
                (
                    job["id"], job["name"], int(bool(job["enabled"])),
                    job["created_at"], job["updated_at"],
                    *(_dumps(job[column]) for column in _JSON_COLUMNS),
                    _dumps(job.get("owner") or LEGACY_OWNER),
                    _dumps(job["updated_by"]) if job.get("updated_by") else None,
                ),
            )

    def _set_state(self, job_id: str, state: dict[str, Any]) -> bool:
        with self.db.transaction() as cur:
            cur.execute(
                "UPDATE scheduler_jobs SET state = ? WHERE id = ?", (_dumps(state), job_id)
            )
            return cur.rowcount > 0

    def _set_enabled(
        self, job_id: str, enabled: bool, state: dict[str, Any], now: int,
        updated_by: dict[str, Any] | None, owner: dict[str, Any] | None,
    ) -> bool:
        """``updated_by`` / ``owner`` left None keep their stored value: the
        scheduler's own disables (a once job's run, expiry) are nobody's edit."""
        with self.db.transaction() as cur:
            cur.execute(
                "UPDATE scheduler_jobs SET enabled = ?, state = ?, updated_at = ?,"
                " updated_by = COALESCE(?, updated_by), owner = COALESCE(?, owner)"
                " WHERE id = ?",
                (
                    int(enabled), _dumps(state), now,
                    _dumps(updated_by) if updated_by else None,
                    _dumps(owner) if owner else None,
                    job_id,
                ),
            )
            return cur.rowcount > 0

    def _set_action(self, job_id: str, action: dict[str, Any]) -> bool:
        """Only the target: a commander migration is nobody's edit and must not
        race a run's state write."""
        with self.db.transaction() as cur:
            cur.execute("UPDATE scheduler_jobs SET action = ? WHERE id = ?", (_dumps(action), job_id))
            return cur.rowcount > 0

    def _delete_job(self, job_id: str) -> bool:
        with self.db.transaction() as cur:
            cur.execute("DELETE FROM scheduler_jobs WHERE id = ?", (job_id,))
            removed = cur.rowcount > 0
            cur.execute("DELETE FROM scheduler_runs WHERE job_id = ?", (job_id,))
        return removed

    def _trash_job(self, job_id: str, now: int, deleted_by: dict[str, Any]) -> dict[str, Any] | None:
        """Move a job and its runs into the trash; the trashed job, or None."""
        with self.db.transaction() as cur:
            row = cur.execute("SELECT * FROM scheduler_jobs WHERE id = ?", (job_id,)).fetchone()
            if row is None:
                return None
            job = _job_row(row)
            runs = [_run_row(r) for r in cur.execute(
                "SELECT * FROM scheduler_runs WHERE job_id = ? ORDER BY id", (job_id,)).fetchall()]
            cur.execute(
                "INSERT OR REPLACE INTO scheduler_trash (id, deleted_at, job, runs, deleted_by)"
                " VALUES (?, ?, ?, ?, ?)",
                (job_id, now, _dumps(job), _dumps(runs), _dumps(deleted_by)),
            )
            cur.execute("DELETE FROM scheduler_jobs WHERE id = ?", (job_id,))
            cur.execute("DELETE FROM scheduler_runs WHERE job_id = ?", (job_id,))
        return job

    def _list_trash(self, since: int) -> list[dict[str, Any]]:
        with self.db.transaction() as cur:
            cur.execute("DELETE FROM scheduler_trash WHERE deleted_at < ?", (since,))
            rows = cur.execute("SELECT * FROM scheduler_trash ORDER BY deleted_at DESC").fetchall()
        return [{"job": json.loads(r["job"]), "deleted_at": r["deleted_at"],
                 "deleted_by": json.loads(r["deleted_by"])} for r in rows]

    def _untrash(self, job_id: str, since: int) -> tuple[dict[str, Any], list[dict[str, Any]]] | None:
        """Take a job and its runs out of the trash (None when it is not there,
        or was deleted before ``since``). The caller puts the job back."""
        with self.db.transaction() as cur:
            row = cur.execute(
                "SELECT * FROM scheduler_trash WHERE id = ? AND deleted_at >= ?", (job_id, since)
            ).fetchone()
            if row is None:
                return None
            cur.execute("DELETE FROM scheduler_trash WHERE id = ?", (job_id,))
        return json.loads(row["job"]), json.loads(row["runs"])

    def _restore_runs(self, job_id: str, runs: list[dict[str, Any]]) -> None:
        with self.db.transaction() as cur:
            for run in runs[-RUNS_PER_JOB:]:
                cur.execute(
                    "INSERT INTO scheduler_runs (job_id, started_at, ended_at, status, reason, detail)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (job_id, run["started_at"], run.get("ended_at"), run["status"],
                     run.get("reason"), run.get("detail")),
                )

    def _append_run(self, job_id: str, run: dict[str, Any]) -> None:
        with self.db.transaction() as cur:
            cur.execute(
                "INSERT INTO scheduler_runs"
                " (job_id, started_at, ended_at, status, reason, detail)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (
                    job_id, run["started_at"], run.get("ended_at"), run["status"],
                    run.get("reason"), run.get("detail"),
                ),
            )
            cur.execute(
                "DELETE FROM scheduler_runs WHERE job_id = ? AND id NOT IN ("
                " SELECT id FROM scheduler_runs WHERE job_id = ? ORDER BY id DESC LIMIT ?)",
                (job_id, job_id, RUNS_PER_JOB),
            )

    def _resolve_queued_run(self, job_id: str, status: str, reason: str | None, suffix: str) -> bool:
        """Finish the newest dispatched run if it is still the bare "queued (...)"
        record: append how its message ended, and take that status."""
        with self.db.transaction() as cur:
            row = cur.execute(
                "SELECT id, status, detail FROM scheduler_runs WHERE job_id = ? AND status != 'skipped'"
                " ORDER BY id DESC LIMIT 1",
                (job_id,),
            ).fetchone()
            if row is None or row["status"] != "ok" or not _QUEUED_DETAIL.fullmatch(str(row["detail"] or "")):
                return False
            cur.execute(
                "UPDATE scheduler_runs SET status = ?, reason = ?, detail = ? WHERE id = ?",
                (status, reason, f"{row['detail']}, {suffix}", row["id"]),
            )
            return True

    def _fail_run(self, job_id: str, started_at: int, reason: str, detail: str) -> bool:
        """Turn the dispatched run that started at ``started_at`` into an error
        with ``reason``, its detail extended with ``detail``."""
        with self.db.transaction() as cur:
            row = cur.execute(
                "SELECT id, detail FROM scheduler_runs WHERE job_id = ? AND started_at = ? AND status = 'ok'"
                " ORDER BY id DESC LIMIT 1",
                (job_id, started_at),
            ).fetchone()
            if row is None:
                return False
            cur.execute(
                "UPDATE scheduler_runs SET status = 'error', reason = ?, detail = ? WHERE id = ?",
                (reason, f"{row['detail']}, then {detail}" if row["detail"] else detail, row["id"]),
            )
            return True

    def _list_runs(self, job_id: str, limit: int) -> list[dict[str, Any]]:
        with self.db.transaction() as cur:
            rows = cur.execute(
                "SELECT * FROM scheduler_runs WHERE job_id = ? ORDER BY id DESC LIMIT ?",
                (job_id, limit),
            ).fetchall()
        return [_run_row(row) for row in rows]

    def _count_dispatched_since(self, job_id: str, since: int) -> int:
        with self.db.transaction() as cur:
            row = cur.execute(
                "SELECT COUNT(*) FROM scheduler_runs"
                " WHERE job_id = ? AND started_at >= ? AND status IN ('ok', 'error')",
                (job_id, since),
            ).fetchone()
        return int(row[0])

    # ── async API ────────────────────────────────────────────────────────

    async def list_jobs(self) -> list[dict[str, Any]]:
        return await asyncio.to_thread(self._list_jobs)

    async def get_job(self, job_id: str) -> dict[str, Any] | None:
        return await asyncio.to_thread(self._get_job, job_id)

    async def put_job(self, job: dict[str, Any]) -> None:
        await asyncio.to_thread(self._put_job, job)

    async def set_state(self, job_id: str, state: dict[str, Any]) -> bool:
        return await asyncio.to_thread(self._set_state, job_id, state)

    async def set_enabled(
        self, job_id: str, enabled: bool, state: dict[str, Any], now: int,
        *, updated_by: dict[str, Any] | None = None, owner: dict[str, Any] | None = None,
    ) -> bool:
        return await asyncio.to_thread(
            self._set_enabled, job_id, enabled, state, now, updated_by, owner
        )

    async def delete_job(self, job_id: str) -> bool:
        return await asyncio.to_thread(self._delete_job, job_id)

    async def trash_job(self, job_id: str, now: int, deleted_by: dict[str, Any]) -> dict[str, Any] | None:
        return await asyncio.to_thread(self._trash_job, job_id, now, deleted_by)

    async def list_trash(self, since: int) -> list[dict[str, Any]]:
        return await asyncio.to_thread(self._list_trash, since)

    async def untrash(self, job_id: str, since: int) -> tuple[dict[str, Any], list[dict[str, Any]]] | None:
        return await asyncio.to_thread(self._untrash, job_id, since)

    async def restore_runs(self, job_id: str, runs: list[dict[str, Any]]) -> None:
        await asyncio.to_thread(self._restore_runs, job_id, runs)

    async def append_run(self, job_id: str, run: dict[str, Any]) -> None:
        await asyncio.to_thread(self._append_run, job_id, run)

    async def resolve_queued_run(self, job_id: str, status: str, reason: str | None, suffix: str) -> bool:
        return await asyncio.to_thread(self._resolve_queued_run, job_id, status, reason, suffix)

    async def fail_run(self, job_id: str, started_at: int, reason: str, detail: str) -> bool:
        return await asyncio.to_thread(self._fail_run, job_id, started_at, reason, detail)

    async def list_runs(self, job_id: str, limit: int) -> list[dict[str, Any]]:
        return await asyncio.to_thread(self._list_runs, job_id, limit)

    async def count_dispatched_since(self, job_id: str, since: int) -> int:
        return await asyncio.to_thread(self._count_dispatched_since, job_id, since)

    async def get_settings(self) -> dict[str, Any]:
        stored = await asyncio.to_thread(self.db.kv_get, SETTINGS_KEY, None)
        return stored if isinstance(stored, dict) else {}

    async def set_settings(self, settings: dict[str, Any], now: int) -> None:
        await asyncio.to_thread(partial(self.db.kv_set, SETTINGS_KEY, {**_LIFTED_CAPS, **settings}, now=now))

    async def get_creations(self) -> dict[str, Any]:
        stored = await asyncio.to_thread(self.db.kv_get, CREATIONS_KEY, None)
        return stored if isinstance(stored, dict) else {}

    async def set_creations(self, creations: dict[str, Any], now: int) -> None:
        await asyncio.to_thread(partial(self.db.kv_set, CREATIONS_KEY, creations, now=now))
