"""Quota failover 12-21: after a restart, panes fixed to three spent accounts
(071de940, f166ae8f, 1151699e at 100 %) reported their usage-window readings
while the active Default had 79 % left and 33fa8a5d 97 %.

- Each report opened a run of its own; they chained into six
  chained-exhaustion runs, and the first one tried to move the whole pool off
  the usable Default (refused only because its expected current account was
  stale).
- A run for a spent account that is not the active one found no following
  pane to move (the panes there are fixed), and then proposed a switch anyway
  with ``expected_current`` still naming the spent account.
- The run's ``tried`` set carried every account that had run out, so an
  account back from its reset was never a candidate again in that run.
"""
from __future__ import annotations

from typing import Any

import pytest

from agent_team_backend import quota_failover as qf
from tests.claude_legacy_hot import claude_hot  # noqa: F401 — fixture
from tests.test_quota_failover import CLAUDE_SECRET, Harness
from tests.test_quota_failover import h  # noqa: F401 — fixture
from tests.test_quota_failover_stale_text import _pane, _weekly


async def _restart_accounts(h: Harness) -> tuple[str, str, str, str]:
    """Default active at 21 %; 071, f16 and 115 spent; 33f at 3 %."""
    await h.service.set_policy("auto")
    h.vault.slot_secrets[("claude", "__default__")] = CLAUDE_SECRET
    a = h.profile("claude", "Account 071", secret=CLAUDE_SECRET)
    f = h.profile("claude", "Account f16", secret=CLAUDE_SECRET)
    c = h.profile("claude", "Account 115", secret=CLAUDE_SECRET)
    b = h.profile("claude", "Account 33f", secret=CLAUDE_SECRET)
    _weekly(h, "__default__", 21)
    for spent in (a, f, c):
        _weekly(h, spent, 100)
    _weekly(h, b, 3)
    return a, f, c, b


def _spy_begin_switch(h: Harness, monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []
    real = h.service.begin_switch

    async def spy(payload: dict[str, Any], **kw: Any) -> Any:
        calls.append(dict(payload))
        return await real(payload, **kw)

    monkeypatch.setattr(h.service, "begin_switch", spy)
    return calls


@pytest.mark.asyncio
async def test_fixed_panes_on_spent_inactive_accounts_open_no_run(
    h: Harness, monkeypatch: pytest.MonkeyPatch,
) -> None:
    a, f, _c, _b = await _restart_accounts(h)
    calls = _spy_begin_switch(h, monkeypatch)
    _pane(h, "pane-a", a, credential_source="account-dir", requested=a)
    _pane(h, "pane-f", f, credential_source="account-dir", requested=f)
    for pane in ("pane-a", "pane-f"):
        with pytest.raises(qf.FailoverRefused) as refused:
            await h.service.report(h.report_payload("claude", pane, window_kind="weekly", pin_release=True))
        assert refused.value.code == "PANE_FIXED"
        assert refused.value.details["action"] == "release-pin"
    assert h.service.incidents == {}
    assert not any(i.reason == "chained-exhaustion" for i in h.service.incidents.values())
    assert calls == [] and h.vault.switch_calls == []
    assert h.store.list()["defaults"].get("claude") in (None, "__default__")


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["notify", "off"])
async def test_without_the_automatic_policy_a_fixed_pane_still_opens_a_run(h: Harness, mode: str) -> None:
    """Nothing moves a fixed pane under notify / off: the user keeps hearing
    that its account ran out, as before."""
    a, _f, _c, _b = await _restart_accounts(h)
    await h.service.set_policy(mode)
    _pane(h, "pane-a", a, credential_source="account-dir", requested=a)
    incident, created = await h.service.report(
        h.report_payload("claude", "pane-a", window_kind="weekly", pin_release=True))
    assert created and incident.trusted and incident.outgoing_slot_id == a
    assert "pane-a" in incident.panes and h.service.state()["incidents"]
    assert h.vault.switch_calls == []


@pytest.mark.asyncio
async def test_a_fixed_pane_the_window_cannot_release_still_opens_a_run(h: Harness) -> None:
    """An SSH or sign-in pane, or one that cannot be rebuilt, is not moved back
    by the window (no pin_release): its exhaustion is told as before, and the
    run does not switch the pool off the usable active account."""
    a, _f, _c, _b = await _restart_accounts(h)
    _pane(h, "pane-a", a, credential_source="account-dir", requested=a)
    incident, created = await h.service.report(h.report_payload("claude", "pane-a", window_kind="weekly"))
    assert created and incident.trusted and incident.outgoing_slot_id == a
    assert any(i["id"] == incident.id for i in h.service.state()["incidents"] + h.service.state().get("recentIncidents", []))
    assert h.vault.switch_calls == []


@pytest.mark.asyncio
async def test_a_fixed_codex_pane_still_opens_a_run(h: Harness) -> None:
    """The window moves only claude panes back; a codex pane fixed in its own
    account dir is reported as before even if a report claims a release."""
    await h.service.set_policy("auto")
    other = h.profile("codex", "Codex other")
    h.headroom_reading("codex", "__default__", used=20)
    h.exhausted_reading("codex", other)
    term = h.pane(h.session(), "t-cx", "codex", "pane-cx", pin=other, credential_source="account-dir")
    term.metadata["profile_id"] = other
    incident, created = await h.service.report(
        h.report_payload("codex", "pane-cx", pin_release=True))
    assert created and incident.outgoing_slot_id == other
    assert "pane-cx" in incident.panes
    state = h.service.state()
    assert any(i["id"] == incident.id for i in state["incidents"] + state.get("recentIncidents", []))


@pytest.mark.asyncio
async def test_a_fixed_pane_on_the_active_account_still_reports(h: Harness) -> None:
    """The guard is for a fixed pane on an account the pool already left; a
    pane fixed on the active account running out is the pool running out."""
    await _restart_accounts(h)
    _weekly(h, "__default__", 100)
    _pane(h, "pane-d", "__default__", credential_source="account-dir")
    incident, created = await h.service.report(h.report_payload("claude", "pane-d", window_kind="weekly"))
    assert created and incident.trusted and incident.outgoing_slot_id == "__default__"


@pytest.mark.asyncio
async def test_no_pane_to_move_does_not_switch_the_pool(
    h: Harness, monkeypatch: pytest.MonkeyPatch,
) -> None:
    a, _f, _c, _b = await _restart_accounts(h)
    calls = _spy_begin_switch(h, monkeypatch)

    async def nothing_moved(incident: qf.Incident, target: str) -> bool:
        return False

    monkeypatch.setattr(h.service, "_move_to_current", nothing_moved)
    _pane(h, "pane-a", a, requested=a)
    incident, _ = await h.service.report(h.report_payload("claude", "pane-a", window_kind="weekly"))
    assert calls == [] and h.vault.switch_calls == []
    assert not incident.open and incident.reason == "current-usable"
    assert incident.transaction_ids == []


@pytest.mark.asyncio
@pytest.mark.usefixtures("claude_hot")
async def test_a_chained_run_keeps_spent_accounts_apart_from_tried_candidates(h: Harness) -> None:
    """``exhausted`` lists the accounts that ran out, ``tried`` only the
    candidates switched to; an account back from its reset (here the Default)
    is a candidate again in the same run."""
    from tests.test_quota_failover import _claude_two_accounts

    await h.service.set_policy("auto")
    b = await _claude_two_accounts(h)
    s = h.session()
    h.pane(s, "t1", "claude", "pane-1", pin="__default__", auth_scope="claude")
    h.exhausted_reading("claude", "__default__")
    h.headroom_reading("claude", b)
    first, _ = await h.service.report(h.report_payload("claude", "pane-1"))
    assert first.tried == {b} and first.exhausted == {"__default__"}
    h.clock.advance(qf.AUTO_MIN_GAP_S + 60)
    h.headroom_reading("claude", "__default__")
    h.pane(s, "t2", "claude", "pane-2", pin=b, auth_scope="claude")
    h.exhausted_reading("claude", b)
    chained, _ = await h.service.report(h.report_payload("claude", "pane-2"))
    assert chained.reason == "chained-exhaustion" and chained.auto_allowed is False
    assert chained.exhausted == {"__default__", b} and chained.tried == {b}
    assert chained.to_dict()["exhausted"] == sorted({"__default__", b})
    rows = {r["slotId"]: r for r in await h.service.candidates("claude")}
    assert rows["__default__"]["excluded"] is None
