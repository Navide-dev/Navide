"""Which account each pane runs on: cli_get_status' `account` and cli_accounts_list's `panes`.

Plan mcp-pane-cli-usage_213031 P2. Both are additions: every key the tools
answered before keeps its value, and nothing reads a credential, asks a window
to switch anything, or touches the vault. The facts are existing backend state
only: the terminal's account-dir metadata (set by the spawn), the pane's
bookkeeping pin and the account store's active row.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging
from agent_team_backend import app as backend_app
from agent_team_backend.mcp_server import pane_accounts
from agent_team_backend.mcp_server import server as plan_mcp
from agent_team_backend.mcp_server import wiring as plan_mcp_wiring
from agent_team_backend.ws_handlers import ACCOUNT_DIR_METADATA_KEY


def _ctx(pane_id: str = "pa") -> Any:
    params = {"pane": pane_id, "t": plan_mcp_wiring.caller_token(pane_id)}
    return SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(query_params=params)))


class _Untouchable:
    """Fails the test the moment anything reads it."""

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"touched credential_vault.{name}")


class _FakeProfilesStore:
    def __init__(self) -> None:
        self.calls = 0

    def list(self) -> dict[str, Any]:
        self.calls += 1
        return {
            "profiles": [
                {"id": "a13", "agentKey": "claude", "name": "Account 13", "createdAt": "2026-10-01T00:00:00Z"},
                {"id": "a14", "agentKey": "claude", "name": "Account 14", "createdAt": "2026-10-02T00:00:00Z"},
                {"id": "c1", "agentKey": "codex", "name": "Account 2", "createdAt": "2026-10-03T00:00:00Z"},
            ],
            "defaults": {"claude": "a13", "codex": None},
            "defaultNames": {},
            "paneDefaults": {},
        }


class _FakeHistory:
    def __init__(self, pins: dict[str, str]) -> None:
        self._pins = pins

    def current_profile(self, pane_id: str) -> str:
        return self._pins.get(pane_id, "unknown")


def _owner(**terms: SimpleNamespace) -> SimpleNamespace:
    return SimpleNamespace(terminals=dict(terms))


@pytest.fixture(autouse=True)
def world(monkeypatch: pytest.MonkeyPatch) -> _FakeProfilesStore:
    agent_messaging._reset_for_test()
    store = _FakeProfilesStore()
    monkeypatch.setattr(backend_app, "cli_profiles_store", store, raising=False)
    monkeypatch.setattr(backend_app, "credential_vault", _Untouchable(), raising=False)
    # "pf" follows the live login but is still filed under a14 from before a
    # switch; "pd" runs in a14's own folder; "pc" is codex; "pt" a plain terminal.
    monkeypatch.setattr(backend_app, "pane_account_history",
                        _FakeHistory({"pf": "a14", "pd": "a14", "pc": "c1"}), raising=False)
    live_term = SimpleNamespace(pane_id="pf", closed=False, metadata={"profile_id": "a14"})
    dir_term = SimpleNamespace(pane_id="pd", closed=False, metadata={ACCOUNT_DIR_METADATA_KEY: "a14"})
    closed_dir_term = SimpleNamespace(pane_id="pc", closed=True, metadata={ACCOUNT_DIR_METADATA_KEY: "a14"})
    owner = _owner(t1=live_term, t2=dir_term, t3=closed_dir_term)
    monkeypatch.setattr(backend_app, "_PTY_OWNERS", {"t1": owner, "t2": owner, "t3": owner})
    agent_messaging.register("pa", "caller", "/ws/alpha", agent_key="claude")
    agent_messaging.register("pf", "follower", "/ws/alpha", agent_key="claude")
    agent_messaging.register("pd", "fixed", "/ws/alpha", agent_key="claude")
    agent_messaging.register("pc", "coder", "/ws/alpha", agent_key="codex")
    agent_messaging.register("pt", "shell", "/ws/alpha", agent_key="terminal")
    yield store
    agent_messaging._reset_for_test()


def test_a_pane_on_the_live_login_runs_on_the_active_account_whatever_its_pin_says(
    world: _FakeProfilesStore,
) -> None:
    assert pane_accounts.pane_status_account("pf", "claude") == {
        "profile_id": "a13", "runs_on": "live", "live_profile_id": "a13", "pin": "a14",
        "switch_pending": False,
    }


def test_a_pane_in_an_account_folder_runs_on_that_account(world: _FakeProfilesStore) -> None:
    assert pane_accounts.pane_status_account("pd", "claude") == {
        "profile_id": "a14", "runs_on": "account-dir", "live_profile_id": "a13", "pin": "a14",
        "switch_pending": False,
    }


def test_a_closed_terminal_and_no_active_account_fall_back_to_the_default(world: _FakeProfilesStore) -> None:
    assert pane_accounts.pane_status_account("pc", "codex") == {
        "profile_id": "__default__", "runs_on": "live", "live_profile_id": "__default__", "pin": "c1",
        "switch_pending": False,
    }


def test_a_vendor_without_accounts_has_no_account(world: _FakeProfilesStore) -> None:
    assert pane_accounts.pane_status_account("pt", "terminal") is None
    assert world.calls == 0


@pytest.mark.asyncio
async def test_get_status_adds_account_and_keeps_every_other_key(
    world: _FakeProfilesStore, monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _no_window(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return {"ok": False, "result": None, "error": "no window"}

    monkeypatch.setattr(plan_mcp, "_ui_request", _no_window)
    result = await plan_mcp.cli_get_status("fixed", _ctx())

    assert result["account"] == {
        "profile_id": "a14", "runs_on": "account-dir", "live_profile_id": "a13", "pin": "a14",
        "switch_pending": False,
    }
    assert {"ok", "name", "agent_key", "busy"} <= set(result)
    assert (result["ok"], result["name"], result["agent_key"]) == (True, "fixed", "claude")

    shell = await plan_mcp.cli_get_status("shell", _ctx())
    assert "account" not in shell


@pytest.mark.asyncio
async def test_accounts_list_adds_panes_and_reads_the_store_once(world: _FakeProfilesStore) -> None:
    result = await plan_mcp.cli_accounts_list(_ctx(), include_panes=True)

    assert result["active"] == {"claude": "a13", "codex": "__default__"}
    assert sorted(result["panes"], key=lambda row: row["address"]) == [
        {"paneId": "pa", "name": "caller", "address": "alpha/caller", "agentKey": "claude",
         "profileId": "a13", "runsOn": "live", "switchPending": False},
        {"paneId": "pc", "name": "coder", "address": "alpha/coder", "agentKey": "codex",
         "profileId": "__default__", "runsOn": "live", "switchPending": False},
        {"paneId": "pd", "name": "fixed", "address": "alpha/fixed", "agentKey": "claude",
         "profileId": "a14", "runsOn": "account-dir", "switchPending": False},
        {"paneId": "pf", "name": "follower", "address": "alpha/follower", "agentKey": "claude",
         "profileId": "a13", "runsOn": "live", "switchPending": False},
    ]
    assert world.calls == 1

    narrowed = await plan_mcp.cli_accounts_list(_ctx(), agent="codex", include_panes=True)
    assert [row["paneId"] for row in narrowed["panes"]] == ["pc"]


@pytest.mark.asyncio
async def test_accounts_list_counts_panes_unless_asked_for_the_rows(world: _FakeProfilesStore) -> None:
    result = await plan_mcp.cli_accounts_list(_ctx())

    assert "panes" not in result
    assert result["paneCounts"] == {"claude": {"a13": 2, "a14": 1}, "codex": {"__default__": 1}}
    narrowed = await plan_mcp.cli_accounts_list(_ctx(), agent="codex")
    assert narrowed["paneCounts"] == {"codex": {"__default__": 1}}


def _scheme_a_term(pane_id: str, account: str, *, home: bool, fixed: bool) -> SimpleNamespace:
    """A claude terminal as scheme A spawns it (plan fb667e): ``profile_id``
    is the account whose folder it runs in, the account-dir key only off
    ~/.claude, ``credential_source`` "account-dir" only when fixed there."""
    metadata: dict[str, Any] = {"profile_id": account,
                                "credential_source": "account-dir" if fixed else "vault"}
    if not home:
        metadata[ACCOUNT_DIR_METADATA_KEY] = account
    return SimpleNamespace(pane_id=pane_id, closed=False, agent_key="claude", metadata=metadata)


@pytest.mark.parametrize(
    ("account", "home", "fixed", "runs_on"),
    [
        # VM retest 0.2.51: a following pane in the home owner's ~/.claude
        # (Account 14 owns it, Account 13 is active) runs on Account 14.
        ("a14", True, False, "live"),
        # ...and one in the built-in Default's own folder runs on Default,
        # following, not "account-dir".
        ("__default__", False, False, "live"),
        # A pane fixed to an account stays "account-dir", ~/.claude or not.
        ("a14", True, True, "account-dir"),
        ("__default__", False, True, "account-dir"),
    ],
)
def test_a_claude_pane_reports_the_account_whose_folder_it_runs_in(
    world: _FakeProfilesStore, monkeypatch: pytest.MonkeyPatch,
    account: str, home: bool, fixed: bool, runs_on: str,
) -> None:
    owner = _owner(t9=_scheme_a_term("ps", account, home=home, fixed=fixed))
    monkeypatch.setattr(backend_app, "_PTY_OWNERS", {"t9": owner})

    assert pane_accounts.pane_status_account("ps", "claude") == {
        "profile_id": account, "runs_on": runs_on, "live_profile_id": "a13", "pin": "unknown",
        # Following, and still on another account than the active one.
        "switch_pending": not fixed,
    }


def test_a_following_pane_is_no_longer_pending_once_it_runs_on_the_active_account(
    world: _FakeProfilesStore, monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = _owner(t9=_scheme_a_term("pf", "a13", home=True, fixed=False),
                   t8=_scheme_a_term("pa", "a14", home=False, fixed=False))
    monkeypatch.setattr(backend_app, "_PTY_OWNERS", {"t9": owner, "t8": owner})
    rows = {r["paneId"]: r for r in pane_accounts.pane_rows(world.list())}
    assert (rows["pf"]["profileId"], rows["pf"]["switchPending"]) == ("a13", False)
    assert (rows["pa"]["profileId"], rows["pa"]["runsOn"], rows["pa"]["switchPending"]) == ("a14", "live", True)
    # A codex switch swaps the login under the pane: nothing is left waiting.
    assert rows["pc"]["switchPending"] is False


@pytest.mark.parametrize("fixed", [False, True])
def test_a_pane_keeps_its_account_when_a_window_reload_gives_it_a_new_id(
    world: _FakeProfilesStore, monkeypatch: pytest.MonkeyPatch, fixed: bool,
) -> None:
    # The terminal outlives the reload and stays filed under the pane's old id.
    monkeypatch.setattr(backend_app, "_PTY_OWNERS",
                        {"t9": _owner(t9=_scheme_a_term("before", "a14", home=False, fixed=fixed))})
    agent_messaging.register("after", "reloaded", "/ws/alpha", agent_key="claude")
    assert agent_messaging.add_aliases("after", ["before"], "/ws/alpha") == ["before"]
    assert pane_accounts.pane_status_account("after", "claude") == {
        "profile_id": "a14", "runs_on": "account-dir" if fixed else "live",
        "live_profile_id": "a13", "pin": "unknown", "switch_pending": not fixed,
    }
    # Rebuilt since: its own terminal answers, not the one it replaced.
    owner = _owner(t9=_scheme_a_term("before", "a14", home=False, fixed=fixed),
                   t10=_scheme_a_term("after", "a13", home=True, fixed=False))
    monkeypatch.setattr(backend_app, "_PTY_OWNERS", {"t9": owner, "t10": owner})
    assert pane_accounts.pane_status_account("after", "claude") == {
        "profile_id": "a13", "runs_on": "live", "live_profile_id": "a13", "pin": "unknown", "switch_pending": False,
    }


@pytest.mark.asyncio
async def test_accounts_list_says_a_pane_is_not_open_and_counts_it_nowhere(world: _FakeProfilesStore) -> None:
    agent_messaging.register("pz", "asleep", "/ws/alpha", agent_key="claude", realized=False)
    result = await plan_mcp.cli_accounts_list(_ctx(), agent="claude", include_panes=True)
    [row] = [r for r in result["panes"] if r["paneId"] == "pz"]
    assert (row["runsOn"], row["profileId"], row["switchPending"]) == ("not-open", "", False)
    assert result["paneCounts"] == {"claude": {"a13": 2, "a14": 1}}
