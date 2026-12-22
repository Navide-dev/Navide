"""Settings → Usage statistics: the feature counts, the page's report, its
settings and messages, and that nothing in it reaches the network."""

from __future__ import annotations

import asyncio
import json
import re
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from agent_team_backend import app, settings_registry, usage_stats, ws_handlers
from agent_team_backend.cost_ledger import CostLedger
from agent_team_backend.db import Database

TODAY = date(2026, 12, 21)


@pytest.fixture
def db(tmp_path: Path) -> Database:
    return Database(tmp_path / "navide.db")


@pytest.fixture
def stats(db: Database) -> usage_stats.UsageStats:
    return usage_stats.UsageStats(db)


def _midday(day: date) -> float:
    return datetime(day.year, day.month, day.day, 12).timestamp()


# ── feature counts ────────────────────────────────────────────────────────


def test_counts_a_known_feature_per_day_and_refuses_anything_else(stats: usage_stats.UsageStats) -> None:
    assert stats.increment("pane_opened", TODAY)
    assert stats.increment("pane_opened", TODAY)
    assert stats.increment("pane_opened", TODAY - timedelta(days=1))
    assert not stats.increment("/Users/someone/project", TODAY)
    counts = {e["id"]: e["count"] for e in stats.feature_counts(TODAY.isoformat())}
    assert counts["pane_opened"] == 2
    assert set(counts) == set(usage_stats.FEATURES)
    everything = stats.feature_counts(None)
    assert everything[0] == {"id": "pane_opened", "count": 3}


def test_the_table_holds_only_feature_day_and_count(db: Database, stats: usage_stats.UsageStats) -> None:
    with db.transaction() as cur:
        cols = [r[1] for r in cur.execute("PRAGMA table_info(feature_use)").fetchall()]
    assert cols == ["feature", "day", "count"]


def test_switched_off_nothing_is_counted(stats: usage_stats.UsageStats) -> None:
    assert stats.settings() == {"record": True, "retention_days": 90}
    stats.set_settings(record=False)
    assert not stats.increment("message_sent", TODAY)
    assert all(e["count"] == 0 for e in stats.feature_counts(None))
    stats.set_settings(record=True)
    assert stats.increment("message_sent", TODAY)


def test_retention_drops_only_older_days(stats: usage_stats.UsageStats) -> None:
    stats.increment("schedule_run", TODAY - timedelta(days=40))
    stats.increment("schedule_run", TODAY)
    # Stored as set_settings would, without its own prune against the real date.
    stats._db.kv_set(usage_stats.SETTINGS_KEY, {"record": True, "retention_days": 30}, now=0)
    assert stats.prune(TODAY) == 1
    assert {e["id"]: e["count"] for e in stats.feature_counts(None)}["schedule_run"] == 1
    stats.set_settings(retention_days=None)
    assert stats.settings()["retention_days"] is None
    with pytest.raises(ValueError):
        stats.set_settings(retention_days=0)
    with pytest.raises(ValueError):
        stats.set_settings(record="yes")


def test_clear_deletes_the_counts_and_leaves_the_other_stores(db: Database, stats: usage_stats.UsageStats) -> None:
    CostLedger(db)
    with db.transaction() as cur:
        cur.execute(
            "INSERT INTO usage_calls (vendor, dedup_key, session_id, cwd, workspace, pane, model, ts, input,"
            " cache_read, cache_write_5m, cache_write_1h, output, source_file, profile_id)"
            " VALUES ('claude', 'k', 's', '', '', '', 'opus', ?, 1, 0, 0, 0, 1, '', '')",
            (time.time(),),
        )
    stats.increment("pipeline_run", TODAY)
    assert stats.clear() == 1
    assert all(e["count"] == 0 for e in stats.feature_counts(None))
    with db.transaction() as cur:
        assert cur.execute("SELECT COUNT(*) FROM usage_calls").fetchone()[0] == 1


def test_count_queues_the_write_and_never_raises(stats: usage_stats.UsageStats) -> None:
    from agent_team_backend.db_executor import submit_to_db_thread

    usage_stats.install(None)
    usage_stats.count("pane_opened")  # not installed: nothing
    usage_stats.install(stats)
    try:
        usage_stats.count("pane_opened")
        usage_stats.count("not-a-feature")
        submit_to_db_thread(lambda: None).result(timeout=5)
    finally:
        usage_stats.install(app.usage_stats)
    assert stats.feature_counts(None)[0] == {"id": "pane_opened", "count": 1}


# ── the page ──────────────────────────────────────────────────────────────


def _seed(db: Database) -> None:
    CostLedger(db)
    rows = [
        ("claude", "a", "s1", "p1", "opus", TODAY, 100, 50),
        ("claude", "b", "s1", "p1", "opus", TODAY - timedelta(days=3), 10, 5),
        ("codex", "c", "s2", "p2", "gpt", TODAY - timedelta(days=20), 7, 3),
        ("codex", "d", "s3", "p3", "gpt", TODAY - timedelta(days=100), 1, 1),
    ]
    with db.transaction() as cur:
        for vendor, key, session, pane, model, day, inp, out in rows:
            ts = _midday(day)
            cur.execute(
                "INSERT INTO usage_calls (vendor, dedup_key, session_id, cwd, workspace, pane, model, ts, input,"
                " cache_read, cache_write_5m, cache_write_1h, output, source_file, profile_id)"
                " VALUES (?, ?, ?, '/private/x', '/private/x', ?, ?, ?, ?, 0, 0, 0, ?, '/private/log', '')",
                (vendor, key, session, pane, model, ts, inp, out),
            )
            cur.execute(
                "INSERT OR IGNORE INTO pane_sessions (pane, vendor, session_id, workspace, first_ts, last_ts)"
                " VALUES (?, ?, ?, '/private/x', ?, ?)", (pane, vendor, session, ts, ts),
            )
        cur.execute("CREATE TABLE scheduler_runs (job_id TEXT, started_at INTEGER, status TEXT)")
        cur.execute("INSERT INTO scheduler_runs VALUES ('j', ?, 'ok')", (int(_midday(TODAY) * 1000),))
        cur.execute("INSERT INTO scheduler_runs VALUES ('j', ?, 'skipped')", (int(_midday(TODAY) * 1000),))
        cur.execute("CREATE TABLE quota_cycles (resets_at REAL)")
        cur.execute("INSERT INTO quota_cycles VALUES (?)", (_midday(TODAY - timedelta(days=2)),))
    started = datetime.fromtimestamp(_midday(TODAY - timedelta(days=1)), timezone.utc)
    iso = started.strftime("%Y-%m-%dT%H:%M:%SZ")
    db.kv_set("tokens.workspace./private/x", {"runs": [{"started_at": iso}], "current_run": {"started_at": iso}},
              now=0)


def test_the_report_follows_the_period(db: Database, stats: usage_stats.UsageStats) -> None:
    _seed(db)
    stats.increment("pane_opened", TODAY)
    stats.increment("pane_opened", TODAY - timedelta(days=20))
    week = usage_stats.report("7d", db=db, stats=stats, today=TODAY)
    month = usage_stats.report("30d", db=db, stats=stats, today=TODAY)
    everything = usage_stats.report("all", db=db, stats=stats, today=TODAY)
    assert week["totals"]["calls"] == 2 and month["totals"]["calls"] == 3 and everything["totals"]["calls"] == 4
    assert week["totals"]["tokens"] == 165
    assert week["totals"]["sessions"] == 1 and month["totals"]["sessions"] == 2
    assert week["totals"]["panes"] == 1
    assert week["totals"]["automation"] == 3  # one scheduled run (not the skipped one) + two pipeline runs
    assert week["other"] == {"quota_cycles": 1, "ships": 0, "evolve_runs": 0, "schedule_runs": 1, "pipeline_runs": 2}
    assert week["since_day"] == (TODAY - timedelta(days=6)).isoformat() and everything["since_day"] is None
    assert {(d["day"], d["vendor"]) for d in week["daily"]} == {
        (TODAY.isoformat(), "claude"), ((TODAY - timedelta(days=3)).isoformat(), "claude")}
    assert week["models"] == [{"vendor": "claude", "model": "opus", "calls": 2, "tokens": 165}]
    assert {e["id"]: e["count"] for e in week["features"]}["pane_opened"] == 1
    assert {e["id"]: e["count"] for e in month["features"]}["pane_opened"] == 2


def test_the_report_carries_no_path_session_or_pane(db: Database, stats: usage_stats.UsageStats) -> None:
    _seed(db)
    text = json.dumps(usage_stats.report("all", db=db, stats=stats, today=TODAY))
    for leak in ("/private", "s1", "p1", "dedup", "cwd", "workspace"):
        assert leak not in text


def test_a_store_that_is_not_there_counts_zero(db: Database) -> None:
    report = usage_stats.report("30d", db=db, stats=None, today=TODAY)
    assert report["totals"] == {"calls": 0, "tokens": 0, "panes": 0, "sessions": 0, "automation": 0, "errors": 0}
    with pytest.raises(ValueError):
        usage_stats.report("90d", db=db, stats=None)


def test_errors_are_grouped_and_warnings_left_out(db: Database) -> None:
    now = datetime.now(timezone.utc).isoformat()
    old = (datetime.now(timezone.utc) - timedelta(days=60)).isoformat()
    errors = [
        {"ts": now, "level": "error", "code": "ws.request_timeout"},
        {"ts": now, "level": "error", "code": "quota.exhausted"},
        {"ts": now, "level": "error", "code": "claude.login_expired"},
        {"ts": now, "level": "error", "code": "ws.internal_error"},
        {"ts": now, "level": "warn", "code": "ws.internal_error"},
        {"ts": old, "level": "error", "code": "ws.internal_error"},
    ]
    report = usage_stats.report("7d", db=db, stats=None, errors=errors)
    assert report["errors"] == [{"group": "timeout", "count": 1}, {"group": "quota", "count": 1},
                                {"group": "login", "count": 1}, {"group": "other", "count": 1}]
    assert report["totals"]["errors"] == 4
    assert usage_stats.error_group("") == "other"


def test_ship_and_evolve_runs_come_from_the_workspace_databases(tmp_path: Path, db: Database) -> None:
    wdb = Database(tmp_path / "ws" / "navide.db")
    with wdb.transaction() as cur:
        cur.execute("CREATE TABLE ship_log (at INTEGER)")
        cur.execute("CREATE TABLE evolve_runs (started_at INTEGER)")
        cur.execute("INSERT INTO ship_log VALUES (?)", (int(time.time()),))
        cur.execute("INSERT INTO evolve_runs VALUES (?)", (int(time.time() * 1000),))
    report = usage_stats.report("7d", db=db, stats=None, workspace_dbs=[wdb, wdb])
    assert report["other"]["ships"] == 1 and report["other"]["evolve_runs"] == 1


# ── messages ──────────────────────────────────────────────────────────────


class _Session:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_json(self, msg: dict[str, Any]) -> None:
        self.sent.append(msg)


def _send(name: str, payload: dict[str, Any]) -> dict[str, Any]:
    session = _Session()
    asyncio.run(ws_handlers._REGISTRY[name](session, "m", name, payload))
    return session.sent[0]


@pytest.fixture
def window(db: Database, stats: usage_stats.UsageStats, monkeypatch: pytest.MonkeyPatch) -> usage_stats.UsageStats:
    monkeypatch.setattr(app, "is_main_window", lambda _s: True)
    monkeypatch.setattr(app, "database", db)
    monkeypatch.setattr(app, "usage_stats", stats)
    monkeypatch.setattr(usage_stats, "_workspace_dbs", lambda: [])
    monkeypatch.setattr(usage_stats, "_errors", lambda _since: [])
    return stats


def test_the_messages_are_registered() -> None:
    for name, fn in usage_stats.HANDLERS.items():
        assert ws_handlers._REGISTRY[name] is fn


def test_get_set_and_clear(window: usage_stats.UsageStats) -> None:
    window.increment("share_link_created")
    got = _send("usage_stats.get", {"period": "30d"})
    assert got["ok"] and got["payload"]["period"] == "30d"
    assert got["payload"]["settings"] == {"record": True, "retention_days": 90}
    assert _send("usage_stats.get", {"period": "year"})["error"]["code"] == "BAD_REQUEST"
    saved = _send("usage_stats.settings_set", {"record": False, "retention_days": None})
    assert saved["payload"]["settings"] == {"record": False, "retention_days": None}
    assert _send("usage_stats.settings_set", {"retention_days": 0})["error"]["code"] == "BAD_REQUEST"
    assert _send("usage_stats.clear", {})["payload"] == {"ok": True, "deleted": 1}


def test_only_a_main_window_asks(window: usage_stats.UsageStats, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app, "is_main_window", lambda _s: False)
    for name in usage_stats.HANDLERS:
        assert _send(name, {})["error"]["code"] == "FORBIDDEN"


# ── settings registry ─────────────────────────────────────────────────────


def test_the_switch_and_retention_are_settings() -> None:
    record = settings_registry.lookup("usage_stats.record")
    days = settings_registry.lookup("usage_stats.retention_days")
    assert record.tier == "b" and record.default is True and record.label_key == "settings.usage-stats.record"
    assert days.tier == "b" and days.default == 90 and days.nullable
    # Turning recording off, or keeping counts longer, is written at once.
    assert settings_registry.tier_for(record, True, False) == "a"
    assert settings_registry.tier_for(record, False, True) == "b"
    assert settings_registry.tier_for(days, 90, None) == "a"
    assert settings_registry.tier_for(days, 90, 30) == "b"


# ── no network ────────────────────────────────────────────────────────────

_NETWORK = re.compile(
    r"\b(import|from)\s+(httpx|requests|aiohttp|urllib|http|socket|websockets|ssl|asyncio\.streams)\b"
    r"|urllib\.request|http\.client|socket\.|websockets\.|aiohttp\.|httpx\.|requests\.|open_connection"
    r"|\bfetch\(|XMLHttpRequest|WebSocket|EventSource|sendBeacon"
)


def test_the_stats_module_reaches_no_network() -> None:
    source = Path(usage_stats.__file__).read_text(encoding="utf-8")
    assert _NETWORK.findall(source) == []
    imported = set(re.findall(r"^\s*(?:from\s+(\S+)\s+import|import\s+(\S+))", source, re.M))
    modules = {a or b for a, b in imported}
    assert modules <= {"__future__", "logging", "sqlite3", "time", "datetime", "typing", ".db", ".ipc",
                       ".db_executor", ".quota_failover", ".error_ledger", "."}, modules
