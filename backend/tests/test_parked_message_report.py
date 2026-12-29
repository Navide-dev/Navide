"""A cli_send left "queued" for good: what no window can deliver any more is
reported as failed, can always be withdrawn, and old ones are ended once."""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging, app
from agent_team_backend.agent_message_log import AgentMessageLog
from agent_team_backend.agent_message_status import AgentMessageStatus, settle_stranded
from agent_team_backend.db import Database
from agent_team_backend.mcp_server import server as plan_mcp, wiring as plan_mcp_wiring

NOW = 1_800_000_000_000
HOUR_MS = 3_600_000
LOST = '{"key":"window-reloaded"}'


def _row(uid: str, created_at: int, **over: Any) -> dict[str, Any]:
    row = {
        "uid": uid, "created_at": created_at, "status": "queued", "sender": "commander",
        "recipient": "worker", "content": f"body {uid}", "recipient_workspace": "/ws/alpha",
    }
    row.update(over)
    return row


@pytest.fixture
def stores(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    agent_messaging._reset_for_test()
    plan_mcp._mcp_message_status.clear()
    db = Database(tmp_path / "navide.db")
    log, status = AgentMessageLog(db=db), AgentMessageStatus(db=db)
    events: list[dict[str, Any]] = []

    async def fake_broadcast(event: dict[str, Any], **_kw: Any) -> None:
        events.append(event)

    monkeypatch.setattr(app, "agent_message_log", log)
    monkeypatch.setattr(app, "agent_message_status", status)
    monkeypatch.setattr(app, "broadcast", fake_broadcast)
    monkeypatch.setattr(plan_mcp, "_CANCEL_VERDICT_TIMEOUT_S", 0.05)
    monkeypatch.setattr(plan_mcp, "_resumed_at", time.time() - 601)  # every window has had its time to return
    monkeypatch.setattr(plan_mcp, "_ticked_at", time.time())
    yield SimpleNamespace(db=db, log=log, status=status, events=events)
    agent_messaging._reset_for_test()
    plan_mcp._mcp_message_status.clear()


class _Socket:
    async def send_json(self, _payload: dict[str, Any]) -> None:
        pass


async def _report(msg_key: str, ok: bool, reason: str) -> None:
    await app.handle_message(app.Session(_Socket()), {  # type: ignore[arg-type]
        "id": "x", "type": "agent_msg.delivered", "payload": {"msg_key": msg_key, "ok": ok, "reason": reason},
    })
    await asyncio.sleep(0)


def _ctx(pane_id: str) -> Any:
    params = {"pane": pane_id, "t": plan_mcp_wiring.caller_token(pane_id)}
    return SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(query_params=params)))


def _stored_send(stores: Any, *, origin: str = "pa") -> None:
    """A send from before this backend started: only the tables know it."""
    stores.status.record_sent("k1", created_at=NOW, target="alpha/worker", origin=origin, excerpt="do it")
    stores.log.append([_row("a:1", NOW, correlation_id="k1")])


# ── The snapshot ───────────────────────────────────────────────────────────
def test_the_snapshot_carries_waiting_rows_older_than_the_newest_500(stores: Any) -> None:
    stores.log.append([
        _row("parked", 1),
        _row("unknown-pane", 2, recipient_workspace=""),
        _row("done", 3, status="delivered"),
    ])
    stores.log.append([_row(f"n:{i}", 10 + i, status="delivered") for i in range(500)])

    assert "parked" not in [r["uid"] for r in stores.log.tail()]
    uids = [r["uid"] for r in stores.log.tail(with_queued=True)]
    assert uids[0] == "parked"
    assert len(uids) == len(set(uids)) == 501


def test_waiting_rows_are_found_through_an_index(stores: Any) -> None:
    with stores.db.transaction() as cur:
        plan = " ".join(r["detail"] for r in cur.execute(
            "EXPLAIN QUERY PLAN SELECT uid FROM agent_message_log WHERE status = 'queued'"
            " AND recipient_workspace > '' ORDER BY created_at DESC, seq DESC LIMIT 500"
        ).fetchall())
    assert "agent_message_log_queued" in plan and "TEMP B-TREE" not in plan


# ── The report ─────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_a_lost_send_names_its_restored_sender_once(stores: Any) -> None:
    _stored_send(stores)
    agent_messaging.register("pa-new", "commander", "/ws/alpha")
    agent_messaging.add_aliases("pa-new", ["pa"], "/ws/alpha")

    await _report("k1", False, LOST)
    await plan_mcp.run_in_db_thread(lambda: None)
    await _report("k1", False, LOST)

    row = stores.status.get("k1")
    assert (row["status"], row["reason"]) == ("failed", "window-reloaded")
    assert [e["payload"].get("lost") for e in stores.events] == [
        {"sender_pane_id": "pa-new", "target": "alpha/worker", "excerpt": "do it"}, None,
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("ok, reason", [
    (True, ""), (False, '{"key":"inject-failed"}'), (False, '{"key":"cancelled"}'), (False, '{"key":"pane-closed"}'),
])
async def test_other_verdicts_name_nobody(stores: Any, ok: bool, reason: str) -> None:
    _stored_send(stores)
    agent_messaging.register("pa", "commander", "/ws/alpha")
    await _report("k1", ok, reason)
    assert "lost" not in stores.events[0]["payload"]


@pytest.mark.asyncio
async def test_a_closed_pane_fails_the_send_at_once_and_a_successor_can_still_deliver_it(stores: Any) -> None:
    _stored_send(stores)
    agent_messaging.register("pa", "commander", "/ws/alpha")
    await _report("k1", False, '{"key":"pane-closed"}')
    await plan_mcp.run_in_db_thread(lambda: None)
    assert (stores.status.get("k1")["status"], stores.status.get("k1")["reason"]) == ("failed", "pane-closed")
    await _report("k1", True, "")
    await plan_mcp.run_in_db_thread(lambda: None)
    assert stores.status.get("k1")["status"] == "delivered"
    assert all("lost" not in e["payload"] for e in stores.events)


@pytest.mark.asyncio
async def test_a_pane_that_failed_to_start_names_the_sender(stores: Any) -> None:
    _stored_send(stores)
    agent_messaging.register("pa", "commander", "/ws/alpha")
    await _report("k1", False, '{"key":"delivery-failed"}')
    assert stores.events[0]["payload"]["lost"]["sender_pane_id"] == "pa"


@pytest.mark.asyncio
async def test_a_late_loss_does_not_undo_a_delivery(stores: Any) -> None:
    _stored_send(stores)
    await _report("k1", True, "")
    await _report("k1", False, LOST)
    await plan_mcp.run_in_db_thread(lambda: None)
    assert stores.status.get("k1")["status"] == "delivered"

    stores.log.update([{"uid": "a:1", "status": "delivered"}])
    stores.log.update([{"uid": "a:1", "status": "failed", "reason": LOST}])
    assert stores.log.tail()[0]["status"] == "delivered"


@pytest.mark.asyncio
async def test_a_delivery_reported_after_a_failure_wins_and_repeats_add_nothing(stores: Any) -> None:
    agent_messaging.register("pa", "commander", "/ws/alpha")
    plan_mcp._record_message_sent("k1", "alpha/worker", "pa", "do it")
    await _report("k1", False, '{"key":"delivery-failed"}')
    failed = await plan_mcp.cli_check_message("k1", _ctx("pa"))
    assert (failed["status"], failed["reason"]) == ("failed", "delivery-failed")

    for _ in range(3):
        await _report("k1", True, "")
    delivered = await plan_mcp.cli_check_message("k1", _ctx("pa"))
    assert delivered["status"] == "delivered" and not delivered.get("reason")
    await plan_mcp.run_in_db_thread(lambda: None)
    assert (stores.status.get("k1")["status"], stores.status.get("k1")["reason"]) == ("delivered", None)
    assert ["lost" in e["payload"] for e in stores.events] == [True, False, False, False]


# ── Withdrawing ────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_a_send_from_before_a_restart_can_be_withdrawn(stores: Any) -> None:
    _stored_send(stores)
    agent_messaging.register("pa-new", "commander", "/ws/alpha")
    agent_messaging.add_aliases("pa-new", ["pa"], "/ws/alpha")

    result = await plan_mcp.cli_cancel_message("k1", _ctx("pa-new"))

    assert result["ok"] is True and result["status"] == "cancelled"
    assert [e["type"] for e in stores.events] == ["agent_msg.cancel"]
    await plan_mcp.run_in_db_thread(lambda: None)
    assert stores.status.get("k1")["status"] == "cancelled"
    assert stores.log.tail()[0]["status"] == "cancelled", "a restart must not revive it"


@pytest.mark.asyncio
async def test_right_after_a_restart_a_window_may_still_come_back_with_it(
    stores: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stored_send(stores)
    agent_messaging.register("pa", "commander", "/ws/alpha")
    monkeypatch.setattr(plan_mcp, "_resumed_at", time.time())

    result = await plan_mcp.cli_cancel_message("k1", _ctx("pa"))

    assert result["ok"] is False and result["status"] == "queued" and "try again" in result["error"]
    await plan_mcp.run_in_db_thread(lambda: None)
    assert (stores.status.get("k1")["status"], stores.log.tail()[0]["status"]) == ("queued", "queued")

    monkeypatch.setattr(plan_mcp, "_resumed_at", time.time() - 601)
    assert (await plan_mcp.cli_cancel_message("k1", _ctx("pa")))["status"] == "cancelled"


@pytest.mark.asyncio
async def test_a_window_that_already_delivered_it_wins(stores: Any) -> None:
    _stored_send(stores)
    agent_messaging.register("pa", "commander", "/ws/alpha")
    call = asyncio.create_task(plan_mcp.cli_cancel_message("k1", _ctx("pa")))
    for _ in range(200):
        if stores.events:
            break
        await asyncio.sleep(0.001)
    plan_mcp.record_delivery_result("k1", True, "")
    result = await call
    assert result["ok"] is False and result["status"] == "delivered"


@pytest.mark.asyncio
async def test_a_disconnected_target_may_still_hold_it(stores: Any) -> None:
    _stored_send(stores)
    owner = object()
    agent_messaging.register("pa", "commander", "/ws/alpha")
    agent_messaging.register("pw", "worker", "/ws/alpha", owner=owner)
    agent_messaging.drop_owner(owner)
    result = await plan_mcp.cli_cancel_message("k1", _ctx("pa"))
    assert result["ok"] is False and result["status"] == "queued"
    assert stores.status.get("k1")["status"] == "queued"


@pytest.mark.asyncio
@pytest.mark.parametrize("rows", [
    pytest.param([], id="sent to another machine: no row here"),
    pytest.param([_row("a:1", NOW, correlation_id="k1", recipient_workspace="")], id="only the sender's own row"),
    pytest.param([
        _row("a:1", NOW, correlation_id="k1", recipient_workspace=""),
        _row("b:1", NOW, correlation_id="k1", status="delivering"),
    ], id="being typed in"),
])
async def test_what_may_still_be_delivered_is_not_called_withdrawn(stores: Any, rows: list[dict[str, Any]]) -> None:
    stores.status.record_sent("k1", created_at=NOW, target="other-mac/alpha/worker", origin="pa", excerpt="do it")
    if rows:
        stores.log.append(rows)
    before = [(r["uid"], r["status"]) for r in stores.log.tail()]
    agent_messaging.register("pa", "commander", "/ws/alpha")

    result = await plan_mcp.cli_cancel_message("k1", _ctx("pa"))
    await plan_mcp.run_in_db_thread(lambda: None)

    assert result["ok"] is False and result["status"] == "queued" and "may yet" in result["error"]
    assert stores.status.get("k1")["status"] == "queued"
    assert [(r["uid"], r["status"]) for r in stores.log.tail()] == before


@pytest.mark.asyncio
async def test_someone_elses_stored_send_is_refused(stores: Any) -> None:
    _stored_send(stores)
    agent_messaging.register("pb", "other", "/ws/alpha")
    result = await plan_mcp.cli_cancel_message("k1", _ctx("pb"))
    assert result["ok"] is False and stores.events == []


# ── What earlier versions left behind ──────────────────────────────────────
def test_old_stuck_sends_are_ended_once_without_telling_anyone(stores: Any) -> None:
    old, fresh = NOW - 7 * HOUR_MS, NOW - HOUR_MS
    for key, at in (("stuck", old), ("arrived", old), ("fresh", fresh)):
        stores.status.record_sent(key, created_at=at, target="alpha/worker", origin="pa", excerpt="x")
    stores.log.append([
        _row("l:stuck", old, correlation_id="stuck"),
        _row("l:arrived", old, correlation_id="arrived", status="delivered"),
        _row("l:fresh", fresh, correlation_id="fresh"),
    ])

    settle_stranded(stores.db, NOW)

    def seen(key: str) -> tuple[str, str | None]:
        row = stores.status.get(key)
        return row["status"], row["reason"]

    assert seen("stuck") == ("failed", "window-reloaded")
    assert seen("arrived") == ("delivered", None)
    assert seen("fresh") == ("queued", None)
    assert [(r["uid"], r["status"], r["reason"]) for r in stores.log.tail()] == [
        ("l:stuck", "failed", LOST), ("l:arrived", "delivered", None), ("l:fresh", "queued", None),
    ]
    assert stores.events == []

    # Only the first start after the update: later ones leave the reporting to
    # the windows, which tell the sender.
    settle_stranded(stores.db, NOW + 24 * HOUR_MS)
    assert seen("fresh") == ("queued", None)
