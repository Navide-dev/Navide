"""Guard's master switch and the dangerous-command check under it: commands
are checked only with both on; the upgrade keeps a plugin's network limit
for a user who had Guard off."""

from __future__ import annotations

import json

import pytest

from agent_team_backend.db import Database
from agent_team_backend.guard import store as guard_store_mod
from agent_team_backend.guard.store import GuardStore
from tests.guard.test_ws_and_delivery import ws


@pytest.mark.parametrize(("master", "commands", "checked"),
                         [(True, True, True), (True, False, False), (False, True, False), (False, False, False)])
def test_commands_are_checked_only_with_the_master_and_the_check_on(guard_store, master, commands, checked) -> None:
    guard_store.set_enabled(master)
    guard_store.set_commands_enabled(commands)
    assert guard_store.enabled() is checked
    assert guard_store.enabled_cached() is checked
    assert guard_store.master_enabled() is master and guard_store.commands_enabled() is commands


def test_each_switch_keeps_its_own_setting_across_the_other(guard_store) -> None:
    guard_store.set_commands_enabled(False)
    guard_store.set_enabled(False)
    guard_store.set_enabled(True)
    assert guard_store.commands_enabled() is False and guard_store.enabled() is False


def _old_db(tmp_path, guard_enabled: bool | None) -> Database:
    """A navide.db as 0.2.57 left it: Guard at schema 5, ``guard.enabled`` as set."""
    db = Database(tmp_path / "old.db")
    for version, step in enumerate((guard_store_mod._v1, guard_store_mod._v2, guard_store_mod._v3,
                                    guard_store_mod._v4, guard_store_mod._v5), start=1):
        db.migrate(guard_store_mod.COMPONENT, version, step)
    if guard_enabled is not None:
        db.kv_set(guard_store_mod.KV_ENABLED, guard_enabled, now=1)
    return db


def test_guard_off_with_a_network_limited_plugin_keeps_the_limit(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv(guard_store_mod.NETWORK_STRICT_PLUGINS_ENV, "acme.tool")
    upgraded = GuardStore(_old_db(tmp_path, False))
    assert upgraded.master_enabled() is True
    assert upgraded.commands_enabled() is False and upgraded.enabled() is False
    assert upgraded.upgrade_notice() == "kept-network"
    upgraded.clear_upgrade_notice()
    assert upgraded.upgrade_notice() == ""


@pytest.mark.parametrize(("guard_enabled", "strict"), [(False, ""), (True, "acme.tool"), (None, "acme.tool"), (True, "")])
def test_any_other_state_upgrades_as_it_was(tmp_path, monkeypatch, guard_enabled, strict) -> None:
    monkeypatch.setenv(guard_store_mod.NETWORK_STRICT_PLUGINS_ENV, strict)
    upgraded = GuardStore(_old_db(tmp_path, guard_enabled))
    expected = guard_enabled is not False
    assert upgraded.master_enabled() is expected and upgraded.enabled() is expected
    assert upgraded.commands_enabled() is True and upgraded.upgrade_notice() == ""


def test_the_upgrade_runs_once(tmp_path, monkeypatch) -> None:
    db = _old_db(tmp_path, True)
    GuardStore(db)
    db.kv_set(guard_store_mod.KV_ENABLED, False, now=2)
    monkeypatch.setenv(guard_store_mod.NETWORK_STRICT_PLUGINS_ENV, "acme.tool")
    again = GuardStore(db)
    assert again.master_enabled() is False and again.upgrade_notice() == ""
    assert json.loads(json.dumps(db.kv_get(guard_store_mod.KV_COMMANDS, True))) is True


@pytest.mark.asyncio
async def test_status_says_the_master_and_the_check_apart(guard_store) -> None:
    assert (await ws("guard.set_commands_enabled", {"enabled": False}))["ok"] is True
    res = await ws("guard.status")
    assert res["enabled"] is True and res["commands_enabled"] is False and res["upgrade_notice"] == ""
    assert guard_store.enabled() is False
    assert (await ws("guard.set_commands_enabled", {"enabled": "no"}))["ok"] is False
