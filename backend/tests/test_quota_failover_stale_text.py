"""Quota failover 12-14 .. 12-17: automatic switching stopped on "no-candidate"
while accounts in the user's order had 85-90 % weekly headroom.

- 12-14 18:25:50 a manual switch onto 1151699e; 2 s later its panes, resumed
  onto it, repainted the previous account's limit message and the failover
  opened a trusted incident for 1151699e (at 46 %). The repaint grace only
  applied to a report that would chain onto an earlier run, and a manual
  switch leaves nothing to chain onto.
- 12-14 11:29:50 a pane rebuilt onto 33fa8a5d minutes after the automatic
  switch repainted the old limit message and stamped 33fa8a5d's weekly cycle
  exhausted (source cli) at 3-16 %.
- 12-17 09:58 an incident for 071de940, which panes the switch had not
  restarted still ran on, while the active 1151699e had 90 % left: the active
  account is never a candidate, so the run stopped and the panes stayed.
"""
from __future__ import annotations

import time
from typing import Any

import pytest

from agent_team_backend import app
from agent_team_backend import quota_failover as qf
from tests.test_quota_failover import CLAUDE_SECRET, FakeWebSocket, Harness, iso, snap, window
from tests.test_quota_failover import h  # noqa: F401 — fixture

LIMIT_TEXT = "You've hit your weekly limit · resets Dec 18 at 12pm (Asia/Taipei)"


def _weekly(h: Harness, slot: str, used: float, *, fetched_ago: float = 0.0, resets_in: float = 4 * 86400) -> dict:
    at = h.clock.now() - fetched_ago
    reading = snap("claude", [window("session", min(used, 99), 3600, now=at), window("weekly", used, resets_in, now=at)],
                   fetched_at=at)
    h.usage.account_snapshots.setdefault("claude", {})[slot] = reading
    return reading


async def _three_accounts(h: Harness) -> tuple[str, str, str]:
    """071de940 (spent), 33fa8a5d and 1151699e with headroom; 071de940 active."""
    await h.service.set_policy("auto")
    h.vault.slot_secrets[("claude", "__default__")] = CLAUDE_SECRET
    a = h.profile("claude", "Account 071", secret=CLAUDE_SECRET)
    b = h.profile("claude", "Account 33f", secret=CLAUDE_SECRET)
    c = h.profile("claude", "Account 115", secret=CLAUDE_SECRET)
    h.store.set_default("claude", a)
    _weekly(h, "__default__", 100)
    _weekly(h, a, 100)
    _weekly(h, b, 15)
    _weekly(h, c, 46)
    return a, b, c


def _pane(h: Harness, pane_id: str, runs_on: str, *, started_ago: float | None = None,
          credential_source: str | None = None, requested: str = "") -> Any:
    """``requested``: the account the window asked for at spawn ("" — none,
    the pane follows the active account)."""
    term = h.pane(h.session(), f"t-{pane_id}", "claude", pane_id, pin=runs_on, auth_scope="claude",
                  credential_source=credential_source)
    term.metadata["profile_id"] = runs_on
    term.metadata["requested_profile_id"] = requested
    if started_ago is not None:
        term.started_monotonic = time.monotonic() - started_ago
    return term


async def _manual_switch(h: Harness, to: str) -> None:
    h.store.set_default("claude", to)
    await h.service.on_manual_switch("claude", to)


async def _ws_call(msg_type: str, **payload: Any) -> dict[str, Any]:
    session = app.Session(FakeWebSocket())  # type: ignore[arg-type]
    await app.handle_message(session, {"id": "m1", "type": msg_type, "payload": payload})
    return session.websocket.sent[-1]["payload"]  # type: ignore[attr-defined]


@pytest.fixture(autouse=True)
def _main_windows(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    async def record(event: dict[str, Any]) -> None:
        h.events.append(event)

    monkeypatch.setattr(app, "broadcast_main_windows", record)


def _stamped(h: Harness, slot: str) -> bool:
    return any(c["exhausted_at"] for c in h.ledger.cycles("claude", slot, now=h.clock.now()))


# ── fix 1: limit text right after a switch ────────────────────────────────────

@pytest.mark.asyncio
async def test_limit_text_right_after_a_manual_switch_is_a_repaint(h: Harness) -> None:
    """12-14 18:25:50: 2 s after the manual switch onto 1151699e (46 %)."""
    a, b, c = await _three_accounts(h)
    await _manual_switch(h, c)
    h.clock.advance(2)
    _pane(h, "pane-1", c)
    incident, _ = await h.service.report(h.report_payload(
        "claude", "pane-1", source="cli-text", text=LIMIT_TEXT, window_kind=None))
    assert incident.trusted is False and incident.reason == "cli-text-switch-grace"
    assert not incident.open and incident.outgoing_slot_id == c
    assert not _stamped(h, c)
    assert h.vault.switch_calls == []


@pytest.mark.asyncio
async def test_limit_text_right_after_a_switch_with_no_reading_yet_is_a_repaint(h: Harness) -> None:
    """The new account has not been read yet: the poll reads it next and opens
    the run itself if it really is spent."""
    a, b, c = await _three_accounts(h)
    h.usage.account_snapshots["claude"].pop(c)
    await _manual_switch(h, c)
    h.clock.advance(20)
    _pane(h, "pane-1", c)
    incident, _ = await h.service.report(h.report_payload(
        "claude", "pane-1", source="cli-text", text=LIMIT_TEXT, window_kind=None))
    assert incident.trusted is False and incident.reason == "cli-text-switch-grace"


@pytest.mark.asyncio
async def test_limit_text_after_the_grace_or_on_a_spent_account_is_still_believed(h: Harness) -> None:
    a, b, c = await _three_accounts(h)
    await _manual_switch(h, c)
    h.clock.advance(2)
    _pane(h, "pane-1", c)
    _weekly(h, c, 100)
    spent, _ = await h.service.report(h.report_payload(
        "claude", "pane-1", source="cli-text", text=LIMIT_TEXT, window_kind=None, idempotency_key="r1"))
    assert spent.trusted and spent.outgoing_slot_id == c
    h.service._close_incident(spent, "notify-stopped", "test", h.clock.now())
    _weekly(h, c, 46, fetched_ago=600)
    h.clock.advance(qf.CLI_TEXT_REPAINT_GRACE_S)
    late, _ = await h.service.report(h.report_payload(
        "claude", "pane-1", source="cli-text", text=LIMIT_TEXT, window_kind=None, idempotency_key="r2"))
    assert late.trusted and late.outgoing_slot_id == c


@pytest.mark.asyncio
async def test_limit_text_from_a_pane_that_just_started_is_a_repaint(h: Harness) -> None:
    """12-14 11:29:50: minutes after the automatic switch, a pane rebuilt onto
    the new account repainted the old limit message as it resumed."""
    a, b, c = await _three_accounts(h)
    _pane(h, "pane-0", a)
    first, _ = await h.service.report(h.report_payload("claude", "pane-0", window_kind="weekly"))
    assert first.transaction_ids
    h.store.set_default("claude", b)  # the commit's own bookkeeping, as after a swap
    h.service._last_switch_at["claude"] = h.clock.now()
    h.clock.advance(400)
    _weekly(h, b, 15, fetched_ago=900)
    h.usage.account_snapshots["claude"][b]["stale"] = True
    _pane(h, "pane-1", b, started_ago=10)
    incident, _ = await h.service.report(h.report_payload(
        "claude", "pane-1", source="cli-text", text=LIMIT_TEXT, window_kind=None, idempotency_key="r:repaint"))
    assert incident.trusted is False and incident.reason == "cli-text-pane-repaint"
    assert not _stamped(h, b)
    # The same pane past the grace is believed again.
    h.clock.advance(qf.CLI_TEXT_REPAINT_GRACE_S)
    _pane(h, "pane-1", b, started_ago=10 + qf.CLI_TEXT_REPAINT_GRACE_S)
    later, _ = await h.service.report(h.report_payload(
        "claude", "pane-1", source="cli-text", text=LIMIT_TEXT, window_kind=None, idempotency_key="r:later"))
    assert later.trusted


@pytest.mark.asyncio
async def test_repaints_do_not_push_the_real_runs_out_of_the_recent_list(h: Harness) -> None:
    """12-26 04:29: 15 of the 20 recent runs were panes a manual switch had
    just restarted, each showing the old account's message again."""
    a, b, c = await _three_accounts(h)
    real = qf.Incident(agent_key="claude", auth_scope="claude", outgoing_slot_id=a, epoch=0, now=h.clock.now(),
                       trusted=True, attribution="test", resets_at=None, window_kind=None, auto_allowed=True)
    h.service.incidents[real.id] = real
    h.service._close_incident(real, "notify-stopped", "test", h.clock.now())
    await _manual_switch(h, c)
    h.clock.advance(2)
    for i in range(qf.RECENT_MAX + 5):
        _pane(h, f"pane-{i}", c)
        incident, _ = await h.service.report(h.report_payload(
            "claude", f"pane-{i}", source="cli-text", text=LIMIT_TEXT, window_kind=None, idempotency_key=f"r{i}"))
        assert incident.reason == "cli-text-switch-grace"
    assert [i["id"] for i in h.service.state()["recentIncidents"]] == [real.id]


# ── fix 2: the ledger stamp ───────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_the_ledger_is_not_stamped_by_a_repaint_after_a_manual_switch(h: Harness) -> None:
    a, b, c = await _three_accounts(h)
    reading = _weekly(h, c, 46)
    h.ledger.observe("claude", c, reading, now=h.clock.now())
    weekly_reset = next(w["resetsAt"] for w in reading["windows"] if w["kind"] == "weekly")
    await _manual_switch(h, c)
    h.clock.advance(2)
    _pane(h, "pane-1", c)
    payload = {"agent_key": "claude", "pane_id": "pane-1", "at": iso(h.clock.now()),
               "resets_at": weekly_reset, "reset_precision": "minute"}
    assert (await _ws_call("tokens.quota_exhausted", **payload))["updated"] == []
    assert not _stamped(h, c)
    # Past the grace the same message is the account's own.
    h.clock.advance(qf.CLI_TEXT_REPAINT_GRACE_S)
    payload["at"] = iso(h.clock.now())
    assert (await _ws_call("tokens.quota_exhausted", **payload))["updated"] == ["weekly"]


@pytest.mark.asyncio
async def test_the_ledger_is_not_stamped_for_an_account_the_pane_does_not_run_on(h: Harness) -> None:
    """The pane's history pin names one account, its running process another:
    the text speaks for the process (the failover's report stamps that one)."""
    a, b, c = await _three_accounts(h)
    reading = _weekly(h, b, 15)
    h.ledger.observe("claude", b, reading, now=h.clock.now())
    weekly_reset = next(w["resetsAt"] for w in reading["windows"] if w["kind"] == "weekly")
    term = _pane(h, "pane-1", b)
    term.metadata["profile_id"] = a
    h.clock.advance(qf.CLI_TEXT_REPAINT_GRACE_S + 60)
    payload = {"agent_key": "claude", "pane_id": "pane-1", "at": iso(h.clock.now()),
               "resets_at": weekly_reset, "reset_precision": "minute"}
    assert (await _ws_call("tokens.quota_exhausted", **payload))["updated"] == []
    assert not _stamped(h, b)


@pytest.mark.asyncio
async def test_a_newer_successful_reading_overrides_a_wrong_stamp_even_when_parked(h: Harness) -> None:
    """A wrongly stamped open cycle does not veto an account whose own reading
    after the stamp shows quota left — also when that reading is the parked
    slot's cached one (stale, lastSuccessAt)."""
    a, b, c = await _three_accounts(h)
    reading = _weekly(h, b, 15)
    h.ledger.observe("claude", b, reading, now=h.clock.now())
    weekly_reset = next(w["resetsAt"] for w in reading["windows"] if w["kind"] == "weekly")
    stamp_at = h.clock.now() + 10
    h.ledger.mark_exhausted("claude", b, stamp_at, qf._parse_iso(weekly_reset),
                           window_kind="weekly", reset_precision="minute")
    assert _stamped(h, b)
    h.clock.advance(60)
    snapshots = {b: h.usage.account_snapshots["claude"][b]}
    assert h.service._ledger_vetoes("claude", [b], snapshots) == {b}
    later = _weekly(h, b, 16)
    parked = {**later, "stale": True, "refreshStatus": "not-measured", "lastSuccessAt": later["fetchedAt"]}
    h.clock.advance(3600)
    assert h.service._ledger_vetoes("claude", [b], {b: parked}) == set()


# ── fix 3: an incident on an account that is not the active one ──────────────

@pytest.mark.asyncio
async def test_panes_left_on_a_spent_inactive_account_move_to_the_active_one(h: Harness) -> None:
    """12-17 09:58: 071de940 ran out under panes the switch had not restarted,
    while the active 1151699e had 90 % left."""
    a, b, c = await _three_accounts(h)
    _weekly(h, b, 100)
    _weekly(h, c, 10)
    await _manual_switch(h, c)
    h.clock.advance(3600)
    _weekly(h, c, 10)
    _weekly(h, a, 100)
    _pane(h, "pane-1", a)
    _pane(h, "pane-2", a)
    _pane(h, "pane-3", c)
    _pane(h, "pane-4", a, credential_source="account-dir")  # fixed to its account: stays
    incident, _ = await h.service.report(h.report_payload("claude", "pane-1", window_kind="weekly"))
    assert incident.trusted and incident.outgoing_slot_id == a
    assert not incident.open and incident.reason == "folder-login-takeover"
    moves = h.events_of("quota_failover.api_key_takeover")
    assert len(moves) == 1
    move = moves[0]["payload"]
    assert move["profileId"] == c and move["follow"] is True and move["paid"] is False
    assert sorted(move["paneIds"]) == ["pane-1", "pane-2"]
    assert h.vault.switch_calls == [] and h.store.list()["defaults"]["claude"] == c
    assert not h.store.list().get("paneDefaults", {}).get("claude")
    assert h.service.store.recent_automatic_swaps("claude", "claude", since=h.clock.now() - 60) == 1
    # Asked, not moved: the window decides which of them can go.
    [row] = h.service.store.recent_switches(5)
    assert (row["from_slot"], row["to_slot"], row["automatic"], row["state"]) == (a, c, 1, "panes-asked")


@pytest.mark.asyncio
@pytest.mark.parametrize("left_behind", [["pane-1"], ["pane-1", "pane-2"]])
async def test_a_pane_a_switch_left_behind_is_not_moved_a_second_way(h: Harness, left_behind: list[str]) -> None:
    """It runs out on the old account while it waits to follow: the wait moves
    it, once, and the spacing is not spent on it (review of 90dc6c94d)."""
    a, _b, c = await _three_accounts(h)
    await _manual_switch(h, c)
    h.clock.advance(3600)
    _weekly(h, c, 10)
    _weekly(h, a, 100)
    _pane(h, "pane-1", a)
    _pane(h, "pane-2", a)
    tx = qf.Transaction(incident=qf.Incident(
        agent_key="claude", auth_scope="claude", outgoing_slot_id=a, epoch=0, now=h.clock.now(),
        trusted=True, attribution="test", resets_at=None, window_kind=None, auto_allowed=True,
    ), agent_key="claude", auth_scope="claude", from_slot_id=a, to_slot_id=c, automatic=True,
        idempotency_key="seed", switch_mode="restart", restart_strategy="resume", epoch=0, now=h.clock.now())
    tx.state, tx.swapped, tx.closed_at = "committed", True, h.clock.now()
    tx.deferred_panes = {p["paneId"]: dict(p) for p in h.service._affected_terminals("claude") if p["paneId"] in left_behind}
    assert sorted(tx.deferred_panes) == left_behind
    h.service.transactions[tx.id] = tx
    incident, _ = await h.service.report(h.report_payload("claude", "pane-1", window_kind="weekly"))
    moved = [e["payload"]["paneIds"] for e in h.events_of("quota_failover.api_key_takeover")]
    spent = h.service.store.recent_automatic_swaps("claude", "claude", since=h.clock.now() - 60)
    assert not incident.open
    if len(left_behind) == 1:
        assert moved == [["pane-2"]] and spent == 1
    else:
        assert moved == [] and spent == 0 and incident.reason == "current-usable"


@pytest.mark.asyncio
async def test_the_move_to_the_active_account_keeps_the_automatic_spacing(h: Harness) -> None:
    a, b, c = await _three_accounts(h)
    _weekly(h, b, 100)
    await _manual_switch(h, c)
    h.clock.advance(3600)
    _weekly(h, c, 10)
    _weekly(h, a, 100)
    tx = qf.Transaction(incident=qf.Incident(
        agent_key="claude", auth_scope="claude", outgoing_slot_id=b, epoch=0, now=h.clock.now(),
        trusted=True, attribution="test", resets_at=None, window_kind=None, auto_allowed=True,
    ), agent_key="claude", auth_scope="claude", from_slot_id=b, to_slot_id=c, automatic=True,
        idempotency_key="seed", switch_mode="restart", restart_strategy="resume", epoch=0, now=h.clock.now())
    tx.state, tx.swapped, tx.committed_at = "committed", True, h.clock.now() - 60
    h.service.store.record(tx, now=h.clock.now() - 60)
    _pane(h, "pane-1", a)
    incident, _ = await h.service.report(h.report_payload("claude", "pane-1", window_kind="weekly"))
    assert incident.open and incident.reason == "auto_budget_exhausted"
    assert h.events_of("quota_failover.api_key_takeover") == []


@pytest.mark.asyncio
async def test_with_the_active_account_spent_too_the_pool_moves_to_the_next_in_order(h: Harness) -> None:
    a, b, c = await _three_accounts(h)
    await _manual_switch(h, c)
    h.clock.advance(3600)
    _weekly(h, c, 100)
    _weekly(h, a, 100)
    _weekly(h, b, 15)
    _pane(h, "pane-1", a)
    incident, _ = await h.service.report(h.report_payload("claude", "pane-1", window_kind="weekly"))
    assert incident.transaction_ids, (incident.state, incident.reason)
    tx = h.service.transactions[incident.transaction_ids[0]]
    assert tx.from_slot_id == c and tx.to_slot_id == b
    assert h.events_of("quota_failover.api_key_takeover") == []


@pytest.mark.asyncio
async def test_only_panes_that_follow_the_active_account_are_moved(h: Harness) -> None:
    """A pane the window pinned to the spent account (not fixed in its dir,
    not following) would reopen on that account: it is not moved, nor is a
    pane whose spawn request is unknown."""
    a, b, c = await _three_accounts(h)
    _weekly(h, b, 100)
    await _manual_switch(h, c)
    h.clock.advance(3600)
    _weekly(h, c, 10)
    _weekly(h, a, 100)
    _pane(h, "pane-1", a)
    _pane(h, "pane-2", a, requested=a)
    _pane(h, "pane-3", a, requested=c)
    del _pane(h, "pane-4", a).metadata["requested_profile_id"]
    await h.service.report(h.report_payload("claude", "pane-2", window_kind="weekly"))
    move = h.events_of("quota_failover.api_key_takeover")[0]["payload"]
    assert sorted(move["paneIds"]) == ["pane-1", "pane-3"]


@pytest.mark.asyncio
async def test_no_follower_left_records_no_swap_and_spends_no_budget(h: Harness) -> None:
    a, b, c = await _three_accounts(h)
    _weekly(h, b, 100)
    await _manual_switch(h, c)
    h.clock.advance(3600)
    _weekly(h, c, 10)
    _weekly(h, a, 100)
    _pane(h, "pane-1", a, requested=a)
    incident, _ = await h.service.report(h.report_payload("claude", "pane-1", window_kind="weekly"))
    assert h.events_of("quota_failover.api_key_takeover") == []
    assert h.service.store.recent_automatic_swaps("claude", "claude", since=h.clock.now() - 60) == 0
    # The active account has quota: the pool stays (12-21), not "no-candidate".
    assert not incident.open and incident.reason == "current-usable"
    assert h.vault.switch_calls == []


# ── the failover report's own stamp (0.2.59) ──────────────────────────────────

def _structured_turn_end(h: Harness, monkeypatch: pytest.MonkeyPatch, pane_id: str) -> None:
    import re

    monkeypatch.setattr(qf, "quota_text_patterns",
                        lambda key: [re.compile(r"^weekly_limit$")] if key == "claude" else [])
    h.activity[pane_id] = {"event_type": "turn_complete", "text": "", "ts_monotonic": time.monotonic(),
                           "turn_started_monotonic": time.monotonic() - 5, "detail": "weekly_limit"}


@pytest.mark.asyncio
async def test_the_report_stamps_only_past_the_repaint_checks_and_only_when_exact(
    h: Harness, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A structured report is trusted without the cli-text repaint screening,
    so the report's stamp asks cli_text_repaint itself, as
    tokens.quota_exhausted does, and takes only an exact reset time."""
    a, b, c = await _three_accounts(h)
    await h.service.set_policy("notify")
    reading = _weekly(h, c, 46)
    h.ledger.observe("claude", c, reading, now=h.clock.now())
    weekly_reset = next(w["resetsAt"] for w in reading["windows"] if w["kind"] == "weekly")
    await _manual_switch(h, c)
    h.clock.advance(2)
    _pane(h, "pane-1", c)

    async def report(key: str, precision: str) -> qf.Incident:
        _structured_turn_end(h, monkeypatch, "pane-1")
        incident, _ = await h.service.report(h.report_payload(
            "claude", "pane-1", source="structured", window_kind="weekly", resets_at=weekly_reset,
            reset_precision=precision, idempotency_key=key))
        return incident

    # Inside the switch grace: trusted, but the stamp is a repaint's.
    assert (await report("r1", "exact")).trusted
    assert not _stamped(h, c)
    h.clock.advance(qf.CLI_TEXT_REPAINT_GRACE_S)
    # Past it, a reset time read off text is still not exact enough.
    await report("r2", "minute")
    assert not _stamped(h, c)
    await report("r3", "exact")
    assert _stamped(h, c)


@pytest.mark.asyncio
async def test_the_report_does_not_stamp_for_a_pane_that_just_started(
    h: Harness, monkeypatch: pytest.MonkeyPatch,
) -> None:
    a, b, c = await _three_accounts(h)
    await h.service.set_policy("notify")
    reading = _weekly(h, b, 15)
    h.ledger.observe("claude", b, reading, now=h.clock.now())
    weekly_reset = next(w["resetsAt"] for w in reading["windows"] if w["kind"] == "weekly")
    h.clock.advance(qf.CLI_TEXT_REPAINT_GRACE_S + 60)
    _pane(h, "pane-1", b, started_ago=10)
    _structured_turn_end(h, monkeypatch, "pane-1")
    incident, _ = await h.service.report(h.report_payload(
        "claude", "pane-1", source="structured", window_kind="weekly", resets_at=weekly_reset,
        reset_precision="exact"))
    assert incident.trusted
    assert not _stamped(h, b)


# ── 0.2.59: one model's weekly quota ran out ─────────────────────────────────

@pytest.mark.asyncio
async def test_a_spent_model_window_keeps_the_account_and_tells_the_schedule(
        h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    """A pane's "Fable only" weekly limit: the account stays a switch candidate
    (no ledger veto), and a scheduled run that went to the pane hears which
    model ran out and when it resets."""
    from agent_team_backend import scheduler

    a, b, c = await _three_accounts(h)
    _pane(h, "pane-1", b)
    h.clock.advance(qf.CLI_TEXT_REPAINT_GRACE_S + 60)
    told: list[tuple[str, str, str, int]] = []

    async def note_model_quota(pane_id: str, model: str, resets_at: str, at_ms: int) -> list[str]:
        told.append((pane_id, model, resets_at, at_ms))
        return []

    monkeypatch.setattr(scheduler, "get_service", lambda: type("S", (), {"note_model_quota": staticmethod(note_model_quota)})())
    resets = h.clock.now() + 3 * 86400
    payload = {"agent_key": "claude", "pane_id": "pane-1", "at": iso(h.clock.now()),
               "resets_at": iso(resets), "reset_precision": "minute",
               "window_kind": "weekly-model", "model_scope": "Fable only"}
    assert (await _ws_call("tokens.quota_exhausted", **payload))["ok"] is True

    assert h.service._ledger_vetoes("claude", [b], {}) == set()
    [(pane_id, model, reset_iso, at_ms)] = told
    assert (pane_id, model) == ("pane-1", "Fable")
    assert qf._parse_iso(reset_iso) == pytest.approx(resets, abs=1)
    assert at_ms == int(h.clock.now() * 1000)


@pytest.mark.asyncio
async def test_an_account_limit_does_not_tell_the_schedule_a_model(
        h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_team_backend import scheduler

    a, b, c = await _three_accounts(h)
    _pane(h, "pane-1", b)
    h.clock.advance(qf.CLI_TEXT_REPAINT_GRACE_S + 60)
    told: list[Any] = []

    async def note_model_quota(*args: Any) -> list[str]:
        told.append(args)
        return []

    monkeypatch.setattr(scheduler, "get_service", lambda: type("S", (), {"note_model_quota": staticmethod(note_model_quota)})())
    payload = {"agent_key": "claude", "pane_id": "pane-1", "at": iso(h.clock.now()),
               "resets_at": iso(h.clock.now() + 86400), "reset_precision": "minute", "window_kind": "weekly"}
    await _ws_call("tokens.quota_exhausted", **payload)
    assert told == []
