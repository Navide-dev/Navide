"""Every way a claude pane starts, against every state of the other accounts:
after automatic switching chose the API key for new panes, a pane starts on it
only while every login is known to be out.

The whole ``terminal.create`` with the real failover service, accounts file and
credential vault in a temporary home, made-up logins and a made-up key. No CLI
runs. What the windows send is in ``ENTRIES``; the ways that lead to the same
message share a row.

At the end, a guard over the source: every place in the backend and in the
windows that can put a pane on an account is listed, with how it makes sure
that the logins are out, or why it need not. A new place fails until it is.

What the guard does not see: whether the check is asked in time or answered
right (the tests above it do that), an account changed under a method name not
in ``BACKEND_GIVES``, and window code outside App.vue.

Nor, of the calls that reopen a pane (``REOPENS_UNSAID``): a new caller of
a function not named in ``_REOPENS`` is not seen either (those outside a function
share one row per name, of which only the number is compared), nor a pane opened
elsewhere: the AI terminal of a plugin, the debug window, an ACP pane; of
AiCliDock.vue only the reason's name is checked, not that it is given. And a
``spawnPane`` that does not say ``reopenedFrom`` is a new pane to the backend.

Of the places that write a pane's record (``RECORDS_UNMARKED``) not seen: whether
one listed there as a new pane, or as the user's press, still is one."""

from __future__ import annotations

import ast
import os
import re
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_team_backend import api_key_accounts, app, ws_handlers
from agent_team_backend.credential_vault import DEFAULT_SLOT_ID
from agent_team_backend.db import Database
from agent_team_backend.mcp_server import open_agent_account
from agent_team_backend.pane_account_history import UNKNOWN_PROFILE_ID, PaneAccountHistory
from agent_team_backend.tokens_store import TokensStore
from tests.test_app_cli_profiles import (  # noqa: F401 — pytest fixtures
    FakeAttribution,
    _session,
    _stub_agent_cli_probe,
    spawn_stubs,
)
from tests.test_automatic_switch_and_api_keys import (  # noqa: F401 — pytest fixtures
    _Accounts,
    _open_to_automatic_switching,
    accounts,
)
from tests.test_claude_account_dir_spawn import _spawn

ENTRIES = {
    # A new pane by hand; a pipeline, a schedule, a chat or an agent that opens
    # one without naming an account.
    "new pane": {},
    # A pane that follows the login and is put back on it: the user's switch,
    # "make all follow", a reopened app.
    "back on the login": {"profile_id": "", "follow_login": True},
    # The same because the account it was fixed to ran out.
    "its account ran out": {"profile_id": "", "follow_login": True, "spent_account": "A"},
    # A pane fixed to a subscription that is reopened, restored or rebuilt.
    "fixed to a login": {"profile_id": "A"},
}
STATES = ["every login out", "B unreadable", "B signing in", "B has quota", "the quota of A may be back"]


@pytest.fixture(params=STATES)
def state(
    accounts: _Accounts, spawn_stubs: FakeAttribution, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
    request: pytest.FixtureRequest,
) -> Iterator[str]:
    h, b = accounts.h, accounts.b
    if request.param == "the quota of A may be back":
        h.clock.advance(3600)
    h.exhausted_reading("claude", b)
    if request.param == "B has quota":
        h.headroom_reading("claude", b)
    elif request.param == "B signing in":
        del h.usage.account_snapshots["claude"][b]
        monkeypatch.setattr(ws_handlers, "_running_login_terminals",
                            lambda agent_key, slot: [("term", None)] if slot == b else [])
    elif request.param == "B unreadable":
        if os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0):
            pytest.skip("needs a folder the test itself cannot read")
        del h.usage.account_snapshots["claude"][b]
        folder = accounts.vault.account_dir_path(b)
        folder.chmod(0)
        yield request.param
        folder.chmod(0o700)
        return
    yield request.param


@pytest.mark.parametrize("entry", ENTRIES)
async def test_a_pane_starts_on_the_key_only_while_every_login_is_known_to_be_out(
    accounts: _Accounts, state: str, entry: str,  # noqa: F811
) -> None:
    await _open_to_automatic_switching(accounts)
    accounts.store.set_pane_default("claude", accounts.key, automatic=True)
    sent = {name: accounts.a if value == "A" else value for name, value in ENTRIES[entry].items()}

    created = await _spawn(_session(), metadata=sent)

    names = {accounts.a: "A", accounts.b: "B", accounts.key: "key"}
    expected = "A"
    if entry != "fixed to a login":
        expected = {"every login out": "key", "B has quota": "B"}.get(state, "A")
    assert names[created["metadata"]["profile_id"]] == expected


@pytest.mark.parametrize("active", ["A", "key"])
@pytest.mark.parametrize("chosen", [None, "B", "key"])
async def test_the_key_is_looked_at_where_the_pane_starts(
    accounts: _Accounts, spawn_stubs: FakeAttribution, chosen: str | None, active: str,  # noqa: F811
) -> None:
    ids = {"A": accounts.a, "B": accounts.b, "key": accounts.key, None: None}
    accounts.store.set_pane_default("claude", ids[chosen])
    accounts.store.set_default("claude", ids[active])

    started_on = (await _spawn(_session()))["metadata"]["profile_id"]

    refused = open_agent_account.key_refusal("claude")
    assert (refused is not None) == (started_on == accounts.key) == ("key" in (chosen, active))


@pytest.mark.parametrize("pressed", [True, False])
@pytest.mark.parametrize("opened_up", [True, False])
async def test_a_plugins_terminal_nobody_pressed_for_starts_only_on_a_key_open_to_agents(
    accounts: _Accounts, spawn_stubs: FakeAttribution, pressed: bool, opened_up: bool,  # noqa: F811
) -> None:
    accounts.store.set_pane_default("claude", accounts.key)
    if opened_up:
        api_key_accounts.update(accounts.key, {"allowAgents": True})
    extra = {} if pressed else {"pressed_by_user": False}
    session = _session()

    if pressed or opened_up:
        assert (await _spawn(session, **extra))["metadata"]["profile_id"] == accounts.key
        return
    with pytest.raises(AssertionError):
        await _spawn(session, **extra)
    assert session.websocket.sent[-1]["error"]["code"] == "AGENTS_NOT_ALLOWED"
    # On a login it starts as before.
    accounts.store.set_pane_default("claude", None)
    assert (await _spawn(session, **extra))["metadata"]["profile_id"] == accounts.a


@pytest.mark.parametrize("known,lands", [
    ("only the screen of B", "B"),
    ("B, not A", "B"),
    ("both", "key"),
    ("both, and the user turned automatic switching off", "B"),
    ("A has quota", "A"),
])
async def test_a_pane_leaving_its_own_account_does_not_follow_a_key_made_active_meanwhile(
    accounts: _Accounts, spawn_stubs: FakeAttribution, known: str, lands: str,  # noqa: F811
) -> None:
    """The pane was fixed to B, showed that B ran out and waited until it was
    free. Before that the user made the key the active account."""
    h, now = accounts.h, accounts.h.clock.now()
    said = "You've hit your session limit · resets 3pm (Asia/Taipei)"
    await h.service.report(h.report_payload("claude", "p2", source="cli-text", text=said), _slot_id=accounts.b)
    if known != "only the screen of B":
        app._record_pane_activity("p2", "turn_complete", said, detail="api_error", source="log", event_wall=now)
    if known == "B, not A":
        del h.usage.account_snapshots["claude"][accounts.a]
    elif known == "A has quota":
        h.headroom_reading("claude", accounts.a)
    await _open_to_automatic_switching(accounts)
    accounts.store.set_default("claude", accounts.key)
    if known.endswith("off"):
        await h.service.set_policy("notify")

    created = await _spawn(_session(), metadata={
        "profile_id": "", "follow_login": True, "spent_account": accounts.b})

    names = {accounts.a: "A", accounts.b: "B", accounts.key: "key"}
    assert names[created["metadata"]["profile_id"]] == lands


async def test_a_pane_whose_account_was_removed_meanwhile_follows_the_active_one(
    accounts: _Accounts, spawn_stubs: FakeAttribution,  # noqa: F811
) -> None:
    await _open_to_automatic_switching(accounts)
    accounts.store.set_default("claude", accounts.key)
    accounts.store.delete(accounts.b)

    created = await _spawn(_session(), metadata={
        "profile_id": "", "follow_login": True, "spent_account": accounts.b})

    assert created["metadata"]["profile_id"] == accounts.key


def _signed_out(accounts: _Accounts, monkeypatch: pytest.MonkeyPatch, *slots: str) -> None:
    signed_in = accounts.vault.claude_signed_in
    monkeypatch.setattr(accounts.vault, "claude_signed_in", lambda slot: slot not in slots and signed_in(slot))
    monkeypatch.setattr(accounts.vault, "claude_login_unreadable", lambda slot: False)


@pytest.mark.parametrize("active", ["A", "B", "key"])
@pytest.mark.parametrize("opened_up", [False, True])
async def test_a_claude_put_back_after_a_cli_switch_never_starts_on_a_key_it_did_not_run_on(
    accounts: _Accounts, spawn_stubs: FakeAttribution, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
    opened_up: bool, active: str,
) -> None:
    """The CLI it was switched to did not start, or it goes back by itself. Its own login
    is signed out, the user chose the key for new panes, and may have made it the active
    account too, or opened it to automatic switching with every login out. Nobody asked
    for claude on that key: it stays on its account, which asks to be signed in."""
    ids = {"A": accounts.a, "B": accounts.b, "key": accounts.key}
    if opened_up:
        await _open_to_automatic_switching(accounts)
        accounts.h.exhausted_reading("claude", accounts.b)
    accounts.store.set_pane_default("claude", accounts.key, automatic=opened_up)
    accounts.store.set_default("claude", ids[active])
    _signed_out(accounts, monkeypatch, accounts.a)

    created = await _spawn(_session(), metadata={
        "profile_id": accounts.a, "reopened_from": accounts.a, "reopen_reason": "cli-switch-back"})

    # On the account in use when that is a login, as any pane whose own is signed out.
    lands = accounts.b if active == "B" else accounts.a
    assert created["metadata"]["profile_id"] == lands
    assert created["env"]["CLAUDE_CONFIG_DIR"] == str(accounts.vault.account_dir_path(lands))


async def test_a_claude_put_back_after_a_cli_switch_stays_on_the_key_it_ran_on(
    accounts: _Accounts, spawn_stubs: FakeAttribution,  # noqa: F811
) -> None:
    created = await _spawn(_session(), metadata={
        "profile_id": accounts.key, "reopened_from": accounts.key, "reopen_reason": "cli-switch-back"})

    assert created["metadata"]["profile_id"] == accounts.key


async def test_a_claude_put_back_whose_account_is_not_known_starts_on_no_key(
    accounts: _Accounts, spawn_stubs: FakeAttribution,  # noqa: F811
) -> None:
    accounts.store.set_default("claude", accounts.key)

    created = await _spawn(_session(), metadata={
        "profile_id": "", "reopened_from": "", "reopen_reason": "cli-switch-back"})

    assert created["metadata"]["profile_id"] == DEFAULT_SLOT_ID


async def test_a_pane_switched_to_claude_starts_on_the_key_the_user_made_active(
    accounts: _Accounts, spawn_stubs: FakeAttribution,  # noqa: F811
) -> None:
    """Not put back: another CLI's pane, which an agent may move there only when the
    user let agents use that key (pane_cli_switch.closed_key)."""
    accounts.store.set_default("claude", accounts.key)

    created = await _spawn(_session(), metadata={
        "profile_id": "", "reopened_from": "", "reopen_reason": "cli-switch"})

    assert created["metadata"]["profile_id"] == accounts.key


@pytest.mark.parametrize("reason", ["", *sorted(api_key_accounts.REOPEN_REASONS)])
@pytest.mark.parametrize("ran_on", ["A", "B", "key", None])
async def test_no_way_to_reopen_a_pane_puts_it_on_the_key_for_new_panes(
    accounts: _Accounts, spawn_stubs: FakeAttribution, reason: str, ran_on: str | None,  # noqa: F811
) -> None:
    """Every reason the windows can give, one not listed too, after the user switched to B:
    a pane that follows is reopened on B. Only one that ran on the key stays on it."""
    ids = {"A": accounts.a, "B": accounts.b, "key": accounts.key, None: ""}
    accounts.store.set_pane_default("claude", accounts.key)
    accounts.store.set_default("claude", accounts.b)

    created = await _spawn(_session(), metadata={
        "profile_id": "", "reopened_from": ids[ran_on], "reopen_reason": reason})

    assert created["metadata"]["profile_id"] == (accounts.key if ran_on == "key" else accounts.b)


def _only_the_key(accounts: _Accounts) -> None:
    """No claude account but the key, and nobody ever signed in to the built-in one."""
    accounts.store.delete(accounts.a)
    accounts.store.delete(accounts.b)
    accounts.store.set_default("claude", None)
    accounts.store.set_pane_default("claude", accounts.key)
    api_key_accounts.update(accounts.key, {"allowAgents": True})


@pytest.mark.parametrize("read", ["quotas were read", "no quota was ever read"])
@pytest.mark.parametrize("reason", ["", *sorted(api_key_accounts.REOPEN_REASONS)])
@pytest.mark.parametrize("ran_on", ["", DEFAULT_SLOT_ID, "gone"])
async def test_with_no_login_at_all_a_reopened_pane_still_gets_the_key(
    accounts: _Accounts, spawn_stubs: FakeAttribution, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
    ran_on: str, reason: str, read: str,
) -> None:
    """The key is all this user has: kept off it, no old conversation, rebuild, wake or
    restore would work any more. The same for every way to reopen a pane."""
    _only_the_key(accounts)
    if read == "no quota was ever read":
        monkeypatch.setattr(app.quota_ledger, "identities", lambda: set())

    created = await _spawn(_session(), metadata={
        "profile_id": "", "reopened_from": ran_on, "reopen_reason": reason})

    assert created["metadata"]["profile_id"] == accounts.key


@pytest.mark.parametrize("reason", ["", *sorted(api_key_accounts.REOPEN_REASONS)])
async def test_with_no_login_at_all_a_reopened_pane_runs_on_the_key_in_use(
    accounts: _Accounts, spawn_stubs: FakeAttribution, reason: str,  # noqa: F811
) -> None:
    """The same for one who made the key the active account instead."""
    _only_the_key(accounts)
    accounts.store.set_pane_default("claude", None)
    accounts.store.set_default("claude", accounts.key)

    created = await _spawn(_session(), metadata={
        "profile_id": "", "reopened_from": "", "reopen_reason": reason})

    assert created["metadata"]["profile_id"] == accounts.key


@pytest.mark.parametrize("said", ["as it ran", "after it was closed", "outside of Navide"])
@pytest.mark.parametrize("key_is", ["for new panes", "active"])
async def test_with_no_login_at_all_a_pane_used_and_reopened_again_and_again_stays_on_the_key(
    accounts: _Accounts, spawn_stubs: FakeAttribution, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,  # noqa: F811
    key_is: str, said: str,
) -> None:
    """With the real records of what was used and on which account. What no pane can be
    found for (a turn read after its pane closed, a CLI run in another terminal) is filed
    under no known account, which is no trace of a login."""
    _only_the_key(accounts)
    if key_is == "active":
        accounts.store.set_pane_default("claude", None)
        accounts.store.set_default("claude", accounts.key)
    db = Database(tmp_path / "records.db")
    history, used = PaneAccountHistory(db), TokensStore(db=db)
    monkeypatch.setattr(app, "pane_account_history", history)
    monkeypatch.setattr(app, "tokens_store", used)

    ran_on = [(await _spawn(_session()))["metadata"]["profile_id"]]
    filed = set()
    for turn in range(1, 4):
        now = time.time()
        if said != "as it ran":
            history.release("claude-pane", now - 1)
        profile = history.profile_at("" if said == "outside of Navide" else "claude-pane", now)
        filed.add(profile)
        used.record(None, source="cli", vendor="claude", agent_key="claude", input_tokens=turn, profile_id=profile)
        history.release("claude-pane", now)
        ran_on.append((await _spawn(_session(), metadata={
            "profile_id": "", "reopened_from": "", "reopen_reason": "restore"}))["metadata"]["profile_id"])

    assert filed == {accounts.key if said == "as it ran" else UNKNOWN_PROFILE_ID}
    assert ran_on == [accounts.key] * 4


@pytest.mark.parametrize("allowed", [True, False])
@pytest.mark.parametrize("reason", ["", "a way added later", "agent-model-change", *sorted(
    api_key_accounts.AGENTS_ASK - {"agent-model-change"})])
async def test_with_no_login_at_all_what_an_agent_asks_for_gets_only_a_key_open_to_agents(
    accounts: _Accounts, spawn_stubs: FakeAttribution, reason: str, allowed: bool,  # noqa: F811
) -> None:
    """Whether agents may use the key was asked for the account in use, not for this one
    (pane_cli_switch.closed_key)."""
    _only_the_key(accounts)
    api_key_accounts.update(accounts.key, {"allowAgents": allowed})

    created = await _spawn(_session(), metadata={
        "profile_id": "", "reopened_from": "", "reopen_reason": reason})

    assert created["metadata"]["profile_id"] == (accounts.key if allowed else DEFAULT_SLOT_ID)


@pytest.mark.parametrize("login", ["an account that is signed out", "the built-in one, signed in", "the built-in one, once used"])
@pytest.mark.parametrize("reason", ["history-resume", "user-rebuild", "account-switch", "restore", "rescue", "cli-switch-back"])
async def test_with_any_login_a_reopened_pane_does_not_get_the_key(
    accounts: _Accounts, spawn_stubs: FakeAttribution, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
    reason: str, login: str,
) -> None:
    _only_the_key(accounts)
    if login == "an account that is signed out":
        accounts.store.create(agent_key="claude", name="C")
    elif login == "the built-in one, signed in":
        signed_in = accounts.vault.claude_signed_in
        monkeypatch.setattr(accounts.vault, "claude_signed_in", lambda slot: slot == DEFAULT_SLOT_ID or signed_in(slot))
    else:
        monkeypatch.setattr(app.tokens_store, "account_day_rows", lambda: [("claude", DEFAULT_SLOT_ID, "2026-12-01", {})])

    created = await _spawn(_session(), metadata={
        "profile_id": "", "reopened_from": "", "reopen_reason": reason})

    assert created["metadata"]["profile_id"] == DEFAULT_SLOT_ID


async def test_a_new_pane_the_user_opens_starts_on_the_key_they_chose_for_those(
    accounts: _Accounts, spawn_stubs: FakeAttribution,  # noqa: F811
) -> None:
    """What "Use for new panes" is for: this must stay."""
    accounts.store.set_pane_default("claude", accounts.key)
    accounts.store.set_default("claude", accounts.b)

    created = await _spawn(_session())

    assert created["metadata"]["profile_id"] == accounts.key


@pytest.mark.parametrize("caller", ["none", "follows", "on the key"])
async def test_a_new_pane_an_agent_opens_starts_on_that_key_too(
    accounts: _Accounts, spawn_stubs: FakeAttribution, monkeypatch: pytest.MonkeyPatch, caller: str,  # noqa: F811
) -> None:
    """cli_open_agent, from outside or from a pane whose account the new one takes over,
    once the user let agents use the key: this must stay as well."""
    api_key_accounts.update(accounts.key, {"allowAgents": True})
    accounts.store.set_pane_default("claude", accounts.key)
    accounts.store.set_default("claude", accounts.b)
    monkeypatch.setattr(open_agent_account, "_account_dir_of",
                        lambda pane_id: accounts.key if caller == "on the key" else "")

    account = open_agent_account.resolve("claude", "", "" if caller == "none" else "caller", "claude")
    assert isinstance(account, open_agent_account.Resolved)
    created = await _spawn(_session(), metadata={"profile_id": account.pin})

    assert created["metadata"]["profile_id"] == accounts.key


def _open_pane(monkeypatch: pytest.MonkeyPatch, pane_id: str, created: dict) -> None:
    """``pane_id`` runs on what the backend started it with, for whoever asks what it runs on."""
    term = SimpleNamespace(pane_id=pane_id, agent_key="claude", closed=False, metadata=created["metadata"])
    owner = SimpleNamespace(terminals=SimpleNamespace(get=lambda tid: term if tid == pane_id else None))
    monkeypatch.setitem(app._PTY_OWNERS, pane_id, owner)


@pytest.mark.parametrize("still_chosen", [True, False])
async def test_a_pane_an_agent_opens_and_the_ones_it_opens_run_on_a_key_open_to_agents(
    accounts: _Accounts, spawn_stubs: FakeAttribution, monkeypatch: pytest.MonkeyPatch, still_chosen: bool,  # noqa: F811
) -> None:
    """As settings say. The child takes over the account its parent runs on, also once
    the key is no longer the one for new panes."""
    api_key_accounts.update(accounts.key, {"allowAgents": True})
    accounts.store.set_pane_default("claude", accounts.key)
    parent = open_agent_account.resolve("claude", "", "", "")
    assert isinstance(parent, open_agent_account.Resolved)
    opened = await _spawn(_session(), metadata={"profile_id": parent.pin})
    assert opened["metadata"]["profile_id"] == accounts.key
    _open_pane(monkeypatch, "parent", opened)
    if not still_chosen:
        accounts.store.set_pane_default("claude", None)

    child = open_agent_account.resolve("claude", "", "parent", "claude")
    assert isinstance(child, open_agent_account.Resolved) and child.pin == accounts.key
    assert (await _spawn(_session(), metadata={"profile_id": child.pin}))["metadata"]["profile_id"] == accounts.key

    # Closed to agents: none opens on it, nor does a pane that runs on it open one.
    api_key_accounts.update(accounts.key, {"allowAgents": False})
    accounts.store.set_pane_default("claude", accounts.key)
    for caller, agent in (("", ""), ("parent", "claude"), ("parent", "codex")):
        refused = open_agent_account.resolve("claude", "", caller, agent)
        assert isinstance(refused, dict) and refused["error_code"] == "agents-not-allowed"
    named = open_agent_account.resolve("claude", accounts.key, "", "")
    assert isinstance(named, dict) and named["ok"] is False


async def test_a_reopen_that_does_not_say_so_counts_as_the_users_new_pane(
    accounts: _Accounts, spawn_stubs: FakeAttribution, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    """Why switchPaneCli has to say it: this is what it sent for a switch the user
    asked for, when the new CLI did not start."""
    accounts.store.set_pane_default("claude", accounts.key)
    _signed_out(accounts, monkeypatch, accounts.a)

    created = await _spawn(_session(), metadata={"profile_id": accounts.a})

    assert created["metadata"]["profile_id"] == accounts.key


# ── The guard: no place that can open a pane on a key goes unlisted ──────────

USERS_CHOICE = "the user chose that key, or made it the active account: their choice is not questioned"
FOLLOWS = "opens on the active account, which is a key only by the user's choice or by a switch that asked"
NEVER_GIVES = "reads the account, or takes the key away; no pane is opened on it"

#: What puts a pane on an account, or makes an account the one panes open on.
BACKEND_GIVES = {
    "_move_to_current", "set_pane_default", "set_default", "pane_default_slot", "_claude_spawn_slot", "spawn_slot",
    "TAKEOVER_EVENT",
}
#: These ask, in the same function, whether every login is out.
BACKEND_ASKS = {
    # Every login ran out: the key takes the panes over.
    ("api_key_accounts", "take_over"): {"_folder_login_with_quota", "login_signs", "out_for_key"},
    # Panes on a spent login after the user made a key the active account.
    ("api_key_accounts", "move_left_behind"): {"_still_out", "place_left_behind"},
    # One of those that was busy then.
    ("quota_failover", "_follow_deferred"): {"_still_out", "place_left_behind"},
    # A pane that starts while automatic switching has chosen the key.
    ("api_key_accounts", "slot_in_place_of_login"): {
        "known_spent", "_folder_login_with_quota", "surely_ran_out", "login_signs"},
    # Every start of a claude pane, the one that leaves its spent account too. A new
    # codex pane takes the key only by "use for new panes", which the user pressed.
    # Every way a codex pane is opened or reopened: test_codex_key_new_pane.py.
    ("ws_handlers", "_terminal_create_impl"): {
        "pane_default_is_automatic", "slot_in_place_of_login", "slot_off_spent_account"},
    # Panes left on a spent login join the active account, but not a key.
    ("quota_failover", "_try_automatic"): {"_slot_usable", "is_api_key"},
    # An automatic switch of a CLI whose key can be the active account.
    ("quota_failover", "_commit_once"): {"_require_eligible"},
    # An agent makes all panes follow: not onto a key the user did not let agents use.
    ("mcp_server/server", "_follow_all"): {"is_api_key", "agents_may_use"},
}
#: These need not, and why.
BACKEND_NEED_NOT = {
    # Says only whether there is any login to go to.
    ("ws_handlers", "_claude_only_on_keys"): "the key is all the user has; an agent gets it only when it is open to agents",
    ("ws_handlers", "cli_profiles_set_default"): USERS_CHOICE,  # "switch now"; settings; a chat
    ("ws_handlers", "cli_profiles_set_pane_default"): USERS_CHOICE,  # "use for new panes"
    # What is signed in on this machine already is written down as active.
    ("credential_watcher", "_adopt_unregistered_live_account"): USERS_CHOICE,
    ("credential_watcher", "align_default_to_live"): USERS_CHOICE,
    ("credential_watcher", "point_at_profile_holding_live"): USERS_CHOICE,
    ("quota_failover", "reconcile"): "writes down the account a switch, which asked, has already made active",
    ("usage_service", "_dedupe_harvested_login"): "one login stored twice: the copy that stays becomes active",
    ("ws_handlers", "_claude_spawn_slot"): "only _terminal_create_impl gives by it, and asks",
    ("ws_handlers", "_codex_account_for_spawn"): FOLLOWS,
    ("ws_handlers", "_kimi_account_for_spawn"): FOLLOWS,
    ("quota_failover", "_move_to_current"): "its callers are listed, and ask",
    ("quota_failover", "_look_due"): NEVER_GIVES,
    ("quota_failover", "_leave_key"): NEVER_GIVES,
    ("api_key_accounts", "wake_verdict"): NEVER_GIVES,
    ("mcp_server/open_agent_account", "_codex_runs_on"): NEVER_GIVES,
    ("mcp_server/open_agent_account", "_key_gate"): NEVER_GIVES,
    ("ws_handlers", "_profile_pin_for_bookkeeping"): NEVER_GIVES,
    ("ws_handlers", "_account_dir_for_spawn"): "the pane that signs an account in",
}

#: The functions of the main window that open a pane and name an account. One
#: that names none gets its answer from _terminal_create_impl.
WINDOW_NEED_NOT = {
    "onManualSpawn": USERS_CHOICE,
    "onAcpSpawn": USERS_CHOICE,
    "provide(cliAccountDirActionsKey": USERS_CHOICE,  # "continue with", confirmed
    "toggleAccountPin": USERS_CHOICE,
    "fixDescendantsToAccount": USERS_CHOICE,
    "moveFixedAccountPane": USERS_CHOICE,
    "moveAgentPaneAccount": USERS_CHOICE,  # an agent only with a key the user let agents use
    "unfixAgentPaneAccount": "names none, asked by the user from a chat; for follow_all it asks claudeKeyClosedToAgents",
    "switchPaneCli": USERS_CHOICE,
    "createRequestedPane": USERS_CHOICE,  # an agent, as above
    "createStandaloneRequestedPane": USERS_CHOICE,
    "useApiKeyTakeover(backend": "opens on the account the backend named after it asked",
    "moveFollowPanes": "off a spent account it names none and says which ran out; else the user asked",
    "quotaRestartPane": "nobody's press: the login, or the account that was switched to",
    "restartAgentPanes": "names the login for a pane that follows: the account switched to",
    "remedyPane": "after a switch it names the login; else none",
    "resolvePaneAccountMismatch": "back on the account of the conversation, only while that one has quota",
    "rebuildCarrying": "the account its callers, listed here, name",
    "onManualResume": "names none: it says which account the conversation ran on",
    "rebuildPaneClean": "on the login it had; one on a key names none",
    "spawnPane": "sends what its callers, listed here, name",
    "rebuildPaneViaResume": "the account the pane has, or what its callers, listed here, name",
    "spawnRestoredPane": "sends what performRealizeRestoredPane names",
}
#: The ones that move a pane because its account ran out must say which: only
#: then does the backend ask about that one too.
WINDOW_SAYS_SPENT = {
    "releaseExhaustedPin", "moveFollowPanes", "rebuildPaneViaResume", "spawnPane",
    "performRealizeRestoredPane", "spawnRestoredPane",
}
#: Where the main window lets a pane follow the active account, so that the
#: restart after a switch takes it along: onto a key too, once the user makes
#: one active. That restart does not say which account ran out.
WINDOW_FOLLOWS = {
    "releaseExhaustedPin": "until it has moved; leavingSpent lets go of it while a key is active",
    "watch(claudeKeyActive": "follows again once the active account is a login",
    "moveFollowPanes": "right before a reopen that says which account ran out",
    "releaseSpentPinOnRestore": "right before an opening that says which account ran out; not on a key",
    "spawnPane": "the pane already runs on the active account",
    "useApiKeyTakeover(backend": "opens on the account the backend named after it asked",
    "toggleAccountPin": USERS_CHOICE,
    "unpinAllAccountPanes": USERS_CHOICE,
    "fixDescendantsToAccount": "it followed before, and could not be reopened elsewhere",
    "moveAgentPaneAccount": "it followed before, and could not be reopened elsewhere",
    "unfixAgentPaneAccount": "put back on the active account; for follow_all it asks claudeKeyClosedToAgents",
    "followAllAccountPanes": "marks one not opened yet, after _follow_all asked whether agents may use the account",
}


def _backend_places() -> dict[tuple[str, str], set[str]]:
    """(module, function) -> the names it uses, for every function that uses one of ``BACKEND_GIVES``."""
    names: dict[tuple[str, str], set[str]] = {}

    def walk(node: ast.AST, place: tuple[str, str]) -> None:
        for child in ast.iter_child_nodes(node):
            inner = place
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) and not place[1]:
                inner = (place[0], child.name)
            used = child.id if isinstance(child, ast.Name) else child.attr if isinstance(child, ast.Attribute) else ""
            if used and isinstance(getattr(child, "ctx", None), ast.Load):
                names.setdefault(inner, set()).add(used)
            walk(child, inner)

    root = Path(app.__file__).parent
    for file in sorted(root.rglob("*.py")):
        walk(ast.parse(file.read_text(encoding="utf-8")), (file.relative_to(root).with_suffix("").as_posix(), ""))
    return {place: used for place, used in names.items() if used & BACKEND_GIVES}


def test_every_place_in_the_backend_that_can_give_a_pane_the_key_asks_or_is_an_exception() -> None:
    places = _backend_places()

    assert not set(BACKEND_ASKS) & set(BACKEND_NEED_NOT)
    assert set(places) == set(BACKEND_ASKS) | set(BACKEND_NEED_NOT), "list the new place, and make it ask"
    for place, asks in BACKEND_ASKS.items():
        assert asks <= places[place], f"{place} no longer asks whether the logins are out"
    assert all(BACKEND_NEED_NOT.values())


APP_VUE = Path(__file__).resolve().parents[2] / "src/renderer/src/App.vue"
DOCK_VUE = Path(__file__).resolve().parents[2] / "src/renderer/src/platform/plugin-shell/components/AiCliDock.vue"


def _window_parts() -> dict[str, str]:
    """Name -> source, for every declaration and call at the top level of App.vue's script."""
    source = APP_VUE.read_text(encoding="utf-8")
    script = source[source.index("<script setup"):source.index("</script>")]
    parts = {}
    for part in re.split(r"\n(?=(?:async )?function |const |let |[a-zA-Z][\w.]*\()", script):
        head = re.match(r"(?:async )?function (\w+)|(?:const|let) (\w+)|([\w.]+\([^,)]*)", part)
        if head:
            parts[next(name for name in head.groups() if name)] = part
    return parts


def test_every_place_in_the_window_that_names_an_account_for_a_pane_is_listed() -> None:
    parts = _window_parts()
    opens = {name for name, part in parts.items()
             if re.search(r"\b(rebuildPaneViaResume|rebuildCarrying|rebuildTakingDraft|reopenForUser|spawnPane)\(", part) and re.search(r"\bprofileId\b", part)}

    assert opens == set(WINDOW_NEED_NOT), "list the new place, and why it may name a key"
    assert all(WINDOW_NEED_NOT.values())
    for name in WINDOW_SAYS_SPENT:
        assert "spentAccount" in parts[name], f"{name} no longer says which account ran out"


def test_every_place_in_the_window_that_lets_a_pane_follow_is_listed() -> None:
    parts = _window_parts()
    follows = {name for name, part in parts.items() if re.search(r"\baccountFollow(\.add\b|\[)", part)}

    assert follows == set(WINDOW_FOLLOWS), "list the new place, and why the pane may be taken onto a key"
    assert "leavingSpent.set(" in parts["releaseExhaustedPin"]
    for name in ("unfixAgentPaneAccount", "queuePaneFollow"):
        assert "claudeKeyClosedToAgents()" in parts[name], f"{name} no longer asks whether agents may use the key"


#: The functions of the main window that reopen a pane.
_REOPENS = (r"(rebuildPaneViaResume|rebuildCarrying|rebuildTakingDraft|rebuildPaneClean|spawnPane|spawnOn|spawnAcpBack|spawnRestoredPane|"
            r"reopenForUser|moveFollowPanes|rebuildPanesViaResume|onManualResume)")
#: (function, what it calls) -> how many such calls name no reason for the reopen
#: and no press of the user, and why that is right. All others must say either.
REOPENS_UNSAID = {
    ("rebuildPaneViaResume", "rebuildPaneClean"): (2, "hands on what its caller said"),
    ("rebuildCarrying", "rebuildPaneViaResume"): (1, "hands on what its caller said"),
    ("rebuildTakingDraft", "rebuildPaneViaResume"): (1, "hands on what its caller said"),
    ("restartAgentPanes", "rebuildCarrying"): (2, "onLogin says it, and names the login"),
    ("moveAgentPaneAccount", "rebuildCarrying"): (2, "in the options it builds first"),
    ("restoreWorkspacePanes", "spawnRestoredPane"): (1, "spawnRestoredPane says it"),
    ("performRealizeRestoredPane", "spawnRestoredPane"): (1, "spawnRestoredPane says it"),
    ("quotaRestartPane", "rebuildCarrying"): (1, "in the options it is handed: quota-switch, or none for one that goes to the login"),
    ("quotaRestartPane", "rebuildPaneViaResume"): (1, "the same, for another CLI"),
    ("unfixAgentPaneAccount", "rebuildCarrying"): (1, "in the options it is handed: agent-account"),
    ("reconnectSshPane", "rebuildPaneClean"): (1, "a remote pane: no account is chosen for it"),
    ("onAcpSpawn", "spawnPane"): (1, "an ACP pane: not opened through terminal.create"),
    ("preSpawnStage", "spawnPane"): (1, "a new pane of a pipeline: the spread is its CLI and model"),
    ("activateStage", "spawnPane"): (1, "a new pane of a pipeline: the spread is its CLI and model"),
    ("spawnPipelineStage", "spawnPane"): (1, "a new pane of a pipeline: the spread is its CLI and model"),
    # Handed on by name, not called.
    ("", "moveFollowPanes by name"): (1, "the account badge's dialog: picked there"),
    ("", "onManualResume by name"): (1, "the control pane's resume button"),
    # These say it themselves, whoever calls them.
    ("onResumeHistoryAgent", "onManualResume"): (1, "pressed in Agent History"),
    ("onConfirmReconnect", "onManualResume"): (1, "pressed in the reconnect dialog"),
    ("openAgentIdentity", "onManualResume"): (1, "pressed in the agent list"),
    ("rebuildStaleIdlePanes", "rebuildPanesViaResume"): (1, "pressed on the notice"),
    ("runRunGroupCtxAction", "rebuildPanesViaResume"): (1, "pressed in the group's menu"),
    ("", "rebuildPanesViaResume"): (2, "the two buttons in the template"),
    ("", "reopenForUser"): (1, "continue with this account, confirmed"),
    ("toggleAccountPin", "reopenForUser"): (2, "the pane header's pin"),
    ("moveFixedAccountPane", "reopenForUser"): (1, "picked in the pane's account menu"),
    ("offerFollowSwitch", "moveFollowPanes"): (1, "picked in the dialog"),
    ("onQuotaSwitchAccount", "moveFollowPanes"): (1, "picked in the dialog"),
    ("unpinAllAccountPanes", "moveFollowPanes"): (1, "make all follow"),
    ("releaseExhaustedPin", "moveFollowPanes"): (1, "nobody's press: account-move, names the login"),
}


#: (function, call) that only pass on the options they were given, all of them: what
#: those say is asked where they are written, at the calls of ``spawnOn``.
_HANDS_ON = {
    ("switchPaneCli", "spawnPane(spawn)"), ("switchPaneCli", "spawnAcpBack(spawn, acpId)"),
    ("spawnAcpBack", "spawnPane(asAcp)"),
}


def _shared(part: str, said: str) -> str:
    """``said`` with the fields it spreads from a ``const name = {...}`` of the same function."""
    for name in re.findall(r"\.\.\.(\w+),", said):
        literal = re.search(rf"\n  const {name} = (\{{\n.*?\n  \}})\n", part, re.S)
        said += literal[1] if literal else ""
    return said


def _reopens_unsaid(source: str) -> dict[tuple[str, str], int]:
    """The calls of ``source`` that reopen a pane and say neither the user pressed nor
    which way it is, and the places that hand such a function on by name. A
    ``spawnPane`` counts as a new pane only if it plainly is one; else it has to say
    ``reopenedFrom`` too, without which the backend does not look at the reason."""
    source = re.sub(r"(?m)^[ \t]*(//|/?\*).*$|(?<=\s)// .*$", "", source)  # comments
    start, end = source.index("<script setup"), source.index("</script>")
    parts = re.split(r"\n(?=(?:async )?function |const |let |[a-zA-Z][\w.]*\()", source[start:end])
    found: dict[tuple[str, str], int] = {}
    for part in [*parts, source[:start] + source[end:]]:
        head = re.match(r"(?:async )?function (\w+)", part)
        for name in re.findall(rf"(?<!function )(?<!typeof )(?<!const )\b{_REOPENS}\b(?!\()", part):
            place = (head[1] if head else "", f"{name} by name")
            found[place] = found.get(place, 0) + 1
        for call in re.finditer(rf"(?<!function )\b{_REOPENS}\(", part):
            depth, at = 1, call.end()
            while depth and at < len(part):
                depth += (part[at] == "(") - (part[at] == ")")
                at += 1
            if (head[1] if head else "", part[call.start():at]) in _HANDS_ON:
                continue
            said = part[call.end():at]
            if call[1] == "spawnOn":
                said = _shared(part, said)
            reason = re.search(r"\breopenReason: (?!undefined\b)", said)
            if call[1] in ("spawnPane", "spawnOn", "spawnAcpBack"):
                if call[1] == "spawnPane" and not reason and said.startswith("{") and not re.search(
                        r"\b(isResume|resumeSessionId|replacePaneId)\b|\bcommandOverride\b(?!: '')|\.\.\.", said):
                    continue  # a new pane
                says = reason and re.search(r"\breopenedFrom: (?!undefined\b)", said)
            else:
                says = reason or "byUser: true" in said
            if not says:
                place = (head[1] if head else "", call[1])
                found[place] = found.get(place, 0) + 1
    return found


def test_every_call_that_reopens_a_pane_says_the_user_pressed_or_which_way_it_is() -> None:
    """A new one that says neither fails here. In the app it gets no key, but for a
    direct ``spawnPane`` without ``reopenedFrom``: that one is taken for a new pane."""
    source = APP_VUE.read_text(encoding="utf-8")

    assert _reopens_unsaid(source) == {place: count for place, (count, _why) in REOPENS_UNSAID.items()}, (
        "say reopenReason (and list it in REOPEN_REASONS), or byUser: true if the user pressed")
    parts = _window_parts()
    for name in ("restartAgentPanes", "moveAgentPaneAccount", "switchPaneCli", "spawnRestoredPane"):
        assert "reopenReason: '" in parts[name], name
    assert "reopenedFrom: opts.byUser ? undefined : ''" in parts["switchPaneCli"]
    # The two that only hand on: everything, the ACP one with a new command and session.
    assert "acpId === undefined ? spawnPane(spawn) : spawnAcpBack(spawn, acpId)\n" in parts["switchPaneCli"]
    assert set(re.findall(r"^    (?:\.\.\.)?(\w+)", parts["spawnAcpBack"].split("asAcp: SpawnInternal = {")[1].split("\n  }")[0], re.M)) == {
        "opts", "commandOverride", "isResume", "display", "acpSessionId"}
    # The old CLI put back, by itself or when the new one did not start: whoever asked
    # for the switch did not ask for that one (after the shared fields, so these win).
    back = re.findall(r"spawnOn\((.*?), \{\n        \.\.\.common,\n(.*?)\n      \}\)\)", parts["switchPaneCli"], re.S)
    assert [first for first, _ in back] == ["opts.acp ? '' : opts.resume?.acpSession", "cameFrom.acpSession"]
    assert "...(opts.resume ? { reopenedFrom: opts.resume.profileId ?? '', reopenReason: 'cli-switch-back' } : {})," in back[0][1]
    assert "reopenedFrom: snap.profileId ?? '',\n        reopenReason: 'cli-switch-back'," in back[1][1]
    assert api_key_accounts.PUT_BACK == "cli-switch-back"
    assert "reopenedFrom: saved.profile_id ?? ''" in parts["spawnRestoredPane"]
    # An agent's switch is not the user's: else all its panes would open on the key.
    assert "restartAgentPanes(restartKey, { limitedAtSwitch, coalesce: true, byUser: !ev.unattended })" in source


#: The functions that open a new pane and do not say who asked: ``spawnPane`` takes
#: such a pane for an agent's, and opens none on a key agents may not use.
OPENS_FOR_AGENTS = {
    "createRequestedPane": "cli_open_agent's request, and a SPAWN block in an agent's reply",
}


def _opens_unsaid(source: str) -> set[str]:
    """The functions of ``source`` whose ``spawnPane`` opens a new pane and says
    neither that the user asked nor that it is no local pane of an account."""
    found = set()
    for part in re.split(r"\n(?=(?:async )?function |const |let |[a-zA-Z][\w.]*\()", source):
        head = re.match(r"(?:async )?function (\w+)", part)
        for call in re.finditer(r"(?<!function )\b(?:spawnPane|spawnOn|spawnAcpBack)\(", part):
            depth, at = 1, call.end()
            while depth and at < len(part):
                depth += (part[at] == "(") - (part[at] == ")")
                at += 1
            if (head[1] if head else "", part[call.start():at]) in _HANDS_ON:
                continue
            if not re.search(r"\b(userInitiated|askedByUser|replacePaneId|(?:sshR|r)emote)\b|\breopenedFrom: saved\b",
                             part[call.end():at]):
                found.add(head[1] if head else part[:40])
    return found


def test_every_way_to_open_a_pane_says_whether_the_user_asked() -> None:
    source = APP_VUE.read_text(encoding="utf-8")

    found = _opens_unsaid(source)
    # Hands on the fields it built, askedByUser among them.
    assert "askedByUser: true" in _window_parts()["onAcpSpawn"]
    assert found == {*OPENS_FOR_AGENTS, "onAcpSpawn"}, (
        "say userInitiated or askedByUser if the user asked for the pane; an agent's is listed here")
    later = "\nasync function later() {\n  await spawnPane({ agentKey: 'claude', commandOverride: '' })\n}\n"
    assert _opens_unsaid(source + later) - found == {"later"}
    for call in ("spawnOn(undefined, { agentKey: 'claude' })", "spawnAcpBack({ agentKey: 'claude' }, '')", "spawnPane(spawn)"):
        assert _opens_unsaid(f"{source}\nasync function later() {{\n  await {call}\n}}\n") - found == {"later"}
    # The switch says it itself: without it, it is found.
    ways = source.replace("        replacePaneId: paneId,\n      }))", "      }))")
    assert _opens_unsaid(ways) - found == {"switchPaneCli"}
    # And all of them end where that is asked.
    body = _window_parts()["spawnPane"]
    assert body.index("if (opensOnClosedKey(opts)) {") < body.index("crypto.randomUUID()")


@pytest.mark.parametrize("added", [
    "async function later(id) {\n  await rebuildPaneViaResume(id, { automatic: true })\n}\n",
    "watch(x, () => { void rebuildCarrying(id, {}, 'a') })\n",
    "async function later(id) {\n  await rebuildTakingDraft(id, { profileId: 'a' })\n}\n",
    "async function later(id) {\n  await rebuildPaneClean(id)\n}\n",
    "async function later(id) {\n  await spawnPane({ agentKey: 'claude', isResume: true, commandOverride: f(id) })\n}\n",
    "async function later(id) {\n  await spawnPane({ agentKey: 'claude', resumeSessionId: id })\n}\n",
    "async function later(opts) {\n  await spawnPane(opts)\n}\n",
    "async function later(ids) {\n  await runBatch(ids, rebuildPaneViaResume)\n}\n",
    "useBadge({ move: moveFollowPanes })\n",
    "async function later(o) {\n  await spawnPane({ ...o })\n}\n",
    "async function later(id) {\n  await spawnPane({ agentKey: 'claude', commandOverride: buildResumeCommand('claude', id) })\n}\n",
    "async function later() {\n  await spawnPane({ agentKey: 'claude', reopenReason: 'restore' })\n}\n",
    "async function later(id) {\n  await spawnPane({ isResume: true, reopenReason: 'restore', reopenedFrom: undefined })\n}\n",
    "async function later(id) {\n  await rebuildPaneViaResume(id, { reopenReason: undefined })\n}\n",
    "watch(x, () => { void reopenForUser(id, { profileId: 'a' }) })\n",
    "async function later(id) {\n  await moveFollowPanes([id], '', sessions)\n}\n",
    "async function later() {\n  await rebuildPanesViaResume('all')\n}\n",
    "async function later(spawn) {\n  await spawnAcpBack(spawn, '')\n}\n",
    "async function later(id) {\n  await spawnOn(undefined, { isResume: true, replacePaneId: id })\n}\n",
    "async function later(row) {\n  await onManualResume({ agentKey: 'claude', workspacePath: row.ws, sessionId: row.id })\n}\n",
])
def test_a_new_way_to_reopen_that_says_nothing_is_found(added: str) -> None:
    source = APP_VUE.read_text(encoding="utf-8")
    end = source.index("</script>")

    assert _reopens_unsaid(source[:end] + "\n" + added + source[end:]) != _reopens_unsaid(source)


#: Who moves a pane through ``rebuildTakingDraft``, and why the pane is reopened.
TAKING_DRAFT = {"reopenForUser": "account-pick", "moveFollowPanes": "account-move", "fixDescendantsToAccount": "account-pick"}


def test_a_pane_moved_with_its_text_says_why_it_is_reopened() -> None:
    parts = _window_parts()
    said = {name: re.findall(r"\brebuildTakingDraft\([^\n]*?\breopenReason: '([^']+)'", part)
            for name, part in parts.items() if re.search(r"(?<!function )\brebuildTakingDraft\b", part)}

    assert said == {name: [reason] for name, reason in TAKING_DRAFT.items()}
    assert set(TAKING_DRAFT.values()) <= api_key_accounts.REOPEN_REASONS
    # It hands on all it was told, and names no reason of its own over that.
    body = parts["rebuildTakingDraft"]
    assert "rebuildPaneViaResume(paneId, {\n      ...rebuild,\n" in body and "reopenReason" not in body


@pytest.mark.parametrize("name", TAKING_DRAFT)
def test_a_pane_moved_with_its_text_that_no_longer_says_why_is_found(name: str) -> None:
    source = APP_VUE.read_text(encoding="utf-8")
    part = _window_parts()[name]
    call = re.search(r"rebuildTakingDraft\([^\n]*", part)
    assert call and source.count(part) == 1
    silent = part.replace(call[0], re.sub(r" reopenReason: '[^']+',", "", call[0]))
    assert silent != part

    known, without = _reopens_unsaid(source), _reopens_unsaid(source.replace(part, silent))
    assert {place: count for place, count in without.items() if known.get(place) != count} == {(name, "rebuildTakingDraft"): 1}


def test_a_cli_switch_that_no_longer_says_why_it_opens_the_pane_is_found() -> None:
    source = APP_VUE.read_text(encoding="utf-8")
    known = _reopens_unsaid(source)
    shared = "    reopenReason: 'cli-switch',\n"
    assert source.count(shared) == 1 and not any(place[0] == "switchPaneCli" for place in known)

    without = _reopens_unsaid(source.replace(shared, "").replace("reopenReason: 'cli-switch-back'", ""))

    assert {place: count for place, count in without.items() if place not in known} == {("switchPaneCli", "spawnOn"): 2}


def test_the_reasons_the_windows_give_are_the_ones_the_backend_lists() -> None:
    used = set()
    for file in (APP_VUE, DOCK_VUE):
        source = file.read_text(encoding="utf-8")
        used |= set(re.findall(r"\b(?:reopenReason|reopen_reason): '([^']+)'", source))
        for line in re.findall(r"\breopenReason: \w+\??\.by(?:User|Agent)\b[^\n]*", source):
            used |= set(re.findall(r"[?:] '([^']+)'", line))

    assert "reopenReason: a.byUser ? 'model-change' : 'agent-model-change'," in APP_VUE.read_text(encoding="utf-8")
    assert "reopenReason: opts.byAgent ? 'agent-rescue' : 'rescue'," in APP_VUE.read_text(encoding="utf-8")
    assert used == api_key_accounts.REOPEN_REASONS and api_key_accounts.AGENTS_ASK < used


#: (function, message) -> how many places write a pane's record without saying whether
#: nobody pressed for its reopen, and why. The others say what ``spawnPane`` was told.
RECORDS_UNMARKED = {
    ("onHandleIssue", "manual_pane.spawn"): (1, "a new pane"),
    ("dispatchPromptToPane", "manual_pane.spawn"): (1, "a new pane"),
    ("", "manual_pane.spawn"): (1, "ui.pane.create: a new pane"),
    ("switchedPaneGone", "manual_pane.spawn"): (
        1, "nothing starts here, and it names the account the pane ran on before the switch: never the key for "
           "new panes. A wake opens on that account, or on the login when it names none (reopened_from)"),
    ("preSpawnStage", "pipeline.slot_spawn"): (1, "a new pane of a run, on the slot's old record"),
    ("recordSshPane", "manual_pane.spawn"): (1, "a remote pane: no account is chosen for it"),
    ("onRemoteDialogOpen", "manual_pane.spawn"): (1, "a remote pane, as above"),
}


def _records_unmarked(source: str) -> dict[tuple[str, str], int]:
    script = source[source.index("<script setup"):source.index("</script>")]
    script = re.sub(r"(?m)^[ \t]*(//|/?\*).*$|(?<=\s)// .*$", "", script)  # comments
    found: dict[tuple[str, str], int] = {}
    for part in re.split(r"\n(?=(?:async )?function |const |let |[a-zA-Z][\w.]*\()", script):
        head = re.match(r"(?:async )?function (\w+)", part)
        for sent in re.finditer(r"['\"`](manual_pane\.spawn|pipeline\.slot_spawn)['\"`]", part):
            depth, at = 1, sent.end()
            while depth and at < len(part):
                depth += (part[at] == "(") - (part[at] == ")")
                at += 1
            if not re.search(r"\.\.\.\([^\n]+\?\.reopenedUnpressed \? \{ reopened_unpressed: true \} : \{\}\)", part[sent.end():at]):
                place = (head[1] if head else "", sent[1])
                found[place] = found.get(place, 0) + 1
    return found


def test_every_place_that_writes_a_panes_record_says_whether_nobody_pressed_for_it() -> None:
    source = APP_VUE.read_text(encoding="utf-8")

    assert _records_unmarked(source) == {place: count for place, (count, _why) in RECORDS_UNMARKED.items()}, (
        "say reopened_unpressed as the pane does (reopenedUnpressed), or list the place and why it need not")
    # One source for it: what spawnPane tells the backend.
    assert "reopenedUnpressed: opts.reopenedFrom !== undefined || undefined," in _window_parts()["spawnPane"]
    assert source.count("reopenedUnpressed: ") == 1
    # A rebuild that goes back to the login says that too, for both kinds of pane.
    assert _window_parts()["rebuildPaneViaResume"].count("follow_login: opts?.profileId === '',") == 2
    # That no other file of the window writes one: App.paneOriginPersistence.test.ts.


@pytest.mark.parametrize("added", [
    "async function later(id) {\n  await sendQuiet('manual_pane.spawn', { pane_id: id, previous_pane_id: 'a' })\n}\n",
    "watch(x, () => { void sendQuiet<P>('pipeline.slot_spawn', { pane_id: id }) })\n",
    "async function later(id) {\n  await sendQuiet('manual_pane.spawn', { pane_id: id, reopened_unpressed: true })\n}\n",
])
def test_a_new_place_that_writes_a_record_and_does_not_say_it_is_found(added: str) -> None:
    source = APP_VUE.read_text(encoding="utf-8")
    end = source.index("</script>")

    assert _records_unmarked(source[:end] + "\n" + added + source[end:]) != _records_unmarked(source)


def test_the_ways_an_old_conversation_is_opened_again_say_it_is_no_new_pane() -> None:
    """An agent's resume, the user's, and the AI panels' own after a restart of the app."""
    parts = _window_parts()
    dock = DOCK_VUE.read_text(encoding="utf-8")

    assert "reopenedFrom: mcpResumeId ? '' : undefined" in parts["createRequestedPane"]
    assert "reopenedFrom: mcpResumeId ? '' : undefined" in parts["createStandaloneRequestedPane"]
    assert "reopenedFrom: historyState?.profileId ?? ''" in parts["onManualResume"]
    assert "...(resumeSessionId ? { reopened_from: '', reopen_reason: 'dock-resume' } : {})" in dock


NEW = None
#: Every call of the main window that opens a pane, in its order: ``NEW`` for a new pane,
#: else what it says of the account the pane ran on. Only a new pane may start on the key
#: the user chose for those, so whether the user pressed makes no difference here.
OPENS = [
    # An agent's: a new pane, on that key too, unless it opens an old conversation.
    ("createRequestedPane", "spawnPane", "mcpResumeId ? '' : undefined"),
    ("createStandaloneRequestedPane", "spawnPane", "mcpResumeId ? '' : undefined"),
    ("onHandleIssue", "spawnPane", NEW),
    ("onAcpSpawn", "spawnPane", NEW),  # not through terminal.create
    ("onManualSpawn", "spawnPane", "quota ? '' : undefined"),
    ("dispatchPromptToPane", "spawnPane", NEW),
    ("onManualResume", "spawnPane", "historyState?.profileId ?? ''"),
    ("rebuildPaneViaResume", "spawnPane", "snap.profileId ?? ''"),
    ("rebuildPaneClean", "spawnPane", "snap.profileId ?? ''"),
    # To another CLI: the fields both share, then those of the old CLI put back.
    ("switchPaneCli", "spawnOn", "opts.byUser ? undefined : '' | opts.resume.profileId ?? ''"),
    ("switchPaneCli", "spawnOn", "opts.byUser ? undefined : '' | snap.profileId ?? ''"),
    ("ui.pane.create", "spawnPane", NEW),
    ("spawnRestoredPane", "spawnPane", "saved.profile_id ?? ''"),
    ("preSpawnStage", "spawnPane", NEW),
    ("activateStage", "spawnPane", NEW),
    ("spawnPipelineStage", "spawnPane", NEW),
    ("onSshRemoteConnected", "spawnPane", NEW),
    ("onRemoteDialogOpen", "spawnPane", NEW),
]


def _opens(source: str) -> list[tuple[str, str, str | None]]:
    script = source[source.index("<script setup"):source.index("</script>")]
    script = re.sub(r"(?m)^[ \t]*(//|/?\*).*$|(?<=\s)// .*$", "", script)  # comments
    found = []
    for part in re.split(r"\n(?=(?:async )?function |const |let |[a-zA-Z][\w.]*\()", script):
        head = re.match(r"(?:async )?function (\w+)|\w+\('([^']+)'", part)
        name = next((n for n in head.groups() if n), "") if head else ""
        for call in re.finditer(r"(?<!function )\b(spawnPane|spawnOn|spawnAcpBack)\(", part):
            depth, at = 1, call.end()
            while depth and at < len(part):
                depth += (part[at] == "(") - (part[at] == ")")
                at += 1
            if (name, part[call.start():at]) in _HANDS_ON:
                continue
            said = part[call.end():at]
            if call[1] == "spawnOn":  # the shared fields come first
                said = _shared(part, said)[len(said):] + said
            froms = re.findall(r"\breopenedFrom: (.+?),?(?= reopenReason:|\s*\n|\s*\})", said)
            found.append((name, call[1], " | ".join(f.strip() for f in froms) or None))
    return found


def test_every_way_to_open_a_pane_is_a_new_pane_or_says_which_account_it_ran_on() -> None:
    source = APP_VUE.read_text(encoding="utf-8")

    assert sorted(_opens(source), key=str) == sorted(OPENS, key=str), (
        "a pane that is not a new one says reopenedFrom, whoever asked for it; list it here")
    # A new one that is not listed is found, also in a function that already opens one.
    end = source.index("</script>")
    for added in ("async function later() {\n  await spawnPane({ agentKey: 'claude' })\n}\n",
                  "async function onHandleIssue() {\n  await spawnPane({ agentKey: 'claude' })\n}\n"):
        assert len(_opens(source[:end] + "\n" + added + source[end:])) == len(OPENS) + 1


def test_whether_the_user_pressed_does_not_decide_the_account_of_a_rebuilt_pane() -> None:
    parts = _window_parts()

    for name in ("rebuildPaneViaResume", "rebuildPaneClean", "onManualResume", "createStandaloneRequestedPane"):
        assert not re.search(r"reopenedFrom: [^\n]*byUser", parts[name]), name
