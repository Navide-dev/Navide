"""A claude pane and the API key or auth token in the user's shell (plan
fb667e, scheme A must not change what 0.2.50 did with them).

- No Navide account, or the account that owns the real ~/.claude: the pane
  keeps what it inherits — someone running claude on a key keeps doing so.
- A Navide OAuth account's own dir: the inherited key is dropped, so it
  cannot outrank that account's login (as the account dir always did).
- An API key account: runs on its own dir, its key named by its settings'
  apiKeyHelper, exactly as before.
- A sign-in into ~/.claude: drops them, as a sign-in always did.
Fake values only, built at run time.
"""

from __future__ import annotations

import json

import pytest

from agent_team_backend import api_key_accounts as ak
from agent_team_backend.credential_vault import CLAUDE_ENV_OVERRIDES, DEFAULT_SLOT_ID, CredentialVault
from agent_team_backend.profiles_store import CliProfilesStore
from tests.test_app_cli_profiles import (  # noqa: F401 — pytest fixtures
    FakeAttribution,
    _session,
    _stub_agent_cli_probe,
    events,
    login_watch_calls,
    real_vault,
    spawn_stubs,
    store,
)
from tests.test_claude_account_dir_spawn import _sign_in_dir, _spawn

pytestmark = pytest.mark.asyncio

KEYS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")


def _keeps_inherited_keys(created: dict) -> bool:
    return not any(name in (created["env_remove"] or []) for name in KEYS)


async def test_no_navide_account_keeps_the_shell_key_as_in_0_2_50(
    store: CliProfilesStore, spawn_stubs: FakeAttribution, real_vault: CredentialVault,
) -> None:
    assert store.list()["profiles"] == []
    created = await _spawn(_session())
    assert "CLAUDE_CONFIG_DIR" not in (created["env"] or {})
    assert created["env_remove"] == ["CLAUDE_CONFIG_DIR"]
    assert _keeps_inherited_keys(created)
    assert created["metadata"]["profile_id"] == DEFAULT_SLOT_ID


async def test_the_home_owner_keeps_the_shell_key_as_a_live_pane_did(
    store: CliProfilesStore, spawn_stubs: FakeAttribution, real_vault: CredentialVault,
) -> None:
    owner = store.create(agent_key="claude", name="Account 10")
    store.set_home_owner("claude", owner["id"])
    store.set_default("claude", owner["id"])
    real_vault.home_owner = store.get_home_owner
    created = await _spawn(_session())
    assert "CLAUDE_CONFIG_DIR" not in (created["env"] or {})
    assert _keeps_inherited_keys(created)


async def test_a_navide_oauth_account_dir_drops_the_shell_key(
    store: CliProfilesStore, spawn_stubs: FakeAttribution, real_vault: CredentialVault,
) -> None:
    account = store.create(agent_key="claude", name="B")
    store.set_default("claude", account["id"])
    _sign_in_dir(real_vault, account["id"])
    created = await _spawn(_session())
    assert created["env"]["CLAUDE_CONFIG_DIR"] == str(real_vault.account_dir_path(account["id"]))
    for name in KEYS:
        assert name in created["env_remove"]


async def test_an_api_key_account_runs_on_its_key_as_before(
    store: CliProfilesStore, spawn_stubs: FakeAttribution, real_vault: CredentialVault,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ak.osplat, "impl_name", "_linux")
    fake_key = "sk-ant-" + "api03-" + "fake" * 3 + "7F2A"
    key = ak.create("claude", "key", fake_key)["id"]
    store.set_pane_default("claude", key)
    created = await _spawn(_session())
    directory = real_vault.account_dir_path(key)
    # The 0.2.50 account-dir launch, unchanged: its own dir, the overrides
    # removed, the key reached through the dir's apiKeyHelper — never the env.
    assert (created["env"]["CLAUDE_CONFIG_DIR"], created["env_remove"]) == (
        str(directory), real_vault.account_dir_spawn_env(key)[1],
    )
    settings = json.loads((directory / "settings.json").read_text(encoding="utf-8"))
    assert ak.HELPER_FILE in settings["apiKeyHelper"]
    assert fake_key not in json.dumps(created["env"])
    assert created["metadata"]["credential_source"] == "account-dir"


async def test_a_sign_in_into_the_real_home_still_drops_the_shell_key(
    store: CliProfilesStore, real_vault: CredentialVault,
) -> None:
    env_set, env_remove = real_vault.claude_spawn_env(DEFAULT_SLOT_ID, login=True)
    assert env_set == {}
    assert env_remove == ["CLAUDE_CONFIG_DIR", *CLAUDE_ENV_OVERRIDES]
    assert real_vault.claude_spawn_env(DEFAULT_SLOT_ID) == ({}, ["CLAUDE_CONFIG_DIR"])
