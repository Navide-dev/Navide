"""One login per claude account: the profiles store records who owns the
real ~/.claude, the vault points every account at its one login, sign-in
lands there, and the startup migration folds every older copy into it.

Fake ``security`` runner, tmp homes and fake logins built at runtime only —
never the user's Keychain or a real token."""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path

import pytest

from agent_team_backend import claude_login_migration as mig
from agent_team_backend.credential_vault import (
    CLAUDE_LIVE_KEYCHAIN_SERVICE,
    DEFAULT_SLOT_ID,
    CredentialVault,
    LiveCredentials,
    claude_login_freshness,
    legacy_claude_keychain_service,
)
from agent_team_backend.profiles_store import CliProfilesStore, HomeOwnerError
from tests.test_credential_vault import FakeSecurity

DAY_MS = 24 * 3600 * 1000.0
NOW_MS = 1_800_000_000_000.0


def _login(tag: str, *, ends_in_days: float | None = 20, taken_days_ago: float = 0, wiped: bool = False) -> str:
    """A fake claude credentials blob; the token text is assembled here."""
    oauth: dict = {
        "accessToken": "" if wiped else "fake-at-" + tag,
        "refreshToken": "" if wiped else "fake-rt-" + tag,
        "expiresAt": NOW_MS - taken_days_ago * DAY_MS + 8 * 3600 * 1000.0,
    }
    if ends_in_days is not None:
        oauth["refreshTokenExpiresAt"] = NOW_MS + ends_in_days * DAY_MS
    return json.dumps({"claudeAiOauth": oauth}, separators=(",", ":"))


class FakeTmutil:
    """Stands in for ``tmutil``: the Time Machine exclusion is a real system
    setting, never touched by tests."""

    def __init__(self, can_exclude: bool = True) -> None:
        self.excluded: set[str] = set()
        self.can_exclude = can_exclude
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str]) -> tuple[int, str]:
        self.calls.append(list(args))
        verb, path = args
        if verb == "addexclusion" and self.can_exclude:
            self.excluded.add(path)
        if verb == "isexcluded":
            return 0, ("[Excluded]    " if path in self.excluded else "[Included]    ") + path
        return 0, ""


@pytest.fixture(autouse=True)
def tm(monkeypatch) -> FakeTmutil:
    fake = FakeTmutil()
    monkeypatch.setattr(mig, "_tmutil", fake)
    return fake


def _account(email: str) -> dict:
    return {"emailAddress": email}


def _setup(tmp_path: Path, platform: str = "darwin"):
    sec = FakeSecurity()
    store = CliProfilesStore(
        path=tmp_path / "data" / "cli-profiles.json",
        profiles_root=tmp_path / "root",
    )
    vault = CredentialVault(
        root=tmp_path / "root",
        real_home=tmp_path / "home",
        security_runner=sec,
        platform=platform,
        home_owner=store.get_home_owner,
    )
    (tmp_path / "home" / ".claude").mkdir(parents=True)
    (tmp_path / "home" / ".claude.json").write_text(json.dumps({"theme": "dark"}), encoding="utf-8")
    return vault, store, sec


def _new(store: CliProfilesStore, name: str) -> str:
    return str(store.create(agent_key="claude", name=name)["id"])


def _put_slot(vault, sec, slot, secret, email):
    sec.items[f"Navide CLI account claude-{slot}"] = secret
    d = vault.slot_dir("claude", slot)
    d.mkdir(parents=True, exist_ok=True)
    (d / "oauth-account.json").write_text(json.dumps(_account(email)), encoding="utf-8")


def _put_dir(vault, sec, slot, secret, email):
    directory = vault.account_dir_path(slot)
    directory.mkdir(parents=True, exist_ok=True)
    sec.items[legacy_claude_keychain_service(directory)] = secret
    (directory / ".claude.json").write_text(
        json.dumps({"oauthAccount": _account(email)}), encoding="utf-8"
    )


def _put_live(tmp_path, sec, secret, email):
    sec.items[CLAUDE_LIVE_KEYCHAIN_SERVICE] = secret
    (tmp_path / "home" / ".claude.json").write_text(
        json.dumps({"theme": "dark", "oauthAccount": _account(email)}), encoding="utf-8"
    )


def _run(vault, store):
    return {r.slot_id: r for r in mig.migrate(vault, store, now_ms=NOW_MS)}


# ---- store + vault interface ----


def test_home_owner_defaults_to_the_builtin_default_and_is_persisted(tmp_path: Path) -> None:
    vault, store, _ = _setup(tmp_path)
    assert store.get_home_owner("claude") == DEFAULT_SLOT_ID
    pid = _new(store, "A")
    store.set_home_owner("claude", pid)
    assert store.get_home_owner("claude") == pid
    assert store.list()["homeOwners"] == {"claude": pid}
    with pytest.raises(KeyError):
        store.set_home_owner("claude", "nope")


def test_claude_config_dir_follows_the_recorded_owner(tmp_path: Path) -> None:
    vault, store, _ = _setup(tmp_path)
    pid = _new(store, "A")
    real = tmp_path / "home" / ".claude"
    assert vault.claude_config_dir(DEFAULT_SLOT_ID) == real
    assert vault.claude_config_dir("") == real
    assert vault.claude_config_dir(pid) == vault.account_dir_path(pid)
    store.set_home_owner("claude", pid)
    assert vault.claude_config_dir(pid) == real
    default_dir = vault.claude_config_dir(DEFAULT_SLOT_ID)
    assert default_dir == vault.account_dir_path(DEFAULT_SLOT_ID)
    assert default_dir.parent == vault.slot_dir("claude", DEFAULT_SLOT_ID)


def test_spawn_env_of_the_home_owner_removes_config_dir(tmp_path: Path) -> None:
    vault, store, _ = _setup(tmp_path)
    pid = _new(store, "A")
    store.set_home_owner("claude", pid)
    env_set, env_remove = vault.claude_spawn_env(pid)
    assert env_set == {}
    assert "CLAUDE_CONFIG_DIR" in env_remove
    env_set, _ = vault.claude_spawn_env(DEFAULT_SLOT_ID)
    assert env_set["CLAUDE_CONFIG_DIR"] == os.fspath(vault.account_dir_path(DEFAULT_SLOT_ID))
    assert vault.account_dir_path(DEFAULT_SLOT_ID).is_dir()


def test_sign_in_lands_in_the_accounts_one_login_without_a_login_home(tmp_path: Path) -> None:
    vault, store, _ = _setup(tmp_path)
    pid = _new(store, "A")
    env_set, _ = vault.login_spawn_env("claude", pid)
    assert env_set == {"CLAUDE_CONFIG_DIR": os.fspath(vault.account_dir_path(pid))}
    assert not vault.login_home_path("claude", pid).exists()
    assert not vault.login_pending("claude", pid)


def test_after_migration_no_claude_login_is_copied_to_a_slot_or_to_live(tmp_path: Path) -> None:
    vault, store, sec = _setup(tmp_path)
    a, b = _new(store, "A"), _new(store, "B")
    store.set_default("claude", a)
    _put_live(tmp_path, sec, _login("a"), "a@example.com")
    _put_dir(vault, sec, b, _login("b"), "b@example.com")
    _run(vault, store)
    before = dict(sec.items)
    vault.switch("claude", a, b)  # what the old switch path still calls
    assert sec.items == before
    assert vault.read_slot("claude", b).secret == _login("b")
    assert vault.read_slot("claude", a).secret == _login("a")
    assert vault.identity("claude", b)["signedIn"] is True


# ---- the migration ----


def test_freshness_orders_by_hard_limit_then_acquisition() -> None:
    older = claude_login_freshness(_login("x", ends_in_days=10))
    newer = claude_login_freshness(_login("y", ends_in_days=20))
    assert newer > older
    early = claude_login_freshness(_login("x", taken_days_ago=2))
    late = claude_login_freshness(_login("y", taken_days_ago=1))
    assert late > early
    assert claude_login_freshness('{"claudeAiOauth": {"accessToken": "t"}}') is None


def test_report_scenario(tmp_path: Path) -> None:
    """The five accounts of the plan's section 4, in fake form."""
    vault, store, sec = _setup(tmp_path)
    a10, a13, a5, a12, a14 = (_new(store, n) for n in ("Account 10", "Account 13", "Account 5", "Account 12", "Account 14"))
    store.set_default("claude", a10)
    # Default: its original login parked in the slot.
    _put_slot(vault, sec, DEFAULT_SLOT_ID, _login("def", ends_in_days=15), "def@example.com")
    # Account 10: live valid, its dir wiped, its slot older.
    _put_live(tmp_path, sec, _login("10", ends_in_days=19), "ten@example.com")
    _put_dir(vault, sec, a10, _login("10old", wiped=True), "ten@example.com")
    _put_slot(vault, sec, a10, _login("10slot", ends_in_days=3), "ten@example.com")
    # Account 13: dir valid and newer than its slot.
    _put_dir(vault, sec, a13, _login("13", ends_in_days=22), "13@example.com")
    _put_slot(vault, sec, a13, _login("13slot", ends_in_days=5), "13@example.com")
    # Account 5 / 12: dir wiped, slot valid.
    _put_dir(vault, sec, a5, _login("5old", wiped=True), "5@example.com")
    _put_slot(vault, sec, a5, _login("5", ends_in_days=17), "5@example.com")
    _put_dir(vault, sec, a12, _login("12old", wiped=True), "12@example.com")
    _put_slot(vault, sec, a12, _login("12", ends_in_days=21), "12@example.com")
    # Account 14: both dead.
    _put_dir(vault, sec, a14, _login("14old", wiped=True), "14@example.com")
    _put_slot(vault, sec, a14, _login("14", ends_in_days=-1), "14@example.com")

    results = _run(vault, store)

    assert store.get_home_owner("claude") == a10
    assert vault.claude_single_login()
    assert results[a10].action == mig.KEPT and results[a10].owns_home
    assert sorted(results[a10].removed) == ["old-config-dir", "slot"]
    assert sec.items[CLAUDE_LIVE_KEYCHAIN_SERVICE] == _login("10", ends_in_days=19)
    assert results[a13].action == mig.KEPT and results[a13].removed == ["slot"]
    for slot, tag, days in ((a5, "5", 17), (a12, "12", 21), (DEFAULT_SLOT_ID, "def", 15)):
        assert results[slot].action == mig.PROMOTED, slot
        assert vault.read_claude_login(slot).secret == _login(tag, ends_in_days=days)
        assert results[slot].removed == ["slot"]
    assert vault.account_dir_identity(DEFAULT_SLOT_ID) == _account("def@example.com")
    assert results[a14].action == mig.NEEDS_LOGIN
    assert results[a14].removed == ["slot"]
    # No Navide slot copy is left anywhere.
    assert not [k for k in sec.items if k.startswith("Navide CLI account claude-")]
    # Every removed copy (and every replaced login) was backed up.
    backups = list(mig.backup_dir(vault).iterdir())
    # A10: old dir + slot; A13: slot; A5, A12: replaced dir + slot; Default: slot; A14: slot.
    assert len(backups) == 2 + 1 + 2 + 2 + 1 + 1
    if os.name != "nt":
        assert all((p.stat().st_mode & 0o777) == 0o600 for p in backups)
        assert (mig.backup_dir(vault).stat().st_mode & 0o777) == 0o700


def test_migration_is_idempotent(tmp_path: Path) -> None:
    vault, store, sec = _setup(tmp_path)
    a, b = _new(store, "A"), _new(store, "B")
    store.set_default("claude", a)
    _put_live(tmp_path, sec, _login("a"), "a@example.com")
    _put_slot(vault, sec, b, _login("b"), "b@example.com")
    _run(vault, store)
    after_first = dict(sec.items)
    store_first = store.list()
    # With and without the done marker, a second pass changes nothing.
    assert mig.migrate(vault, store, now_ms=NOW_MS) == []
    vault.slot_dir("claude", mig.DONE_MARKER).unlink()
    again = _run(vault, store)
    assert sec.items == after_first
    assert store.list() == store_first
    assert all(r.action in (mig.KEPT, mig.NO_LOGIN) and not r.removed for r in again.values())


def test_an_older_copy_never_replaces_a_newer_login(tmp_path: Path) -> None:
    vault, store, sec = _setup(tmp_path)
    b = _new(store, "B")
    _put_dir(vault, sec, b, _login("new", ends_in_days=25), "b@example.com")
    _put_slot(vault, sec, b, _login("old", ends_in_days=9), "b@example.com")
    results = _run(vault, store)
    assert results[b].action == mig.KEPT
    assert vault.read_claude_login(b).secret == _login("new", ends_in_days=25)


def test_a_copy_that_cannot_be_ordered_or_names_another_account_is_kept(tmp_path: Path) -> None:
    vault, store, sec = _setup(tmp_path)
    b, c = _new(store, "B"), _new(store, "C")
    _put_dir(vault, sec, b, _login("b", ends_in_days=10), "b@example.com")
    undated = json.dumps({"claudeAiOauth": {"accessToken": "fake-" + "at", "refreshToken": "fake-" + "rt"}})
    _put_slot(vault, sec, b, undated, "b@example.com")
    _put_dir(vault, sec, c, _login("c", wiped=True), "c@example.com")
    _put_slot(vault, sec, c, _login("x", ends_in_days=30), "someone-else@example.com")
    results = _run(vault, store)
    assert results[b].action == mig.UNDECIDED and results[b].kept == ["slot"]
    assert results[c].action == mig.UNDECIDED and results[c].kept == ["slot"]
    assert vault.read_claude_slot_copy(c).secret == _login("x", ends_in_days=30)
    assert vault.read_claude_login(c).secret == _login("c", wiped=True)
    # Something undecided: the next startup looks again.
    assert not vault.slot_dir("claude", mig.DONE_MARKER).exists()


def test_a_leftover_login_home_is_folded_in(tmp_path: Path) -> None:
    vault, store, sec = _setup(tmp_path)
    b = _new(store, "B")
    home = vault.login_home_path("claude", b)
    home.mkdir(parents=True)
    sec.items[legacy_claude_keychain_service(home)] = _login("fresh", ends_in_days=29)
    (home / ".claude.json").write_text(json.dumps({"oauthAccount": _account("b@example.com")}), encoding="utf-8")
    _put_slot(vault, sec, b, _login("old", ends_in_days=4), "b@example.com")
    results = _run(vault, store)
    assert results[b].action == mig.PROMOTED
    assert vault.read_claude_login(b).secret == _login("fresh", ends_in_days=29)
    assert not home.exists()
    assert sorted(results[b].removed) == ["login-home", "slot"]


def test_nothing_is_removed_when_the_login_does_not_read_back(tmp_path: Path, monkeypatch) -> None:
    vault, store, sec = _setup(tmp_path)
    b = _new(store, "B")
    _put_slot(vault, sec, b, _login("b"), "b@example.com")
    monkeypatch.setattr(vault, "write_claude_login", lambda *a, **k: None)
    results = _run(vault, store)
    assert results[b].action == mig.FAILED
    assert sec.items[f"Navide CLI account claude-{b}"] == _login("b")
    assert not vault.slot_dir("claude", mig.DONE_MARKER).exists()


def test_backups_older_than_seven_days_are_purged(tmp_path: Path) -> None:
    vault, store, sec = _setup(tmp_path)
    b = _new(store, "B")
    _put_dir(vault, sec, b, _login("b", ends_in_days=20), "b@example.com")
    _put_slot(vault, sec, b, _login("old", ends_in_days=2), "b@example.com")
    _run(vault, store)
    assert len(list(mig.backup_dir(vault).iterdir())) == 1
    assert mig.purge_backups(vault, now=time.time() + 6 * 24 * 3600) == 0
    assert mig.purge_backups(vault, now=time.time() + 7 * 24 * 3600 + 1) == 1
    assert list(mig.backup_dir(vault).iterdir()) == []


def test_file_platform(tmp_path: Path) -> None:
    vault, store, _ = _setup(tmp_path, platform="linux")
    b = _new(store, "B")
    slot = vault.slot_dir("claude", b)
    slot.mkdir(parents=True)
    from agent_team_backend.credential_vault import _SLOT_FILES, _write_private

    _write_private(slot / _SLOT_FILES["claude"], _login("b"))
    results = _run(vault, store)
    assert results[b].action == mig.PROMOTED
    assert (vault.account_dir_path(b) / ".credentials.json").read_text(encoding="utf-8") == _login("b")
    assert not (slot / _SLOT_FILES["claude"]).exists()


def test_the_promoted_login_is_plain_where_the_vault_wraps_its_own_files(tmp_path: Path, monkeypatch) -> None:
    """Windows wraps the vault's own files (DPAPI); the account dir's
    ``.credentials.json`` is Claude Code's, so it must stay plain. Simulated
    here on every OS: on Windows CI the wrapped write failed the migration."""
    from agent_team_backend import credential_vault as cv

    # The fake wrap replaces the platform's own rather than stacking on it:
    # on Windows the real write_private would DPAPI-wrap the fake bytes too.
    # write_private_plain (what the CLI's files go through) stays real, so on
    # Windows the final assertion checks the shipped plain writer.
    magic = b"WRAPPED\0"
    real_plain = cv.secret_files.write_private_plain
    monkeypatch.setattr(cv.secret_files, "write_private", lambda path, data: real_plain(path, magic + data))
    monkeypatch.setattr(cv.secret_files, "read_private",
                        lambda path: (lambda raw: raw[len(magic):] if raw.startswith(magic) else raw)(path.read_bytes()))
    vault, store, _ = _setup(tmp_path, platform="linux")
    b = _new(store, "B")
    slot = vault.slot_dir("claude", b)
    slot.mkdir(parents=True)
    cv._write_private(slot / cv._SLOT_FILES["claude"], _login("b"))
    assert (slot / cv._SLOT_FILES["claude"]).read_bytes().startswith(magic)
    results = _run(vault, store)
    assert results[b].action == mig.PROMOTED
    assert (vault.account_dir_path(b) / ".credentials.json").read_text(encoding="utf-8") == _login("b")


def test_startup_hook_never_raises_and_tells_accounts_needing_login(tmp_path: Path, monkeypatch) -> None:
    vault, store, sec = _setup(tmp_path)
    b = _new(store, "B")
    _put_slot(vault, sec, b, _login("b", ends_in_days=-2), "b@example.com")
    told: list[tuple] = []

    async def fake_report(kind, subject, status, label="", **_):
        told.append((kind, subject, status, label))

    from agent_team_backend import identity_notice

    monkeypatch.setattr(identity_notice, "report", fake_report)
    monkeypatch.setattr(mig, "_now_ms", lambda: NOW_MS)
    results = asyncio.run(mig.run_at_startup(vault, store))
    assert {r.slot_id: r.action for r in results}[b] == mig.NEEDS_LOGIN
    assert ("cli", f"claude:{b}", identity_notice.NEEDS_LOGIN, "B") in told

    def boom(*_a, **_k):
        raise RuntimeError("store unavailable")

    monkeypatch.setattr(mig, "migrate", boom)
    announced: list = []

    async def fake_fail(accounts):
        announced.append(accounts)

    monkeypatch.setattr(mig, "_announce_failure", fake_fail)
    assert asyncio.run(mig.run_at_startup(vault, store)) == []
    assert announced == [[]]


def test_no_token_reaches_the_log(tmp_path: Path, caplog) -> None:
    vault, store, sec = _setup(tmp_path)
    b = _new(store, "B")
    _put_slot(vault, sec, b, _login("b"), "b@example.com")
    with caplog.at_level("DEBUG"):
        asyncio.run(mig.run_at_startup(vault, store))
    assert "fake-rt-" not in caplog.text and "fake-at-" not in caplog.text


# ---- backups stay on this machine ----


def test_backup_folder_is_excluded_from_time_machine_before_any_write(tmp_path: Path, tm) -> None:
    vault, store, sec = _setup(tmp_path)
    b = _new(store, "B")
    _put_dir(vault, sec, b, _login("b", ends_in_days=20), "b@example.com")
    _put_slot(vault, sec, b, _login("old", ends_in_days=2), "b@example.com")
    _run(vault, store)
    real = os.path.realpath(mig.backup_dir(vault))
    assert real in tm.excluded
    assert ["addexclusion", real] in tm.calls


def test_nothing_is_removed_when_the_backups_cannot_be_kept_local(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(mig, "_tmutil", FakeTmutil(can_exclude=False))
    vault, store, sec = _setup(tmp_path)
    b = _new(store, "B")
    _put_dir(vault, sec, b, _login("b", ends_in_days=20), "b@example.com")
    _put_slot(vault, sec, b, _login("old", ends_in_days=2), "b@example.com")
    results = _run(vault, store)
    assert results[b].action == mig.FAILED
    assert sec.items[f"Navide CLI account claude-{b}"] == _login("old", ends_in_days=2)
    assert list(mig.backup_dir(vault).iterdir()) == []


def test_backups_never_land_in_a_synced_folder(tmp_path: Path) -> None:
    vault, store, sec = _setup(tmp_path, platform="linux")
    icloud = tmp_path / "home" / "Library" / "Mobile Documents" / "x"
    icloud.mkdir(parents=True)
    vault.slot_dir("claude", "").mkdir(parents=True, exist_ok=True)
    os.symlink(icloud, mig.backup_dir(vault))
    with pytest.raises(mig.BackupNotLocal):
        mig._backup(vault, "b", "slot", LiveCredentials(secret=_login("b")))
    assert list(icloud.iterdir()) == []


def test_purge_runs_at_every_start_and_repeats_safely(tmp_path: Path) -> None:
    vault, store, _ = _setup(tmp_path)
    assert mig.purge_backups(vault) == 0  # no folder yet
    mig._backup(vault, "b", "slot", LiveCredentials(secret=_login("b")))
    old = mig.backup_dir(vault) / f"{int((time.time() - 8 * 24 * 3600) * 1e9)}-b-slot.json"
    old.write_text("{}", encoding="utf-8")
    vault.slot_dir("claude", mig.DONE_MARKER).touch()  # migration long done
    asyncio.run(mig.run_at_startup(vault, store))
    assert not old.exists()
    assert len(list(mig.backup_dir(vault).iterdir())) == 1
    assert mig.purge_backups(vault) == 0
    assert mig.purge_backups(vault) == 0


# ---- deleting the account that owns ~/.claude ----


def _owner_setup(tmp_path: Path, *, default_login: bool):
    vault, store, sec = _setup(tmp_path)
    a = _new(store, "A")
    store.set_default("claude", a)
    _put_live(tmp_path, sec, _login("a"), "a@example.com")
    if default_login:
        _put_slot(vault, sec, DEFAULT_SLOT_ID, _login("def"), "def@example.com")
    _run(vault, store)
    assert store.get_home_owner("claude") == a
    return vault, store, sec, a


def test_the_home_owner_cannot_be_deleted_before_its_home_moves(tmp_path: Path) -> None:
    vault, store, sec, a = _owner_setup(tmp_path, default_login=True)
    with pytest.raises(HomeOwnerError):
        store.delete(a)
    assert store.get(a) is not None
    assert sec.items[CLAUDE_LIVE_KEYCHAIN_SERVICE] == _login("a")


def test_deleting_the_home_owner_hands_home_to_default_with_its_login(tmp_path: Path) -> None:
    vault, store, sec, a = _owner_setup(tmp_path, default_login=True)
    default_dir = vault.account_dir_path(DEFAULT_SLOT_ID)
    assert mig.release_claude_home(vault, store, a) is True
    assert store.get_home_owner("claude") == DEFAULT_SLOT_ID
    assert vault.claude_config_dir(DEFAULT_SLOT_ID) == tmp_path / "home" / ".claude"
    assert sec.items[CLAUDE_LIVE_KEYCHAIN_SERVICE] == _login("def")
    live_json = json.loads((tmp_path / "home" / ".claude.json").read_text(encoding="utf-8"))
    assert live_json["oauthAccount"] == _account("def@example.com")
    assert legacy_claude_keychain_service(default_dir) not in sec.items
    assert any("-home-on-delete" in p.name for p in mig.backup_dir(vault).iterdir())
    store.delete(a)
    assert store.get(a) is None
    # Second call: nothing left to move.
    assert mig.release_claude_home(vault, store, DEFAULT_SLOT_ID) is False


def test_deleting_the_home_owner_without_a_default_login_signs_home_out(tmp_path: Path) -> None:
    vault, store, sec, a = _owner_setup(tmp_path, default_login=False)
    assert mig.release_claude_home(vault, store, a) is True
    assert CLAUDE_LIVE_KEYCHAIN_SERVICE not in sec.items
    assert "oauthAccount" not in json.loads((tmp_path / "home" / ".claude.json").read_text(encoding="utf-8"))
    assert store.get_home_owner("claude") == DEFAULT_SLOT_ID
    store.delete(a)


def test_a_failed_move_keeps_the_owner_and_the_account(tmp_path: Path, monkeypatch) -> None:
    vault, store, sec, a = _owner_setup(tmp_path, default_login=True)
    monkeypatch.setattr(mig, "_tmutil", FakeTmutil(can_exclude=False))
    with pytest.raises(mig.BackupNotLocal):
        mig.release_claude_home(vault, store, a)
    assert store.get_home_owner("claude") == a
    assert sec.items[CLAUDE_LIVE_KEYCHAIN_SERVICE] == _login("a")
    with pytest.raises(HomeOwnerError):
        store.delete(a)


def test_clearing_default_never_touches_the_home_owners_login(tmp_path: Path) -> None:
    vault, store, sec, a = _owner_setup(tmp_path, default_login=True)
    vault.clear_claude_login(DEFAULT_SLOT_ID)
    assert sec.items[CLAUDE_LIVE_KEYCHAIN_SERVICE] == _login("a")
    assert vault.read_claude_login(DEFAULT_SLOT_ID).secret is None


class _LineLimitedSecurity(FakeSecurity):
    """FakeSecurity plus the real tool's two size behaviours: a `security -i`
    line past 4095 bytes fails, and ``-X`` takes a hex-encoded value."""

    def __call__(self, args: list[str], input_text: str | None = None) -> tuple[int, str]:
        if args == ["-i"] and len((input_text or "").rstrip("\n").encode()) > 4095:
            self.calls.append(list(args))
            return 1, "line too long"
        if args and args[0] == "add-generic-password" and "-X" in args:
            self.calls.append(list(args))
            value = bytes.fromhex(args[args.index("-X") + 1]).decode()
            self.items[args[args.index("-s") + 1]] = value
            return 0, ""
        return super().__call__(args, input_text)


def test_a_login_past_the_security_line_migrates_whole(tmp_path: Path) -> None:
    """Claude Code reads an account dir's item verbatim, so a login longer
    than one `security -i` line goes on the argv, hex-encoded (the second
    allowed caller, commander decision 2026-12-16), instead of failing."""
    vault, store, _ = _setup(tmp_path)
    sec = _LineLimitedSecurity()
    vault._security = sec
    a, b = _new(store, "A"), _new(store, "B")
    store.set_default("claude", a)
    _put_live(tmp_path, sec, _login("a"), "a@example.com")
    oauth = json.loads(_login("b"))
    oauth["claudeAiOauth"]["scopes"] = ["fake-scope-" + str(i) * 40 for i in range(120)]
    huge = json.dumps(oauth, separators=(",", ":"))
    assert len(huge.encode()) > 4096
    vault.write_slot("claude", b, LiveCredentials(secret=huge))
    vault.slot_dir("claude", b).mkdir(parents=True, exist_ok=True)
    (vault.slot_dir("claude", b) / "oauth-account.json").write_text(
        json.dumps(_account("b@example.com")), encoding="utf-8"
    )

    results = _run(vault, store)

    assert results[b].action == mig.PROMOTED
    service = legacy_claude_keychain_service(vault.account_dir_path(b))
    assert sec.items[service] == huge
    assert any("-X" in call and call[call.index("-s") + 1] == service for call in sec.calls)
    assert vault.read_slot("claude", b).secret == huge
