"""The own switches of the protections under Guard: how one is kept, read and
written, and what every one of them has to be registered with."""

from __future__ import annotations

import inspect

import pytest

from agent_team_backend import app, mobile_settings, settings_changes, settings_registry
from agent_team_backend.db import Database
from agent_team_backend.guard import runtime, store as guard_store_mod
from agent_team_backend.guard.store import GuardStore, switch_key
from tests.guard.test_ws_and_delivery import ws


@pytest.fixture
def switches(monkeypatch, guard_store, tmp_path) -> GuardStore:
    """A store with two switches of the tests' own."""
    monkeypatch.setattr(guard_store_mod, "SWITCHES", ("one", "two"))
    store = GuardStore(Database(tmp_path / "navide.db"))
    runtime.set_store_for_test(store)
    return store


def broken(*_args: object) -> bool:
    raise OSError("disk")


# ── kept and read ───────────────────────────────────────────────────────────

def test_a_switch_nobody_touched_is_on(switches: GuardStore) -> None:
    assert switches.switches() == {"one": True, "two": True}
    assert not runtime.switched_off("one")


def test_a_switch_keeps_its_setting_whatever_else_is_switched(switches: GuardStore, tmp_path) -> None:
    switches.set_switch("one", False)
    switches.set_enabled(False)
    switches.set_enabled(True)
    switches.set_commands_enabled(False)
    assert switches.switches() == {"one": False, "two": True}
    assert switches.master_enabled() is True and switches.commands_enabled() is False
    # and over a restart
    assert GuardStore(Database(tmp_path / "navide.db")).switches() == {"one": False, "two": True}


def test_a_change_counts_at_once(switches: GuardStore) -> None:
    switches.set_switch("one", False)
    assert runtime.switched_off("one") and not runtime.switched_off("two")
    switches.set_switch("one", True)
    assert not runtime.switched_off("one")


def test_a_switch_not_read_yet_counts_as_on(switches: GuardStore, tmp_path) -> None:
    switches.set_switch("one", False)
    runtime.set_store_for_test(None)
    assert not runtime.switched_off("one")
    again = GuardStore(Database(tmp_path / "navide.db"))  # a restart
    runtime.set_store_for_test(again)
    assert again.switch_cached("one") is None and not runtime.switched_off("one")
    runtime.read_switches()
    assert runtime.switched_off("one") and not runtime.switched_off("two")


def test_one_that_cannot_be_read_is_on_and_keeps_no_other_back(switches: GuardStore, monkeypatch) -> None:
    switches.set_switch("one", False)
    switches.set_switch("two", False)
    switches._invalidate(_switch_one_cache=None, _switch_two_cache=None)
    read = switches._db.kv_get
    monkeypatch.setattr(switches._db, "kv_get", lambda key, *rest: broken() if key == switch_key("one") else read(key, *rest))
    assert switches.switches() == {"one": True, "two": False}
    assert not runtime.switched_off("one") and runtime.switched_off("two")


def test_reading_them_at_the_start_never_fails(switches: GuardStore, monkeypatch) -> None:
    monkeypatch.setattr(runtime, "store", broken)
    runtime.read_switches()
    assert not runtime.switched_off("one")


def test_they_are_read_before_the_chats_start() -> None:
    source = inspect.getsource(app._start_log_watcher)
    assert source.index("guard_runtime.read_switches") < source.index("channels.start()")


def test_turning_one_off_turns_off_no_other(tmp_path) -> None:
    """The switches there are, not the tests' own."""
    store = GuardStore(Database(tmp_path / "real.db"))
    runtime.set_store_for_test(store)
    store.switches()
    for name in guard_store_mod.SWITCHES:
        store.set_switch(name, False)
        assert [other for other in guard_store_mod.SWITCHES if runtime.switched_off(other)] == [name]
        store.set_switch(name, True)


@pytest.mark.parametrize("master", [True, False, None])
@pytest.mark.parametrize("commands", [True, False, None])
def test_an_update_keeps_what_was_set_and_every_new_switch_is_on(tmp_path, monkeypatch, master, commands) -> None:
    """The settings as 0.2.59 left them, none of these switches among them. None: never set."""
    monkeypatch.delenv(guard_store_mod.NETWORK_STRICT_PLUGINS_ENV, raising=False)
    path = tmp_path / "navide.db"
    db = Database(path)
    GuardStore(db)
    kept = {guard_store_mod.KV_ENABLED: master, guard_store_mod.KV_COMMANDS: commands}
    for key, value in kept.items():
        if value is not None:
            db.kv_set(key, value, now=1)
    updated = GuardStore(Database(path))
    assert updated.switches() == {"recheck": True, "mask": True, "review": True, "git": True}
    assert updated.master_enabled() is (master is not False)
    assert updated.commands_enabled() is (commands is not False)
    assert updated.upgrade_notice() == ""
    # Reading them wrote nothing.
    assert {key: db.kv_get(key, None) for key in kept} == kept
    assert [db.kv_get(switch_key(name), None) for name in guard_store_mod.SWITCHES] == [None] * 4


@pytest.mark.parametrize("kept", [None, "", 0, "off", [], {}])
def test_only_a_plain_no_is_off(switches: GuardStore, kept: object) -> None:
    switches._db.kv_set(switch_key("one"), kept, now=1)
    assert switches.switch_enabled("one") is True


# ── the window's requests ───────────────────────────────────────────────────

async def test_the_window_reads_and_sets_them(switches: GuardStore) -> None:
    assert (await ws("guard.status"))["switches"] == {"one": True, "two": True}
    assert (await ws("guard.set_switch", {"name": "one", "enabled": False}))["ok"] is True
    status = await ws("guard.status")
    assert status["switches"] == {"one": False, "two": True}
    assert status["enabled"] is True and status["commands_enabled"] is True


@pytest.mark.parametrize("payload", [
    {"name": "one", "enabled": "no"}, {"name": "one"}, {"name": "one", "enabled": 0},
    {"name": "three", "enabled": False}, {"name": "enabled", "enabled": False}, {"enabled": False}, {},
])
async def test_what_is_no_switch_is_refused(switches: GuardStore, payload: dict) -> None:
    assert (await ws("guard.set_switch", payload))["ok"] is False
    assert switches.switches() == {"one": True, "two": True} and switches.master_enabled() is True


async def test_the_status_answers_when_one_cannot_be_read(switches: GuardStore, monkeypatch) -> None:
    switches.set_enabled(False)
    monkeypatch.setattr(switches, "switch_enabled", broken)
    status = await ws("guard.status")
    assert status["ok"] is True and status["enabled"] is False
    assert status["switches"] == {"one": True, "two": True}


# ── what each one is registered with ────────────────────────────────────────

async def test_the_setting_reads_and_writes_the_switch(switches: GuardStore) -> None:
    setting = settings_registry._guard_switch("one")
    assert await setting.read() is True
    await setting.write(False)
    assert await setting.read() is False and runtime.switched_off("one")


def test_every_switch_is_a_setting_switched_as_guard_is() -> None:
    for key in map(switch_key, guard_store_mod.SWITCHES):
        spec = settings_registry.lookup(key)
        assert spec is not None, key
        assert (spec.tier, spec.type, spec.default, spec.category) == ("b", "bool", True, "security"), key
        assert spec.label_key and key in settings_registry.NAMES, key
        assert key in settings_changes.MAIN_WINDOW_ONLY and key in settings_changes.NEVER_FROM_A_CHAT, key
        assert not mobile_settings.phone_decidable(key), key


#: Settings of Guard's that a chat may change, each put here on purpose.
FROM_A_CHAT_TOO = {"guard.allow_prefixes"}


def test_every_guard_setting_says_where_it_is_changed() -> None:
    """A new one is in neither place until someone decides, and fails here."""
    only_here = set(settings_changes.NEVER_FROM_A_CHAT)
    assert only_here == set(settings_changes.MAIN_WINDOW_ONLY)
    assert not only_here & FROM_A_CHAT_TOO
    guards = {spec.key for spec in settings_registry.specs()
              if (spec.key.startswith("guard.") or spec.category == "security") and spec.tier != "c"}
    assert guards == only_here | FROM_A_CHAT_TOO
