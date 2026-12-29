"""Automatic switching made an API key the account for new panes because every
login was out. Once the active login reads quota again that choice goes: the
accounts page no longer says new panes use the key, and an agent can open
panes again. A key the user chose for new panes stays.

The real failover service, accounts file and credential vault in a temporary
home, with made-up logins and made-up keys. No CLI runs."""

from __future__ import annotations

import asyncio

import pytest

from agent_team_backend import api_key_accounts as ak
from agent_team_backend import quota_failover, ws_handlers
from agent_team_backend.mcp_server.open_agent_account import Resolved, _key_gate
from tests.test_automatic_switch_and_api_keys import (  # noqa: F401
    FAKE_KEY,
    _Accounts,
    _left_on_a_after_the_user_took_the_key,
    _open_on_a,
    _open_to_automatic_switching,
    _start,
    _switch_is_over,
    accounts,
)


@pytest.fixture
def told(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Why the windows were sent the accounts again."""
    reasons: list[str] = []

    async def record(reason: str, **_more: object) -> None:
        reasons.append(reason)

    monkeypatch.setattr(ws_handlers, "_broadcast_profiles_changed", record)
    return reasons


async def _every_login_runs_out(accounts: _Accounts) -> None:  # noqa: F811
    await _open_to_automatic_switching(accounts)
    accounts.h.exhausted_reading("claude", accounts.b)
    assert await accounts.run_out() == "api-key-takeover"
    assert accounts.new_panes == "key"


async def _reads(accounts: _Accounts, slot: str, *, quota: bool) -> None:  # noqa: F811
    """The usage poll reads ``slot``."""
    accounts.h.clock.advance(quota_failover.AUTO_MIN_GAP_S)
    (accounts.h.headroom_reading if quota else accounts.h.exhausted_reading)("claude", slot)
    accounts.h.service.observe_usage("claude", slot, accounts.h.usage.account_snapshots["claude"][slot])
    await asyncio.sleep(0)


async def test_the_key_a_takeover_chose_goes_when_the_login_is_back(
    accounts: _Accounts, told: list[str],  # noqa: F811
) -> None:
    await _every_login_runs_out(accounts)
    told.clear()

    await _reads(accounts, accounts.a, quota=True)

    assert accounts.new_panes == ""
    assert not accounts.store.pane_default_is_automatic("claude")
    assert told == ["quota-back"], "every window's accounts page is told"


async def test_the_key_the_user_chose_for_new_panes_stays(accounts: _Accounts, told: list[str]) -> None:  # noqa: F811
    accounts.store.set_pane_default("claude", accounts.key)
    await _every_login_runs_out(accounts)
    told.clear()

    await _reads(accounts, accounts.a, quota=True)

    assert accounts.new_panes == "key"
    assert told == []


async def test_a_takeover_key_the_user_then_chose_stays(accounts: _Accounts, told: list[str]) -> None:  # noqa: F811
    await _every_login_runs_out(accounts)
    accounts.store.set_pane_default("claude", accounts.key)

    await _reads(accounts, accounts.a, quota=True)

    assert accounts.new_panes == "key"


async def test_an_agent_may_open_a_pane_again(accounts: _Accounts, told: list[str]) -> None:  # noqa: F811
    await _every_login_runs_out(accounts)
    refused = _key_gate("claude", Resolved("live"))
    assert isinstance(refused, dict) and refused["error_code"] == "agents-not-allowed"

    await _reads(accounts, accounts.a, quota=True)

    assert isinstance(_key_gate("claude", Resolved("live")), Resolved)


@pytest.mark.parametrize("which", ["a login that is still out", "another login"])
async def test_the_key_stays_while_the_active_login_is_out(
    accounts: _Accounts, told: list[str], which: str,  # noqa: F811
) -> None:
    """Without it a new pane would open on the spent login and stop there: the
    login that has quota is found only while a key stands in for the spent one."""
    await _every_login_runs_out(accounts)

    if which == "another login":
        await _reads(accounts, accounts.b, quota=True)
        assert await _start(accounts) == {accounts.b}
    else:
        await _reads(accounts, accounts.a, quota=False)
        assert await _start(accounts) == {accounts.key}
    assert accounts.new_panes == "key"


async def test_the_key_stays_while_the_cli_says_the_login_ran_out(
    accounts: _Accounts, told: list[str], monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    """The CLI's own word goes before a reading that is behind it."""
    await _every_login_runs_out(accounts)
    monkeypatch.setattr(accounts.h.service, "_own_word", lambda agent_key, slot_id: (accounts.h.clock.now(), None))

    await _reads(accounts, accounts.a, quota=True)

    assert accounts.new_panes == "key"


async def test_the_next_time_every_login_runs_out_the_key_takes_over_again(
    accounts: _Accounts, told: list[str],  # noqa: F811
) -> None:
    _open_on_a(accounts, "p1")
    await _every_login_runs_out(accounts)
    await _reads(accounts, accounts.a, quota=True)
    assert not accounts.incident.open and accounts.new_panes == ""

    accounts.h.clock.advance(quota_failover.AUTO_MIN_GAP_S)
    accounts.h.exhausted_reading("claude", accounts.a)
    accounts.h.exhausted_reading("claude", accounts.b)
    assert await accounts.run_out() == "api-key-takeover"

    assert accounts.moved == [(accounts.key, ["p1"], True)] * 2
    assert accounts.new_panes == "key" and accounts.store.pane_default_is_automatic("claude")
    assert await _start(accounts) == {accounts.key}


async def test_a_run_still_open_keeps_saying_it_went_to_the_key(accounts: _Accounts, told: list[str]) -> None:  # noqa: F811
    await _every_login_runs_out(accounts)
    accounts.incident.early = True  # a run the reading alone does not close

    await _reads(accounts, accounts.a, quota=True)
    assert accounts.incident.open and accounts.new_panes == ""
    await accounts.look_again()

    assert accounts.incident.reason == "api-key-takeover"


@pytest.mark.parametrize(("automatic", "left", "reasons"), [(True, "", ["pane-default"]), (False, "login", [])])
async def test_a_login_goes_too_when_automatic_switching_chose_it(
    accounts: _Accounts, told: list[str], automatic: bool, left: str, reasons: list[str],  # noqa: F811
) -> None:
    """Not told as "quota-back": no pane went to a key, which that is about."""
    accounts.store.set_pane_default("claude", accounts.b, automatic=automatic)

    await _reads(accounts, accounts.a, quota=True)

    assert accounts.new_panes == left
    assert told == reasons


@pytest.mark.parametrize("users", [True, False])
async def test_the_windows_are_told_whether_the_user_had_chosen_the_key(
    accounts: _Accounts, told: list[str], users: bool,  # noqa: F811
) -> None:
    """New panes stay on a key the user chose, so "until the quota is back"
    would be wrong for it."""
    if users:
        accounts.store.set_pane_default("claude", accounts.key)
    await _every_login_runs_out(accounts)

    [event] = accounts.h.events_of(ak.TAKEOVER_EVENT)
    assert event["payload"]["usersChoice"] is users


async def test_another_key_the_user_had_chosen_is_not_the_one_that_took_over(
    accounts: _Accounts, told: list[str],  # noqa: F811
) -> None:
    other = str(ak.create("claude", "other", FAKE_KEY[:-1] + "B")["id"])
    accounts.store.set_pane_default("claude", other)
    await _every_login_runs_out(accounts)

    [event] = accounts.h.events_of(ak.TAKEOVER_EVENT)
    assert event["payload"]["profileId"] == accounts.key and event["payload"]["usersChoice"] is False


async def test_a_key_the_user_made_the_active_account_stays_and_a_login_takes_it_off(
    accounts: _Accounts, told: list[str],  # noqa: F811
) -> None:
    """What the notice says of a pane that follows to such a key: ``follow``
    marks it, new panes keep using the key once the quota is back, and choosing
    a login in the account list is the way back."""
    await _left_on_a_after_the_user_took_the_key(accounts, fixed=True)
    await _switch_is_over(accounts)
    [event] = accounts.h.events_of(ak.TAKEOVER_EVENT)
    assert (event["payload"]["profileId"], event["payload"]["paid"], event["payload"]["follow"]) == (
        accounts.key, True, True)

    await _reads(accounts, accounts.a, quota=True)
    assert ws_handlers._claude_spawn_slot("") == (accounts.key, False)

    class _Session:
        sent: list[dict] = []

        async def send_json(self, message: dict) -> None:
            self.sent.append(message)

    session = _Session()
    await ws_handlers.cli_profiles_set_default(
        session, "1", "cli_profiles.set_default", {"agent_key": "claude", "profile_id": accounts.a, "force": True})
    assert session.sent[-1].get("ok") is not False, session.sent
    assert ws_handlers._claude_spawn_slot("") == (accounts.a, False)
