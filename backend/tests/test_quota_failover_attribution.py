"""Quota failover on 12-04: the active claude account ran out and nothing switched.

Live panes (on the vendor's active login) carried spawn-time pins naming other
accounts, some deleted. The first report was filed under one of those, its
automatic attempt was refused as STALE_STATE before any transaction existed,
and every correct report after it chained onto that stopped run with no
automatic attempt of its own. The usage poll had read 100 % for hours but
never opens an incident by itself.
"""
from __future__ import annotations

import asyncio
from typing import Any

import pytest

from agent_team_backend import quota_failover as qf
from tests.test_quota_failover import CLAUDE_SECRET, Harness, snap, window
from tests.test_quota_failover import h  # noqa: F401 — fixture

MENU_TEXT = (
    "You've hit your weekly limit · resets Dec 5 at 9pm (Asia/Taipei) "
    "What do you want to do? ❯ 1. Stop and wait for limit to reset "
    "2. Wait here, then continue automatically at Dec 5 at 9pm 3. Switch to usage credits "
    "Enter to confirm · Esc to cancel"
)


def _weekly(h: Harness, slot: str, used: float, resets_in: float, *, fetched_ago: float = 0.0) -> dict[str, Any]:
    at = h.clock.now() - fetched_ago
    s = snap("claude", [window("weekly", used, resets_in, now=at)], fetched_at=at)
    s["absentWindows"] = ["session"]
    h.usage.account_snapshots.setdefault("claude", {})[slot] = s
    return s


async def _accounts(h: Harness) -> tuple[str, str]:
    """Account 12 active and spent; Account 10 last read days ago."""
    await h.service.set_policy("auto")
    h.vault.slot_secrets[("claude", "__default__")] = CLAUDE_SECRET
    acct12 = h.profile("claude", "Account 12", secret=CLAUDE_SECRET)
    acct10 = h.profile("claude", "Account 10", secret=CLAUDE_SECRET)
    h.store.set_default("claude", acct12)
    _weekly(h, acct12, 100, 40 * 3600)
    _weekly(h, "__default__", 100, 40 * 3600)
    _weekly(h, acct10, 99, -12 * 3600, fetched_ago=3 * 86400)
    return acct12, acct10


def _pane(h: Harness, pane_id: str, *, pin: str, runs_on: str | None) -> None:
    """A claude pane whose process runs on ``runs_on`` (its terminal's
    recorded account) while its bookkeeping pin says ``pin``."""
    term = h.pane(h.session(), f"t-{pane_id}", "claude", pane_id, pin=pin, auth_scope="claude")
    if runs_on is not None:
        term.metadata["profile_id"] = runs_on


async def _drain() -> None:
    for _ in range(50):
        await asyncio.sleep(0)
    # A poll-opened report hops to a worker thread (vault_to_thread) to plan
    # its switch, which no number of loop ticks waits for: on a loaded runner
    # the incident was still "detected" when the test looked. Wait for the
    # report tasks the poll spawned to finish, bounded.
    loop = asyncio.get_running_loop()
    deadline = loop.time() + 10.0
    me = asyncio.current_task()
    while loop.time() < deadline and any(
        not t.done() and t is not me and getattr(t.get_coro(), "__qualname__", "").endswith(".report")
        for t in asyncio.all_tasks()
    ):
        await asyncio.sleep(0.01)


@pytest.mark.asyncio
async def test_a_live_pane_pinned_to_another_account_reports_the_active_one(h: Harness) -> None:
    acct12, acct10 = await _accounts(h)
    # Pinned to Account 10 in the history; the process runs on Account 12.
    _pane(h, "pane-1", pin=acct10, runs_on=acct12)
    incident, created = await h.service.report(h.report_payload(
        "claude", "pane-1", source="cli-text", window_kind=None, resets_at=None, text=MENU_TEXT))
    assert created and incident.trusted
    assert incident.outgoing_slot_id == acct12 and incident.attribution == "terminal"
    tx = h.service.transactions[incident.transaction_ids[0]]
    assert tx.automatic and tx.from_slot_id == acct12 and tx.to_slot_id == acct10


@pytest.mark.asyncio
async def test_a_pin_to_a_deleted_account_is_never_read_for_a_live_pane(h: Harness) -> None:
    acct12, acct10 = await _accounts(h)
    _pane(h, "pane-1", pin="66f9109d", runs_on=acct12)
    incident, _ = await h.service.report(h.report_payload("claude", "pane-1", window_kind="weekly", resets_at=None))
    assert incident.outgoing_slot_id == acct12 and incident.transaction_ids


@pytest.mark.asyncio
async def test_a_pane_with_no_recorded_account_keeps_the_history(h: Harness) -> None:
    acct12, acct10 = await _accounts(h)
    _pane(h, "pane-1", pin=acct10, runs_on=None)
    incident, _ = await h.service.report(h.report_payload(
        "claude", "pane-1", source="cli-text", window_kind=None, resets_at=None, text=MENU_TEXT))
    assert incident.outgoing_slot_id == acct10 and incident.attribution == "pane-history"


@pytest.mark.asyncio
async def test_a_closed_terminal_keeps_the_history(h: Harness) -> None:
    acct12, acct10 = await _accounts(h)
    _pane(h, "pane-1", pin=acct10, runs_on=acct12)
    for owner in h.owners.values():
        for term in owner.terminals.registry.values():
            term.closed = True
    incident, _ = await h.service.report(h.report_payload(
        "claude", "pane-1", source="cli-text", window_kind=None, resets_at=None, text=MENU_TEXT))
    assert incident.outgoing_slot_id == acct10 and incident.attribution == "pane-history"


@pytest.mark.asyncio
async def test_a_run_refused_before_any_switch_does_not_swallow_the_active_accounts_exhaustion(h: Harness) -> None:
    acct12, acct10 = await _accounts(h)
    _pane(h, "pane-1", pin=acct12, runs_on=acct12)
    # A run stopped before it proposed anything, filed under another account.
    stale = qf.Incident(agent_key="claude", auth_scope="claude", outgoing_slot_id=acct10, epoch=0,
                        now=h.clock.now(), trusted=True, attribution="pane-history",
                        resets_at=None, window_kind=None, auto_allowed=True)
    stale.state, stale.reason = "notify-stopped", "stale_state"
    h.service.incidents[stale.id] = stale
    incident, created = await h.service.report(h.report_payload("claude", "pane-1", window_kind="weekly", resets_at=None))
    assert created and incident.id != stale.id and incident.auto_allowed
    assert not stale.open and stale.reason == "superseded"
    assert h.service.transactions[incident.transaction_ids[0]].to_slot_id == acct10


@pytest.mark.asyncio
async def test_the_usage_poll_opens_an_incident_for_the_spent_active_account(h: Harness) -> None:
    acct12, acct10 = await _accounts(h)
    reading = h.usage.account_snapshots["claude"][acct12]
    h.service.observe_usage("claude", acct12, reading)
    await _drain()
    opened = [i for i in h.service.incidents.values() if i.open]
    assert len(opened) == 1
    incident = opened[0]
    assert incident.trusted and incident.attribution == "usage-poll" and incident.outgoing_slot_id == acct12
    assert incident.transaction_ids, (incident.state, incident.reason)
    assert h.service.transactions[incident.transaction_ids[0]].to_slot_id == acct10


@pytest.mark.asyncio
async def test_the_poll_opens_one_incident_per_spent_window(h: Harness) -> None:
    acct12, _ = await _accounts(h)
    reading = h.usage.account_snapshots["claude"][acct12]
    h.service.observe_usage("claude", acct12, reading)
    await _drain()
    first = next(i for i in h.service.incidents.values() if i.open)
    h.service._close_incident(first, "notify-stopped", "test", h.clock.now())
    h.clock.t += 300
    h.service.observe_usage("claude", acct12, _weekly(h, acct12, 100, 40 * 3600 - 300))
    await _drain()
    # Same window (same reset): no second run.
    assert not [i for i in h.service.incidents.values() if i.open]


@pytest.mark.asyncio
async def test_after_a_switch_the_poll_waits_for_the_new_accounts_own_reading(h: Harness) -> None:
    acct12, acct10 = await _accounts(h)
    old_reading = h.usage.account_snapshots["claude"][acct12]
    h.store.set_default("claude", acct10)
    h.clock.t += 1
    await h.service.on_manual_switch("claude", acct10)
    # A reading taken before the switch is not the new account's.
    stale = _weekly(h, acct10, 100, 86400, fetched_ago=5)
    h.service.observe_usage("claude", acct10, stale)
    # And a spent reading of the account switched away from is not the active one.
    h.service.observe_usage("claude", acct12, old_reading)
    await _drain()
    assert not [i for i in h.service.incidents.values() if i.open and i.attribution == "usage-poll"]
    h.clock.t += 60
    h.service.observe_usage("claude", acct10, _weekly(h, acct10, 100, 86400))
    await _drain()
    assert [i for i in h.service.incidents.values() if i.open and i.outgoing_slot_id == acct10]


@pytest.mark.asyncio
async def test_the_poll_never_opens_under_the_off_policy(h: Harness) -> None:
    acct12, _ = await _accounts(h)
    await h.service.set_policy("off")
    h.service.observe_usage("claude", acct12, h.usage.account_snapshots["claude"][acct12])
    await _drain()
    assert not h.service.incidents


@pytest.mark.asyncio
async def test_no_account_to_switch_to_is_announced_at_once(h: Harness) -> None:
    acct12, acct10 = await _accounts(h)
    _weekly(h, acct10, 100, 86400)
    events: list[dict[str, Any]] = []

    async def listener(event: dict[str, Any]) -> None:
        events.append(event)

    remove = qf.add_stuck_listener(listener)
    try:
        _pane(h, "pane-1", pin=acct12, runs_on=acct12)
        incident, _ = await h.service.report(h.report_payload("claude", "pane-1", window_kind="weekly", resets_at=None))
        await _drain()
    finally:
        remove()
    assert incident.state == "notify-stopped" and incident.reason == "no-candidate"
    assert incident.transaction_ids == [] and h.vault.switch_calls == []
    assert [e["reason"] for e in events] == ["no-candidate"] and events[0]["paneIds"] == ["pane-1"]
    assert [e["payload"]["reason"] for e in h.events_of("quota_failover.stuck")] == ["no-candidate"]


@pytest.mark.asyncio
async def test_limit_menu_to_restart_on_the_new_account(h: Harness) -> None:
    """The pane's limit menu → incident → prepare → ready → restart switch
    that resumes the same conversation (the window then continues it)."""
    acct12, acct10 = await _accounts(h)
    s = h.session()
    term = h.pane(s, "t1", "claude", "pane-1", pin=acct10, auth_scope="claude")
    term.metadata["profile_id"] = acct12
    incident, _ = await h.service.report(h.report_payload(
        "claude", "pane-1", source="cli-text", window_kind=None, resets_at=None, text=MENU_TEXT))
    tx = h.service.transactions[incident.transaction_ids[0]]
    assert tx.switch_mode == "restart" and tx.restart_strategy == "resume"
    prepare = [m for m in s.websocket.sent if m["type"] == "quota_failover.prepare"]
    assert [p["paneId"] for p in prepare[0]["payload"]["panes"]] == ["pane-1"]
    await h.service.ack({"transaction_id": tx.id, "pane_id": "pane-1", "ready": True,
                         "idle": "turn-boundary", "resume": {"resumable": True, "session_id": "sess-1"}})
    assert tx.state == "committed" and h.store.list()["defaults"]["claude"] == acct10
    commit = h.events_of("quota_failover.commit")[-1]["payload"]
    assert commit["restartStrategy"] == "resume" and commit["fromSlotId"] == acct12
    assert commit["toSlotId"] == acct10 and [p["paneId"] for p in commit["panes"]] == ["pane-1"]


@pytest.mark.asyncio
async def test_the_poll_supersedes_a_run_that_stopped_before_any_switch(h: Harness) -> None:
    acct12, acct10 = await _accounts(h)
    stale = qf.Incident(agent_key="claude", auth_scope="claude", outgoing_slot_id=acct10, epoch=0,
                        now=h.clock.now(), trusted=True, attribution="pane-history",
                        resets_at=None, window_kind=None, auto_allowed=True)
    stale.state, stale.reason = "notify-stopped", "stale_state"
    h.service.incidents[stale.id] = stale
    h.service.observe_usage("claude", acct12, h.usage.account_snapshots["claude"][acct12])
    await _drain()
    assert not stale.open and stale.reason == "superseded"
    fresh = next(i for i in h.service.incidents.values() if i.open)
    assert fresh.outgoing_slot_id == acct12 and fresh.transaction_ids


@pytest.mark.asyncio
async def test_the_poll_leaves_a_run_that_is_switching_alone(h: Harness) -> None:
    acct12, acct10 = await _accounts(h)
    _pane(h, "pane-1", pin=acct12, runs_on=acct12)
    incident, _ = await h.service.report(h.report_payload("claude", "pane-1", window_kind="weekly", resets_at=None))
    assert incident.transaction_ids
    h.service.observe_usage("claude", acct12, h.usage.account_snapshots["claude"][acct12])
    await _drain()
    assert [i.id for i in h.service.incidents.values() if i.open] == [incident.id]


@pytest.mark.asyncio
async def test_under_the_notify_policy_the_poll_announces_but_never_switches(h: Harness) -> None:
    acct12, _ = await _accounts(h)
    await h.service.set_policy("notify")
    h.service.observe_usage("claude", acct12, h.usage.account_snapshots["claude"][acct12])
    await _drain()
    incident = next(i for i in h.service.incidents.values() if i.open)
    assert incident.state == "detected" and incident.transaction_ids == [] and h.vault.switch_calls == []
