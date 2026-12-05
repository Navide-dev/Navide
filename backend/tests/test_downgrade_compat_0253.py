"""Data written by this version, read the way 0.2.53 reads it.

Going back to 0.2.53 must neither delete what this version kept nor turn a
"no limit" this version stores into a cap that stops the feature. Each test
writes through this version's store and then replays 0.2.53's own statements
or checks (quoted from its source) against the same database file.
"""

from __future__ import annotations

import sqlite3

import pytest

from agent_team_backend import webhook_triggers as wt
from agent_team_backend.agent_message_log import AgentMessageLog
from agent_team_backend.db import Database
from agent_team_backend.group_chat_store import (
    BUDGET_AUTO,
    BUDGET_UNLIMITED,
    GroupChatStore,
)
from agent_team_backend.scheduler_store import SETTINGS_KEY, SchedulerStore

# 0.2.53's values (agent_message_log.MAX_ROWS, scheduler.DEFAULT_SETTINGS).
OLD_MAX_ROWS = 500
OLD_SCHEDULER_DEFAULTS = {"max_runs_per_day": 24, "agent_max_runs_per_day": 288, "agent_runs_per_day": 300}


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "navide.db")
    yield database
    database.close()


def _count(db: Database, table: str) -> int:
    with db.transaction() as cur:
        return cur.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


# ── message log ──────────────────────────────────────────────────────────────


def _fill(log: AgentMessageLog, n: int) -> None:
    rows = [
        {"uid": f"u{i}", "created_at": 1_000 + i, "status": "failed" if i % 2 else "delivered",
         "sender": "a/x", "recipient": "b/y", "content": f"m{i}"}
        for i in range(n)
    ]
    for start in range(0, n, 500):
        assert log.append(rows[start:start + 500]) == len(rows[start:start + 500])


def test_old_append_prune_deletes_nothing(db):
    log = AgentMessageLog(db=db)
    _fill(log, 1200)
    with db.transaction() as cur:
        # 0.2.53 AgentMessageLog.append: insert, then prune to the newest 500.
        cur.execute(
            "INSERT INTO agent_message_log (uid, created_at, status, sender, recipient, content, seq)"
            " VALUES ('old-app', 9999, 'delivered', 'a/x', 'b/y', 'from 0.2.53', 5000)"
        )
        cur.execute(
            "DELETE FROM agent_message_log WHERE uid NOT IN"
            " (SELECT uid FROM agent_message_log ORDER BY created_at DESC, seq DESC LIMIT ?)",
            (OLD_MAX_ROWS,),
        )
    assert _count(db, "agent_message_log") == 1201


def test_old_clear_still_clears_what_the_old_app_shows(db):
    log = AgentMessageLog(db=db)
    _fill(log, 1200)
    with db.transaction() as cur:
        # 0.2.53 AgentMessageLog.clear with its default keep list.
        cur.execute("DELETE FROM agent_message_log WHERE status NOT IN (?, ?)", ("queued", "delivering"))
        hidden = cur.execute("SELECT COUNT(*) FROM agent_message_log WHERE created_at < ?", (1_000 + 700,)).fetchone()[0]
        shown = cur.execute("SELECT COUNT(*) FROM agent_message_log WHERE created_at >= ?", (1_000 + 700,)).fetchone()[0]
    # The 700 rows 0.2.53 never showed are all kept; what it showed is cleared.
    assert hidden == 700
    assert shown == 0


def test_this_versions_own_deletes_are_not_held_back(db):
    log = AgentMessageLog(db=db)
    _fill(log, 1200)
    assert log.purge_expired(now_ms=1_000 + 600 + 30 * 86_400_000, batch=10_000) == 600
    assert _count(db, "agent_message_log") == 600
    assert log.clear(keep_statuses=[]) == 600
    assert _count(db, "agent_message_log") == 0
    assert _count(db, "agent_message_log_delete_permit") == 0


# ── webhooks ─────────────────────────────────────────────────────────────────


def test_webhook_no_limit_is_stored_as_a_number_the_old_app_never_reaches(db):
    store = wt.WebhookStore(db)
    trigger, _key = store.create(name="ci", workspace="/w", pipeline_id="p", kind="webhook", per_minute=0, per_day=0)
    assert (trigger["per_minute"], trigger["per_day"]) == (0, 0)
    with db.transaction() as cur:
        row = cur.execute("SELECT per_minute, per_day FROM webhook_triggers WHERE id = ?", (trigger["id"],)).fetchone()
    # 0.2.53 webhook_service: refused when runs today >= per_day.
    assert not 10_000 >= row["per_day"]
    # 0.2.53 webhook_listener.RateLimiter(per_minute): refused when len(times) >= limit.
    assert not 10_000 >= row["per_minute"]
    store.set_limits(trigger["id"], 0, 7, 30)
    assert [(t["per_minute"], t["per_day"]) for t in store.list()] == [(0, 7)]


def test_webhook_zero_already_stored_is_moved_once(tmp_path):
    db = Database(tmp_path / "navide.db")
    for version, step in enumerate(
        (wt._create_schema, wt._add_runs, wt._add_github, wt._add_forms, wt._add_run_sessions, wt._lift_old_defaults), 1
    ):
        db.migrate("webhook", version, step)
    with db.transaction() as cur:
        cur.execute(
            "INSERT INTO webhook_triggers (id, name, workspace, pipeline_id, kind, enabled, token_hash, per_minute,"
            " per_day, no_gate_ack, approval_timeout_min, created_at, updated_at) "
            "VALUES ('t', 'n', '/w', 'p', 'webhook', 1, 'h', 30, 0, 0, 30, 0, 0)"
        )
    store = wt.WebhookStore(db)
    with db.transaction() as cur:
        assert cur.execute("SELECT per_minute, per_day FROM webhook_triggers").fetchone()[:] == (30, wt.STORED_NO_LIMIT)
    assert [(t["per_minute"], t["per_day"]) for t in store.list()] == [(30, 0)]
    db.close()


# ── group chats ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize("budget", [BUDGET_AUTO, BUDGET_UNLIMITED])
def test_group_chat_auto_and_no_limit_do_not_stop_the_old_app(db, budget):
    store = GroupChatStore(db)
    chat = store.create(name="g", members=["p1", "p2"], budget_per_hour=budget, max_rounds=0)
    assert (chat.budget_per_hour, chat.max_rounds) == (budget, 0)
    assert (store.get(chat.id).budget_per_hour, store.get(chat.id).max_rounds) == (budget, 0)
    seg = store.start_segment(chat.id, topic="t", order=["p1"], max_rounds=0, budget_tokens=0)
    assert (store.segment(seg.id).max_rounds, store.segment(seg.id).budget_tokens) == (0, 0)
    with db.transaction() as cur:
        c = cur.execute("SELECT budget_per_hour, max_rounds FROM group_chats").fetchone()
        s = cur.execute("SELECT max_rounds, budget_tokens, used_tokens FROM group_chat_segments").fetchone()
    used = 1_000_000
    # 0.2.53 group_chat_engine: spent when used >= budget_per_hour; a segment
    # converges when round > max_rounds or used_tokens >= budget_tokens * 0.8.
    assert not used >= c["budget_per_hour"]
    assert not 21 > c["max_rounds"]
    assert not 21 > s["max_rounds"]
    assert not used >= s["budget_tokens"] * 0.8
    store.update(chat.id, {"budget_per_hour": 20_000, "max_rounds": 5})
    assert (store.get(chat.id).budget_per_hour, store.get(chat.id).max_rounds) == (20_000, 5)


def test_group_chat_values_already_stored_are_moved_once(tmp_path):
    from agent_team_backend.group_chat_store import STORED_BUDGET_AUTO, STORED_UNLIMITED, _create_schema

    db = Database(tmp_path / "navide.db")
    db.migrate("group_chats", 1, _create_schema)
    with db.transaction() as cur:
        cur.execute("INSERT INTO group_chats (id, name, budget_per_hour, max_rounds, created_at, updated_at)"
                    " VALUES ('a', 'a', -1, 0, 0, 0), ('b', 'b', 0, 4, 0, 0), ('c', 'c', 50000, 3, 0, 0)")
    store = GroupChatStore(db)
    with db.transaction() as cur:
        assert [tuple(r) for r in cur.execute("SELECT budget_per_hour, max_rounds FROM group_chats ORDER BY id")] == [
            (STORED_BUDGET_AUTO, STORED_UNLIMITED), (STORED_UNLIMITED, 4), (50_000, 3)]
    assert [(c.budget_per_hour, c.max_rounds) for c in store.list()] == [(BUDGET_AUTO, 0), (BUDGET_UNLIMITED, 4), (50_000, 3)]
    db.close()


# ── scheduler ────────────────────────────────────────────────────────────────


def _old_settings(stored: dict) -> dict:
    # 0.2.53 scheduler.settings(): normalize_settings(stored) over DEFAULT_SETTINGS.
    merged = {**OLD_SCHEDULER_DEFAULTS, **stored}
    return {key: merged[key] for key in OLD_SCHEDULER_DEFAULTS}


def test_scheduler_lifted_caps_stay_off_in_the_old_app(db):
    SchedulerStore(db)
    assert _old_settings(db.kv_get(SETTINGS_KEY)) == dict.fromkeys(OLD_SCHEDULER_DEFAULTS)


def test_scheduler_a_users_own_cap_is_kept(db):
    db.kv_set(SETTINGS_KEY, {"max_runs_per_day": 50}, now=0)
    SchedulerStore(db)
    assert _old_settings(db.kv_get(SETTINGS_KEY)) == {
        "max_runs_per_day": 50, "agent_max_runs_per_day": None, "agent_runs_per_day": None,
    }


async def test_scheduler_saving_settings_keeps_the_old_total_off(db):
    store = SchedulerStore(db)
    await store.set_settings({"max_runs_per_day": 10, "agent_max_runs_per_day": None,
                              "agent_min_every_ms": 300_000, "max_every_ms": 10**9}, now=1)
    assert _old_settings(db.kv_get(SETTINGS_KEY)) == {
        "max_runs_per_day": 10, "agent_max_runs_per_day": None, "agent_runs_per_day": None,
    }


def test_integrity(tmp_path):
    path = tmp_path / "navide.db"
    database = Database(path)
    AgentMessageLog(db=database)
    wt.WebhookStore(database)
    GroupChatStore(database)
    SchedulerStore(database)
    database.close()
    assert sqlite3.connect(path).execute("PRAGMA integrity_check").fetchone()[0] == "ok"
