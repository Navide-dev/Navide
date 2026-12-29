"""Which account dir a claude pane spawns on (plan fb667e, scheme A)."""

from __future__ import annotations

import pytest

from agent_team_backend import api_key_accounts, app, claude_switch_dirs, ws_handlers

DEFAULT = "__default__"


class Store:
    def __init__(self, active: str | None) -> None:
        self.active = active

    def get(self, pid):
        return {"id": pid, "agentKey": "claude"} if pid in ("a", "b") else None

    def get_default_profile(self, agent_key):
        return {"id": self.active} if self.active else None


@pytest.fixture
def setup(monkeypatch):
    signed = {"a": True, "b": False, DEFAULT: True}
    monkeypatch.setattr(app, "cli_profiles_store", Store("a"), raising=False)
    monkeypatch.setattr(app, "credential_vault", object(), raising=False)
    monkeypatch.setattr(claude_switch_dirs, "signed_in", lambda _v, slot: signed.get(slot, False))
    monkeypatch.setattr(api_key_accounts, "pane_default_slot", lambda _agent: "")
    return signed


def test_a_pin_whose_account_is_signed_in_fixes_the_pane(setup):
    assert ws_handlers._claude_spawn_slot("a") == ("a", True)
    assert ws_handlers._claude_spawn_slot(DEFAULT) == (DEFAULT, True)


def test_no_pin_or_a_signed_out_pin_follows_the_active_account(setup):
    assert ws_handlers._claude_spawn_slot("") == ("a", False)
    assert ws_handlers._claude_spawn_slot("b") == ("a", False)
    assert ws_handlers._claude_spawn_slot("not-a-profile") == ("a", False)
    app.cli_profiles_store.active = None
    assert ws_handlers._claude_spawn_slot("") == (DEFAULT, False)


def test_a_sign_in_runs_in_the_dir_of_the_account_it_signs_in(setup):
    # Named account, even one not signed in yet.
    assert ws_handlers._claude_spawn_slot("b", login=True) == ("b", False)
    # The "live" sign-in names none: the active account, never the home owner by default.
    app.cli_profiles_store.active = "b"
    assert ws_handlers._claude_spawn_slot("", login=True) == ("b", False)
    app.cli_profiles_store.active = None
    assert ws_handlers._claude_spawn_slot("", login=True) == (DEFAULT, False)


def test_an_api_key_account_for_new_panes_is_fixed(setup, monkeypatch):
    monkeypatch.setattr(api_key_accounts, "pane_default_slot", lambda _agent: "key-1")
    assert ws_handlers._claude_spawn_slot("") == ("key-1", True)


def test_a_pin_whose_login_cannot_be_read_never_ends_on_a_key(setup, monkeypatch):
    unread = {"b"}
    monkeypatch.setattr(claude_switch_dirs, "sign_in_unknown", lambda _v, slot: slot in unread)
    # The key the user chose for new panes: this is not a new pane.
    monkeypatch.setattr(api_key_accounts, "pane_default_slot", lambda _agent: "key-1")
    assert ws_handlers._claude_spawn_slot("b") == ("a", False), "the active login takes it"
    # The active account is a key: the pane keeps its own account.
    monkeypatch.setattr(app.cli_profiles_store, "get_default_profile",
                        lambda _agent: {"id": "key-1", "authKind": "api-key"})
    assert ws_handlers._claude_spawn_slot("b") == ("b", True)

    # Read again, it is back on its account, or known to be signed out: as before.
    unread.clear()
    assert ws_handlers._claude_spawn_slot("b") == ("key-1", True)
    setup["b"] = True
    assert ws_handlers._claude_spawn_slot("b") == ("b", True)


def test_a_key_the_user_chose_still_opens_new_and_following_panes(setup, monkeypatch):
    monkeypatch.setattr(claude_switch_dirs, "sign_in_unknown", lambda _v, _slot: True)
    monkeypatch.setattr(app.cli_profiles_store, "get_default_profile",
                        lambda _agent: {"id": "key-1", "authKind": "api-key"})
    assert ws_handlers._claude_spawn_slot("") == ("key-1", False)
    assert ws_handlers._claude_spawn_slot("", follow_login=True) == ("key-1", False)
