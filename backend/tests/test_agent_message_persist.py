"""B9: the message log and cli_send outcomes outlive a restart, the old
500-row / one-hour bounds, and are kept for the user's retention setting —
with every read an index lookup however many rows are kept."""

from __future__ import annotations

import pytest

from agent_team_backend.agent_message_log import (
    DAY_MS,
    DEFAULT_RETENTION_DAYS,
    AgentMessageLog,
)
from agent_team_backend.agent_message_status import AgentMessageStatus
from agent_team_backend.db import Database

NOW = 1_800_000_000_000
HOUR_MS = 3_600_000


def _row(uid: str, created_at: int, sender: str = "commander", recipient: str = "worker", **over):
    row = {
        "uid": uid,
        "created_at": created_at,
        "status": "delivered",
        "sender": sender,
        "recipient": recipient,
        "content": f"body {uid}",
    }
    row.update(over)
    return row


def _all_history(store: AgentMessageLog, names: list[str], page: int) -> list[str]:
    """Every uid, oldest first, read page by page through the cursor."""
    uids: list[str] = []
    before = None
    while True:
        rows, before = store.history(names, page, before)
        uids[:0] = [r["uid"] for r in rows]
        if before is None:
            return uids


def test_the_log_and_send_outcomes_survive_a_restart(tmp_path):
    path = tmp_path / "navide.db"
    db = Database(path)
    AgentMessageLog(db=db).append([_row("a:1", NOW - 1000), _row("a:2", NOW)])
    status = AgentMessageStatus(db=db)
    status.record_sent("k1", created_at=NOW - 1000, target="ws/worker", origin="p1", excerpt="do it")
    status.settle("k1", status="delivered", reason=None, settled_at=NOW)
    db.close()

    reopened = Database(path)
    rows, more = AgentMessageLog(db=reopened).history(["worker"], 50)
    assert [r["uid"] for r in rows] == ["a:1", "a:2"]
    assert more is None
    assert AgentMessageStatus(db=reopened).get("k1") == {
        "msg_key": "k1",
        "created_at": NOW - 1000,
        "target": "ws/worker",
        "origin": "p1",
        "excerpt": "do it",
        "status": "delivered",
        "reason": None,
        "settled_at": NOW,
    }


def test_more_than_500_rows_over_more_than_an_hour_are_all_readable(tmp_path):
    store = AgentMessageLog(db=Database(tmp_path / "navide.db"))
    # 1,200 messages spread over five hours, half of them to someone else.
    rows = [
        _row(f"m:{i}", NOW - 5 * HOUR_MS + i * 15_000, recipient="worker" if i % 2 == 0 else "other")
        for i in range(1200)
    ]
    for i in range(0, len(rows), 300):
        store.append(rows[i:i + 300])

    assert _all_history(store, ["worker"], 200) == [f"m:{i}" for i in range(0, 1200, 2)]
    assert _all_history(store, ["commander"], 500) == [f"m:{i}" for i in range(1200)]


def test_history_pages_break_created_at_ties_without_losing_a_row(tmp_path):
    store = AgentMessageLog(db=Database(tmp_path / "navide.db"))
    store.append([_row(f"t:{i}", NOW) for i in range(25)])
    assert _all_history(store, ["worker"], 7) == [f"t:{i}" for i in range(25)]


def test_a_send_outcome_is_kept_past_the_old_bounds(tmp_path):
    status = AgentMessageStatus(db=Database(tmp_path / "navide.db"))
    for i in range(600):
        status.record_sent(f"k{i}", created_at=NOW - 2 * HOUR_MS + i, target="ws/w", origin="p1", excerpt="x")
    status.settle("k0", status="failed", reason="pane-closed", settled_at=NOW)
    row = status.get("k0")
    assert row is not None and row["status"] == "failed" and row["reason"] == "pane-closed"


def test_expired_rows_are_purged_and_recent_ones_kept(tmp_path):
    db = Database(tmp_path / "navide.db")
    store = AgentMessageLog(db=db)
    status = AgentMessageStatus(db=db)
    old = NOW - (DEFAULT_RETENTION_DAYS + 1) * DAY_MS
    store.append([_row(f"old:{i}", old + i) for i in range(5)] + [_row("new:1", NOW - DAY_MS)])
    status.record_sent("old", created_at=old, target="t", origin="o", excerpt="")
    status.record_sent("new", created_at=NOW, target="t", origin="o", excerpt="")

    # Small batches: the purge repeats until one comes back short.
    deleted = []
    while (n := store.purge_expired(NOW, batch=2)) > 0:
        deleted.append(n)
    assert deleted == [2, 2, 1]
    assert status.purge_before(store.cutoff_ms(NOW), 100) == 1
    assert [r["uid"] for r in store.tail()] == ["new:1"]
    assert status.get("old") is None and status.get("new") is not None


def test_keep_all_never_purges(tmp_path):
    db = Database(tmp_path / "navide.db")
    store = AgentMessageLog(db=db)
    store.append([_row("ancient", NOW - 3650 * DAY_MS)])
    store.set_retention_days(None, now=NOW)

    assert store.retention_days() is None
    assert store.cutoff_ms(NOW) is None
    assert store.purge_expired(NOW) == 0
    assert [r["uid"] for r in store.tail()] == ["ancient"]
    # The setting itself survives a restart.
    assert AgentMessageLog(db=db).retention_days() is None


def test_retention_setting_defaults_to_30_days_and_validates(tmp_path):
    store = AgentMessageLog(db=Database(tmp_path / "navide.db"))
    assert store.retention_days() == 30
    assert store.set_retention_days(7, now=NOW) == 7
    assert store.retention_days() == 7
    for bad in (0, -1, 36501, 1.5, "30", True):
        with pytest.raises(ValueError):
            store.set_retention_days(bad, now=NOW)  # type: ignore[arg-type]
    assert store.retention_days() == 7


@pytest.fixture(scope="module")
def big_log(tmp_path_factory):
    """50,000 messages among 20 panes."""
    db = Database(tmp_path_factory.mktemp("big") / "navide.db")
    store = AgentMessageLog(db=db)
    statuses = ("delivered", "delivered", "delivered", "failed", "queued")
    batch = []
    for i in range(50_000):
        batch.append(_row(
            f"b:{i}", NOW - 50_000 * 1000 + i * 1000,
            sender=f"pane-{i % 20}", recipient=f"pane-{(i + 1) % 20}",
            status=statuses[i % len(statuses)], correlation_id=f"c:{i}",
        ))
        if len(batch) == 1000:
            store.append(batch)
            batch = []
    return db, store


def _plans(db: Database, run) -> list[str]:
    """The query plan of every statement ``run`` makes against the log."""
    sql: list[str] = []
    db._conn.set_trace_callback(sql.append)  # noqa: SLF001
    try:
        run()
    finally:
        db._conn.set_trace_callback(None)  # noqa: SLF001
    reads = [q for q in sql if "agent_message_log" in q and q.lstrip().upper().startswith(("SELECT", "DELETE"))]
    assert reads, "nothing was queried"
    plans = []
    with db.transaction() as cur:
        for q in reads:
            plans.extend(r["detail"] for r in cur.execute("EXPLAIN QUERY PLAN " + q).fetchall())
    return plans


@pytest.mark.parametrize(
    "name, run",
    [
        ("history", lambda s: s.history(["pane-3", "ws/pane-3"], 50)),
        ("history page 2", lambda s: s.history(["pane-3"], 50, f"{NOW - 10_000_000}:999999")),
        ("pending_incoming", lambda s: s.pending_incoming("pane-4", 50)),
        ("incoming", lambda s: s.incoming("pane-4", include_delivered=True, limit=50)),
        ("by_correlation", lambda s: s.by_correlation(["c:10", "c:49999"])),
        ("tail", lambda s: s.tail(500)),
        ("purge", lambda s: s.purge_expired(NOW + 31 * DAY_MS - 49_000_000, batch=10)),
    ],
)
def test_reads_stay_on_an_index_at_50k_rows(big_log, name, run):
    db, store = big_log
    plans = _plans(db, lambda: run(store))
    # A bare "SCAN agent_message_log" walks every row; every lookup here must
    # be a SEARCH on an index, or an ordered index walk stopped by its LIMIT.
    table = [p for p in plans if p.startswith(("SCAN agent_message_log", "SEARCH agent_message_log"))]
    assert table and all("INDEX" in p for p in table), (name, plans)
    if name != "by_correlation":
        # by_correlation sorts only the replies it found (a handful of
        # correlation ids); every other read pages in index order.
        assert not any("TEMP B-TREE" in p for p in plans), (name, plans)


def test_history_at_50k_rows_returns_the_right_page(big_log):
    _db, store = big_log
    rows, before = store.history(["pane-3"], 10)
    assert len(rows) == 10 and before is not None
    assert all("pane-3" in (r["sender"], r["recipient"]) for r in rows)
    assert rows[-1]["uid"] in {"b:49982", "b:49983"}
