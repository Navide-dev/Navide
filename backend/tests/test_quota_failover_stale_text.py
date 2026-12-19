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
          credential_source: str | None = None) -> Any:
    term = h.pane(h.session(), f"t-{pane_id}", "claude", pane_id, pin=runs_on, auth_scope="claude",
                  credential_source=credential_source)
    term.metadata["profile_id"] = runs_on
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
