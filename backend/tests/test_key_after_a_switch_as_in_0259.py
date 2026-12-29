"""Where automatic switching uses a claude API key and 0.2.59 did not is not
decided by the user yet: until it is, the key is used only where 0.2.59 used it.
The panes still go to a login that has quota, which costs nothing.

0.2.59 (3fcfcdaa6, quota_failover.py): a run on an account that an earlier run
had switched to stopped (2064-2082), for as long as that earlier run was kept
(24 h, 1636); a pane a takeover left behind was moved only by the new run that
opens once the stopped one had expired (4186-4208); a stopped run did not go on
by itself when the switch spacing had passed; a pane on the limit menu stayed.
After the user made the key the active account, the report of a pane still on a
login moved those that follow the active account there (2150-2154), and the
window itself put back the ones fixed to that login (accountFollowPanes.ts
160-168); no run opened by itself, and one that stopped did not go on."""

from __future__ import annotations

import asyncio

import pytest

from agent_team_backend import api_key_accounts as ak
from agent_team_backend import quota_failover, ws_handlers
from tests.test_automatic_switch_and_api_keys import (  # noqa: F401
    _Accounts,
    _left_on_a_after_the_user_took_the_key,
    _open_on_a,
    _open_to_automatic_switching,
    _switch_is_over,
    accounts,
)


def test_it_is_off_until_the_user_decides() -> None:
    assert ak.KEY_USED_PAST_0259 is False


@pytest.fixture(params=[False, True], ids=["as in 0.2.59", "decided"])
def past_0259(accounts: _Accounts, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> bool:  # noqa: F811
    monkeypatch.setattr(ak, "KEY_USED_PAST_0259", request.param)
    return request.param


@pytest.fixture
def as_in_0259(accounts: _Accounts, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setattr(ak, "KEY_USED_PAST_0259", False)


async def _switched_to_b(accounts: _Accounts) -> quota_failover.Incident:  # noqa: F811
    await _open_to_automatic_switching(accounts)
    accounts.h.headroom_reading("claude", accounts.b)
    await accounts.run_out()
    assert accounts.active == "B"
    return accounts.incident


async def _b_runs_out_too(accounts: _Accounts) -> quota_failover.Incident:  # noqa: F811
    for slot in (accounts.a, accounts.b):
        accounts.h.exhausted_reading("claude", slot)
    accounts.incident, created = await accounts.h.service.report(accounts.h.report_payload(
        "claude", "", workspace_path="", idempotency_key="b"), _slot_id=accounts.b)
    assert created
    return accounts.incident


async def test_the_account_switched_to_runs_out_as_well(accounts: _Accounts, past_0259: bool) -> None:  # noqa: F811
    await _switched_to_b(accounts)
    accounts.h.clock.advance(quota_failover.AUTO_MIN_GAP_S + 60)

    run = await _b_runs_out_too(accounts)
    await asyncio.sleep(0.01)

    assert (accounts.active, accounts.new_panes) == ("B", "key" if past_0259 else "")
    assert run.reason == ("api-key-takeover" if past_0259 else "no-candidate")
    told = [e["payload"]["reason"] for e in accounts.h.events_of("quota_failover.stuck")]
    assert told == ([] if past_0259 else ["no-candidate"])


async def test_a_day_after_the_switch_the_key_is_used_as_in_0259(
    accounts: _Accounts, as_in_0259: None,  # noqa: F811
) -> None:
    first, service = await _switched_to_b(accounts), accounts.h.service
    service._close_incident(first, "ready", "quota-confirmed", accounts.h.clock.now())
    accounts.h.clock.advance(quota_failover.RECENT_RETENTION_S + 60)
    service.state()  # any window that asks: what is older than a day is forgotten

    await _b_runs_out_too(accounts)

    assert (accounts.active, accounts.new_panes) == ("B", "key")


async def _p2_stays_at_the_takeover(accounts: _Accounts) -> None:  # noqa: F811
    await _open_to_automatic_switching(accounts)
    for slot in (accounts.a, accounts.b):
        accounts.h.exhausted_reading("claude", slot, resets_in=9 * 3600)
    moved, _stays = _open_on_a(accounts, "p1"), _open_on_a(accounts, "p2")
    assert await accounts.run_out() == "api-key-takeover"
    assert accounts.moved == [(accounts.key, ["p1", "p2"], True)]
    moved.closed = True
    accounts.incident.resets_at = None  # so that the run lasts its six hours
    accounts.h.clock.advance(quota_failover.AUTO_MIN_GAP_S)
    await accounts.look_again()


async def test_a_pane_the_takeover_left_behind_stays_and_is_told_about_once(
    accounts: _Accounts, as_in_0259: None,  # noqa: F811
) -> None:
    await _p2_stays_at_the_takeover(accounts)
    await accounts.look_again()
    assert len(accounts.moved) == 1

    stuck = f"stuck:{accounts.incident.id}"
    for wait in (quota_failover.STUCK_REMIND_S, quota_failover.STUCK_REMIND_EVERY_S):
        accounts.h.clock.advance(wait)
        accounts.h.service._disarm_timer(stuck)
        await accounts.h.service.tick(stuck)
        await asyncio.sleep(0.01)
    assert [e["payload"]["reason"] for e in accounts.h.events_of("quota_failover.stuck")] == ["no-candidate"]
    assert len(accounts.moved) == 1


async def test_a_pane_the_takeover_left_behind_still_goes_to_a_login_with_quota(
    accounts: _Accounts, as_in_0259: None,  # noqa: F811
) -> None:
    await _p2_stays_at_the_takeover(accounts)
    accounts.h.headroom_reading("claude", accounts.b)

    await accounts.look_again()

    tx = accounts.h.service.transactions[accounts.incident.transaction_ids[-1]]
    assert (tx.to_slot_id, list(tx.panes)) == (accounts.b, ["p2"])
    assert len(accounts.moved) == 1


async def test_a_pane_left_behind_goes_to_the_key_once_the_stopped_run_expired(
    accounts: _Accounts, as_in_0259: None,  # noqa: F811
) -> None:
    await _p2_stays_at_the_takeover(accounts)
    service, stuck = accounts.h.service, f"stuck:{accounts.incident.id}"
    accounts.h.clock.advance(quota_failover.STUCK_EXPIRE_S)
    service._disarm_timer(stuck)
    await service.tick(stuck)
    assert not accounts.incident.open and len(accounts.moved) == 1

    for slot in (accounts.a, accounts.b):
        accounts.h.exhausted_reading("claude", slot, resets_in=2 * 3600)
    service.observe_usage("claude", accounts.a, accounts.h.usage.account_snapshots["claude"][accounts.a])
    for _ in range(50):
        await asyncio.sleep(0.01)

    assert accounts.moved[1:] == [(accounts.key, ["p2"], True)]


async def test_no_key_when_a_run_goes_on_after_the_switch_spacing(accounts: _Accounts, past_0259: bool) -> None:  # noqa: F811
    await _open_to_automatic_switching(accounts)
    accounts.h.exhausted_reading("claude", accounts.b)
    service = accounts.h.service
    budget = service._budget_retry_after
    service._budget_retry_after = lambda *_a: 60.0  # type: ignore[method-assign]
    assert await accounts.run_out() == "auto_budget_exhausted"
    service._budget_retry_after = budget  # type: ignore[method-assign]

    gap = f"gap:{accounts.incident.id}"
    service._disarm_timer(gap)
    await service.tick(gap)

    assert accounts.new_panes == ("key" if past_0259 else "")


async def test_the_windows_are_told_whether_a_pane_on_the_limit_menu_moves(
    accounts: _Accounts, past_0259: bool,  # noqa: F811
) -> None:
    await _open_to_automatic_switching(accounts)
    accounts.h.exhausted_reading("claude", accounts.b)

    await accounts.run_out()

    assert [e["payload"]["offLimitMenu"] for e in accounts.h.events_of(ak.TAKEOVER_EVENT)] == [past_0259]


# ── After the user made the key the active account ───────────────────────────


async def _user_takes_the_key(accounts: _Accounts) -> None:  # noqa: F811
    accounts.store.set_default("claude", accounts.key)
    await accounts.h.service.on_manual_switch("claude", accounts.key)


async def _p1_runs_out(accounts: _Accounts, slot: str, idem: str = "p1") -> bool:  # noqa: F811
    accounts.incident, created = await accounts.h.service.report(
        accounts.h.report_payload("claude", "p1", idempotency_key=idem), _slot_id=slot)
    return created


async def _p1_stays_until_a_login_has_quota(accounts: _Accounts, login: str) -> None:  # noqa: F811
    accounts.h.clock.advance(quota_failover.AUTO_MIN_GAP_S)
    await accounts.look_again()
    assert (accounts.moved, accounts.incident.reason) == ([], "no-candidate")

    accounts.h.headroom_reading("claude", login)
    await accounts.look_again()
    assert accounts.moved == [(login, ["p1"], False)]
    assert accounts.active == "key"


async def test_a_pane_on_an_account_switched_to_does_not_follow_to_the_users_key(
    accounts: _Accounts, as_in_0259: None,  # noqa: F811
) -> None:
    await _switched_to_b(accounts)
    accounts.h.clock.advance(quota_failover.AUTO_MIN_GAP_S + 60)
    await _user_takes_the_key(accounts)
    term = accounts.h.pane(accounts.h.session(), "t1", "claude", "p1", pin=accounts.b,
                           auth_scope="claude", credential_source="vault")
    term.metadata.update(profile_id=accounts.b, requested_profile_id="")
    for slot in (accounts.a, accounts.b):
        accounts.h.exhausted_reading("claude", slot)

    assert await _p1_runs_out(accounts, accounts.b)

    await _p1_stays_until_a_login_has_quota(accounts, accounts.a)


@pytest.mark.parametrize("look_first", [False, True])
async def test_a_pane_that_ran_out_within_the_spacing_does_not_follow_to_the_users_key(
    accounts: _Accounts, as_in_0259: None, look_first: bool,  # noqa: F811
) -> None:
    await _open_to_automatic_switching(accounts)
    accounts.h.exhausted_reading("claude", accounts.b)
    await _user_takes_the_key(accounts)
    _open_on_a(accounts, "p1")
    service = accounts.h.service
    budget = service._budget_retry_after
    service._budget_retry_after = lambda *_a: 60.0  # type: ignore[method-assign]
    assert await _p1_runs_out(accounts, accounts.a)
    service._budget_retry_after = budget  # type: ignore[method-assign]
    assert accounts.incident.reason == "auto_budget_exhausted"
    if look_first:
        await accounts.look_again()
        assert accounts.moved == []
    gap = f"gap:{accounts.incident.id}"
    service._disarm_timer(gap)
    await service.tick(gap)

    await _p1_stays_until_a_login_has_quota(accounts, accounts.b)


async def test_a_pane_that_ran_out_does_follow_to_the_users_key_as_in_0259(
    accounts: _Accounts, as_in_0259: None,  # noqa: F811
) -> None:
    await _open_to_automatic_switching(accounts)
    accounts.h.exhausted_reading("claude", accounts.b)
    await _user_takes_the_key(accounts)
    _open_on_a(accounts, "p1")

    assert await _p1_runs_out(accounts, accounts.a)

    assert accounts.moved == [(accounts.key, ["p1"], True)]


async def test_the_end_of_the_users_switch_moves_no_pane_to_the_key(
    accounts: _Accounts, as_in_0259: None,  # noqa: F811
) -> None:
    await _left_on_a_after_the_user_took_the_key(accounts)
    await _switch_is_over(accounts)
    assert (accounts.moved, accounts.incident.reason) == ([], "no-candidate")

    await _p1_stays_until_a_login_has_quota(accounts, accounts.b)


async def test_a_pane_that_runs_out_after_the_users_switch_follows_as_in_0259(
    accounts: _Accounts, as_in_0259: None,  # noqa: F811
) -> None:
    await _left_on_a_after_the_user_took_the_key(accounts)
    await _switch_is_over(accounts)
    assert accounts.moved == []

    assert not await _p1_runs_out(accounts, accounts.a, "said after the switch")
    await accounts.look_again()

    assert accounts.moved == [(accounts.key, ["p1"], True)]


async def test_a_fixed_pane_goes_to_the_users_key_alone(accounts: _Accounts, as_in_0259: None) -> None:  # noqa: F811
    """0.2.59 put it there, so it is not kept back with the one that follows."""
    await _left_on_a_after_the_user_took_the_key(accounts)
    fixed = _fixed_on_a(accounts)

    await _switch_is_over(accounts)
    assert accounts.moved == [(accounts.key, ["p2"], True)]
    assert accounts.incident.open and accounts.incident.reason == "no-candidate"

    fixed.closed = True  # the window reopened it on the key
    accounts.h.clock.advance(quota_failover.AUTO_MIN_GAP_S)
    await accounts.look_again()
    assert len(accounts.moved) == 1
    accounts.h.headroom_reading("claude", accounts.b)
    await accounts.look_again()
    assert accounts.moved[1:] == [(accounts.b, ["p1"], False)]


def _fixed_on_a(accounts: _Accounts):  # noqa: ANN202, F811
    term = accounts.h.pane(accounts.h.session(), "t2", "claude", "p2", pin=accounts.a,
                           auth_scope="claude", credential_source="account-dir")
    term.metadata.update(profile_id=accounts.a, requested_profile_id=accounts.a)
    return term


async def _p2_reads_a_as_out(accounts: _Accounts) -> bool:  # noqa: F811
    """0.2.59 refused this report (PANE_FIXED); the window moved p2 alone."""
    accounts.incident, created = await accounts.h.service.report(
        accounts.h.report_payload("claude", "p2", idempotency_key="p2 reads it"), _slot_id=accounts.a)
    return created


async def test_the_reading_of_a_fixed_pane_takes_no_other_pane_to_the_users_key(
    accounts: _Accounts, as_in_0259: None,  # noqa: F811
) -> None:
    """The other one goes there once it runs out itself, as in 0.2.59."""
    await _open_to_automatic_switching(accounts)
    accounts.h.exhausted_reading("claude", accounts.b)
    await _user_takes_the_key(accounts)
    _open_on_a(accounts, "p1")
    fixed = _fixed_on_a(accounts)

    assert await _p2_reads_a_as_out(accounts)
    assert accounts.moved == [(accounts.key, ["p2"], True)]
    fixed.closed = True
    accounts.h.clock.advance(quota_failover.AUTO_MIN_GAP_S)
    await accounts.look_again()
    assert len(accounts.moved) == 1

    assert not await _p1_runs_out(accounts, accounts.a)
    await accounts.look_again()
    assert accounts.moved[1:] == [(accounts.key, ["p1"], True)]


async def test_nor_does_it_after_the_end_of_the_users_switch(
    accounts: _Accounts, as_in_0259: None,  # noqa: F811
) -> None:
    await _left_on_a_after_the_user_took_the_key(accounts)
    _fixed_on_a(accounts)
    await _switch_is_over(accounts)
    accounts.h.clock.advance(quota_failover.AUTO_MIN_GAP_S)

    assert not await _p2_reads_a_as_out(accounts)
    await accounts.look_again()

    assert [panes for _slot, panes, _paid in accounts.moved] == [["p2"], ["p2"]], "its window had kept it"


# ── A run that would have waited for the spacing or for the accounts ─────────


async def _goes_to_b_only(accounts: _Accounts) -> None:  # noqa: F811
    """B turns out to be out: no key. With quota, B."""
    accounts.h.exhausted_reading("claude", accounts.b)
    await accounts.look_again()
    assert (accounts.active, accounts.new_panes, accounts.moved) == ("A", "", [])

    accounts.h.headroom_reading("claude", accounts.b)
    await accounts.look_again()
    assert (accounts.active, accounts.new_panes) == ("B", "")


async def test_no_key_for_a_run_that_was_unsure_of_a_login_within_the_spacing(
    accounts: _Accounts, as_in_0259: None, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    signing_in = [("term", None)]
    monkeypatch.setattr(ws_handlers, "_running_login_terminals",
                        lambda agent_key, slot: signing_in if slot == accounts.b else [])
    await _open_to_automatic_switching(accounts)
    with monkeypatch.context() as patch:
        patch.setattr(accounts.h.service, "_budget_retry_after", lambda *_a: 60.0)
        assert await accounts.run_out() == "no-candidate"
    signing_in.clear()

    await _goes_to_b_only(accounts)


async def test_no_key_for_a_run_whose_new_readings_came_after_the_spacing(
    accounts: _Accounts, as_in_0259: None, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    h = accounts.h
    monkeypatch.setattr(h.usage, "request_refresh", lambda *_a, **_k: None)
    monkeypatch.setattr(h.usage, "enabled", True, raising=False)
    await _open_to_automatic_switching(accounts)
    h.headroom_reading("claude", accounts.b, fetched_at=h.clock.now() - 60)
    h.service._note_ran_out("claude", accounts.b, h.clock.now(), h.clock.now() + 7200, None)
    with monkeypatch.context() as patch:
        patch.setattr(h.service, "_budget_retry_after", lambda *_a: 60.0)
        await accounts.run_out()
    reread = f"reread:{accounts.incident.id}"
    timer = h.service._timers[reread]
    assert round(timer.when() - asyncio.get_running_loop().time(), -1) == quota_failover.REREAD_WAIT_S

    h.clock.advance(quota_failover.REREAD_WAIT_S)
    h.exhausted_reading("claude", accounts.b)
    h.service._disarm_timer(reread)
    await h.service.tick(reread)
    assert (accounts.active, accounts.new_panes, accounts.moved) == ("A", "", [])

    h.headroom_reading("claude", accounts.b)
    h.service.observe_usage("claude", accounts.b, h.usage.account_snapshots["claude"][accounts.b])
    for _ in range(50):
        await asyncio.sleep(0.01)
    assert (accounts.active, accounts.new_panes) == ("B", "")


async def test_no_key_for_a_run_that_could_not_read_the_accounts_at_first(
    accounts: _Accounts, as_in_0259: None, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    await _open_to_automatic_switching(accounts)

    async def broken(agent_key: str) -> list[dict]:
        raise RuntimeError("keychain")

    with monkeypatch.context() as patch:
        patch.setattr(accounts.h.service, "candidates", broken)
        assert await accounts.run_out() == "no-candidate"

    await _goes_to_b_only(accounts)


# ── A switch that did not come about ─────────────────────────────────────────


async def test_no_key_when_the_next_account_ran_out_before_the_switch(
    accounts: _Accounts, past_0259: bool, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    monkeypatch.setattr(quota_failover, "SLOT_REREAD_S", 0.0)
    await _open_to_automatic_switching(accounts)
    accounts.h.headroom_reading("claude", accounts.b)
    commit = accounts.h.service._commit_once

    async def b_runs_out(tx, incident) -> None:
        accounts.h.exhausted_reading("claude", accounts.b)
        await commit(tx, incident)

    monkeypatch.setattr(accounts.h.service, "_commit_once", b_runs_out)
    await accounts.run_out()

    assert (accounts.active, accounts.new_panes) == ("A", "key" if past_0259 else "")
    assert accounts.incident.reason == ("api-key-takeover" if past_0259 else "no-candidate")


async def test_no_key_when_a_switch_nobody_answered_is_tried_again(
    accounts: _Accounts, past_0259: bool, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    monkeypatch.setattr(quota_failover, "SLOT_REREAD_S", 0.0)
    service = accounts.h.service
    monkeypatch.setattr(service, "_may_defer", lambda *_a: False)  # no pane may stay behind
    await _open_to_automatic_switching(accounts)
    accounts.h.headroom_reading("claude", accounts.b)
    _open_on_a(accounts, "p1")
    await accounts.run_out()
    [tx_id] = accounts.incident.transaction_ids
    await service.tick(tx_id)
    assert accounts.incident.reason == "prepare-timeout"

    accounts.h.exhausted_reading("claude", accounts.b)
    accounts.h.clock.advance(quota_failover.PREPARE_AGAIN_S)
    service._disarm_timer(f"again:{tx_id}")
    await service.tick(f"again:{tx_id}")

    assert (accounts.active, accounts.new_panes) == ("A", "key" if past_0259 else "")
