"""CLIs with no sign-in accounts (goose, openclaw, hermes) still take API key
accounts: listed, chosen for new panes, filed under that key, and seen by
task routing as usable while the key is there."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

import agent_team_backend.app as app
from agent_team_backend import api_key_accounts as ak
from agent_team_backend import cli_routing
from agent_team_backend import ws_handlers
from agent_team_backend.credential_vault import CredentialVault
from agent_team_backend.profiles_store import KEY_ONLY_AGENT_KEYS, CliProfilesStore

# Split so no scanner reads these as real credentials.
PLAIN_KEY = "key" + "-" + "fake" * 4


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> CliProfilesStore:
    vault = CredentialVault(
        root=tmp_path / "root",
        real_home=tmp_path / "home",
        security_runner=lambda args, input_text=None: (1, ""),
        platform="linux",
    )
    monkeypatch.setattr(app, "credential_vault", vault)
    monkeypatch.setattr(ak.osplat, "impl_name", "_linux")
    s = CliProfilesStore(path=tmp_path / "cli-profiles.json", profiles_root=tmp_path / "root")
    monkeypatch.setattr(app, "cli_profiles_store", s)
    return s


def test_the_key_only_clis_are_the_ones_with_no_sign_in() -> None:
    assert KEY_ONLY_AGENT_KEYS == ("goose", "hermes", "openclaw")


@pytest.mark.parametrize("agent", KEY_ONLY_AGENT_KEYS)
def test_a_key_is_chosen_for_new_panes_of_a_key_only_cli(store: CliProfilesStore, agent: str) -> None:
    scope = ak.delivery_view()[agent]["scopes"][0]
    key = ak.create(agent, "a", PLAIN_KEY, scope=scope)
    assert store.set_pane_default(agent, key["id"]) == {agent: key["id"]}
    assert ak.pane_default_slot(agent) == key["id"]
    assert store.set_pane_default(agent, None) == {}


def test_the_choice_survives_a_reread(store: CliProfilesStore, tmp_path: Path) -> None:
    key = ak.create("goose", "a", PLAIN_KEY, scope="openrouter")
    store.set_pane_default("goose", key["id"])
    again = CliProfilesStore(path=tmp_path / "cli-profiles.json", profiles_root=tmp_path / "root")
    assert again.get_pane_default("goose") == key["id"]


def test_a_key_only_cli_has_no_other_account_settings(store: CliProfilesStore) -> None:
    with pytest.raises(ValueError):
        store.set_default_name("goose", "Mine")
    with pytest.raises(ValueError):
        store.create(agent_key="goose", name="Login")


def test_a_pane_of_a_key_only_cli_is_filed_under_the_key_it_was_opened_on(store: CliProfilesStore) -> None:
    key = ak.create("goose", "a", PLAIN_KEY, scope="openrouter")
    assert ws_handlers._profile_pin_for_spawn("goose", key["id"]) == key["id"]
    # The key chosen for new panes is not filed under a pane that named none:
    # its restore would then run on a key no one named for it.
    store.set_pane_default("goose", key["id"])
    assert ws_handlers._profile_pin_for_spawn("goose", "") == ""
    assert ws_handlers._profile_pin_for_spawn("devin", "") == ""


def test_a_pane_default_of_another_cli_is_not_taken(store: CliProfilesStore) -> None:
    key = ak.create("hermes", "a", PLAIN_KEY, scope="openai")
    doc = store._read()
    doc["paneDefaults"]["goose"] = key["id"]
    store._write(doc)
    assert ak.pane_default_slot("goose") == ""


@pytest.mark.parametrize(("agent", "scope"), [("goose", "openrouter"), ("kimi", None)])
def test_routing_sees_a_key_account_while_its_key_is_there(
    store: CliProfilesStore, agent: str, scope: str | None,
) -> None:
    key = ak.create(agent, "a", PLAIN_KEY, scope=scope)
    store.update_api_key(key["id"], {"allowAgents": True})
    probe = cli_routing.make_probe(
        profiles=store.list,
        login_state=cli_routing._app_login_state,
        snapshot=lambda agent, slot, live: None,
        supported_agents=tuple(cli_routing_supported()),
    )
    assert asyncio.run(probe(agent, key["id"])) is None
    ak._store_secret(key["id"], None)
    assert asyncio.run(probe(agent, key["id"])) == "signed-out"


def cli_routing_supported() -> tuple[str, ...]:
    from agent_team_backend.profiles_store import SUPPORTED_AGENT_KEYS

    return SUPPORTED_AGENT_KEYS
