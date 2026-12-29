"""A sign-in on the built-in Default while another account is active never
writes the login that active account runs on, and nothing that watches the
real home turns it into a switch. Every login here is a fake built at runtime;
HOME is a temp dir and no Keychain is reached (linux platform, no-op runner)."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import time
from pathlib import Path

import pytest

from agent_team_backend import account_home_migration, app, credential_watcher, usage_service, ws_handlers
from agent_team_backend.credential_vault import (
    CLAUDE_LIVE_KEYCHAIN_SERVICE,
    DEFAULT_SLOT_ID,
    CredentialVault,
    CredentialVaultError,
    LiveCredentials,
)
from agent_team_backend.profiles_store import CliProfilesStore

DEFAULT = DEFAULT_SLOT_ID


def _claude_login(name: str) -> str:
    return json.dumps({"claudeAiOauth": {"accessToken": "fake-" + name, "refreshToken": "fake-r-" + name,
                                         "expiresAt": 4102444800000}})


def _claude_account(name: str) -> str:
    return json.dumps({"oauthAccount": {"emailAddress": f"{name}@example.test", "accountUuid": "uuid-" + name}})


def _codex_auth(name: str) -> str:
    claims = base64.urlsafe_b64encode(json.dumps({"email": f"{name}@example.test"}).encode()).decode().rstrip("=")
    return json.dumps({"tokens": {"access_token": "fake-" + name, "id_token": ".".join(("hdr", claims, "sig")),
                                  "account_id": name}})


@pytest.fixture
def layout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    root = tmp_path / "root"
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    store = CliProfilesStore(path=tmp_path / "cli-profiles.json", profiles_root=root)
    vault = CredentialVault(
        root=root, real_home=home, security_runner=lambda args, input_text=None: (44, ""),
        platform="linux", home_owner=store.get_home_owner,
    )
    monkeypatch.setattr(app, "credential_vault", vault)
    monkeypatch.setattr(app, "cli_profiles_store", store)
    return vault, store, home


def _claude_files(vault: CredentialVault, home: Path, slot: str) -> tuple[Path, Path]:
    """(credential file, account file) of the account's one login."""
    config_dir = vault.claude_config_dir(slot)
    account = home / ".claude.json" if vault.claude_owns_home(slot) else config_dir / ".claude.json"
    return config_dir / ".credentials.json", account


def _claude_accounts(
    vault: CredentialVault, store: CliProfilesStore, home: Path, *, default_owns_home: bool,
    single_login: bool = True,
):
    """An active account signed in where it runs; the Default empty."""
    active = store.create(agent_key="claude", name="Active")["id"]
    store.set_default("claude", active)
    if not default_owns_home:
        store.set_home_owner("claude", active)
    if single_login:
        vault.claude_single_login_marker().parent.mkdir(parents=True, exist_ok=True)
        vault.claude_single_login_marker().touch()
    active_cred, active_acct = _claude_files(vault, home, active)
    active_cred.parent.mkdir(parents=True, exist_ok=True)
    active_cred.write_text(_claude_login("active"))
    active_acct.write_text(_claude_account("active"))
    return active, active_cred, active_acct


def test_claude_default_before_one_login_per_account_keeps_the_switch_first_flow(layout) -> None:
    """Before the one-login-per-account layout ~/.claude is the live login
    the watcher follows: a sign-in there would make the Default active, so no
    isolated sign-in is offered while the Default owns it."""
    vault, store, home = layout
    _claude_accounts(vault, store, home, default_owns_home=True, single_login=False)

    assert ws_handlers._default_sign_in_isolated("claude") is False


def test_claude_login_outside_navide_updates_only_the_default_card(layout) -> None:
    """(a) with one login per account: a `claude /login` run outside Navide
    lands in ~/.claude, the Default's own dir. Its card reads signed in; the
    active account, its login and every other account stay as they were —
    Navide no longer follows that login by switching to it."""
    vault, store, home = layout
    active, active_cred, active_acct = _claude_accounts(vault, store, home, default_owns_home=True)
    before = (active_cred.read_bytes(), active_acct.read_bytes())
    assert ws_handlers._profile_account_view()["identities"]["claude"][DEFAULT]["signedIn"] is False

    (home / ".claude" / ".credentials.json").write_text(_claude_login("outside"))
    (home / ".claude.json").write_text(_claude_account("outside"))
    credential_watcher._align_unless_signing_in("claude")

    doc = store.list()
    assert doc["defaults"]["claude"] == active
    assert [p["id"] for p in doc["profiles"] if p["agentKey"] == "claude"] == [active]
    assert (active_cred.read_bytes(), active_acct.read_bytes()) == before
    rows = ws_handlers._profile_account_view()["identities"]["claude"]
    assert rows[DEFAULT]["signedIn"] is True
    assert rows[active]["signedIn"] is True


@pytest.mark.parametrize("default_owns_home", [True, False], ids=["a-default-owns-home", "b-other-owns-home"])
def test_claude_default_sign_in_never_touches_the_active_accounts_login(layout, default_owns_home: bool) -> None:
    vault, store, home = layout
    active, active_cred, active_acct = _claude_accounts(vault, store, home, default_owns_home=default_owns_home)
    assert ws_handlers._default_sign_in_isolated("claude") is True
    before = (active_cred.read_bytes(), active_acct.read_bytes())

    # The Default's sign-in pane env (what terminal.create hands claude).
    env_set, env_remove = vault.login_spawn_env("claude", DEFAULT)
    default_dir = Path(env_set["CLAUDE_CONFIG_DIR"]) if "CLAUDE_CONFIG_DIR" in env_set else home / ".claude"
    assert "CLAUDE_CONFIG_DIR" in env_remove or "CLAUDE_CONFIG_DIR" in env_set
    assert default_dir == vault.claude_config_dir(DEFAULT)
    assert default_dir != vault.claude_config_dir(active)
    # The Keychain item Claude Code writes on macOS differs from the active one's.
    default_service = vault.claude_login_service(DEFAULT)
    active_service = vault.claude_login_service(active)
    assert default_service != active_service
    if default_owns_home:
        # The Default's own dir is the real ~/.claude and its Keychain item
        # the unsuffixed one; the active account runs on neither.
        assert default_service == CLAUDE_LIVE_KEYCHAIN_SERVICE and default_dir == home / ".claude"
    else:
        assert active_service == CLAUDE_LIVE_KEYCHAIN_SERVICE and default_dir != home / ".claude"

    # Claude Code completes the Default's sign-in where it was pointed.
    default_cred, default_acct = _claude_files(vault, home, DEFAULT)
    default_cred.write_text(_claude_login("default"))
    default_acct.write_text(_claude_account("default"))

    assert (active_cred.read_bytes(), active_acct.read_bytes()) == before
    # The real-home watcher's reaction to that write moves nothing.
    credential_watcher._align_unless_signing_in("claude")
    doc = store.list()
    assert doc["defaults"]["claude"] == active
    assert [p["id"] for p in doc["profiles"] if p["agentKey"] == "claude"] == [active]
    assert vault.claude_signed_in(DEFAULT) and vault.claude_signed_in(active)


def _kimi_auth(name: str) -> str:
    return json.dumps({"access_token": "fake-" + name, "expires_at": 4102444800})


@pytest.mark.parametrize(("agent_key", "auth", "env_var", "live_rel", "link_rel"), [
    # codex links the login file; kimi links its login folder.
    ("codex", _codex_auth, "CODEX_HOME", (".codex", "auth.json"), (".codex", "auth.json")),
    ("kimi", _kimi_auth, "KIMI_CODE_HOME", (".kimi-code", "credentials", "kimi-code.json"),
     (".kimi-code", "credentials")),
])
def test_account_home_default_sign_in_leaves_the_real_link_on_the_active_account(
    layout, monkeypatch: pytest.MonkeyPatch, agent_key: str, auth, env_var: str,
    live_rel: tuple[str, ...], link_rel: tuple[str, ...],
) -> None:
    """codex / kimi with a home per account: the real login entry is a link
    to the active account's login and stays one, pointing there."""
    vault, store, home = layout
    monkeypatch.setattr("agent_team_backend.credential_vault.is_packaged_production_app", lambda: True)
    active = store.create(agent_key=agent_key, name="Active")["id"]
    vault.write_live(agent_key, LiveCredentials(secret=auth("active")))
    store.set_default(agent_key, active)
    account_home_migration.migrate(vault, store, agent_key)
    assert vault.account_home_single_login(agent_key)
    live = home.joinpath(*live_rel)
    link = home.joinpath(*link_rel)
    active_file = vault.account_home_secret_path(agent_key, active)
    link_target = link.resolve()
    assert link.is_symlink() and live.resolve() == active_file.resolve()
    assert ws_handlers._default_sign_in_isolated(agent_key) is True
    before = active_file.read_bytes()

    env_set, _ = vault.login_spawn_env(agent_key, DEFAULT)
    default_home = Path(env_set[env_var])
    assert default_home == vault.account_home_path(agent_key, DEFAULT)
    assert not live.resolve().is_relative_to(default_home.resolve())
    # The CLI completes the Default's sign-in in that home.
    default_file = vault.account_home_secret_path(agent_key, DEFAULT)
    default_file.parent.mkdir(parents=True, exist_ok=True)
    default_file.write_text(auth("default"))

    assert link.is_symlink() and link.resolve() == link_target
    assert live.resolve() == active_file.resolve()
    assert active_file.read_bytes() == before
    credential_watcher._align_unless_signing_in(agent_key)
    assert store.list()["defaults"][agent_key] == active


# ── A claude sign-in is done when the login is a new one ────────────────────


def _login_until(days: float | None, tokens: str = "old") -> str:
    """A fake claude login whose sign-in ends in ``days`` (None: does not say)."""
    login = json.loads(_claude_login(tokens))
    if days is not None:
        login["claudeAiOauth"]["refreshTokenExpiresAt"] = round((time.time() + days * 86400) * 1000)
    return json.dumps(login)


class _SignIn:
    """A sign-in pane on one claude account: what it wrote, and what the
    window was told (which closes the pane)."""

    def __init__(self, vault: CredentialVault, home: Path, slot: str) -> None:
        self.vault, self.slot = vault, slot
        self.login, self.account = _claude_files(vault, home, slot)
        self.login.parent.mkdir(parents=True, exist_ok=True)
        self.looks = 0
        self.told: list[tuple[str, list[str], str]] = []

    def write(self, login: str, account: str = "active") -> None:
        self.account.write_text(_claude_account(account))
        self.login.write_text(login)

    async def looked(self, times: int = 4) -> None:
        """The watch read the login this many times more, or was done."""
        until = self.looks + times
        async with asyncio.timeout(5):
            while self.looks < until and not self.told:
                await asyncio.sleep(0.005)

    def start(self) -> asyncio.Task:
        usage_service.start_login_watch("claude", self.slot)
        return usage_service._login_watches[("claude-account-dir", self.slot)]


@pytest.fixture
async def sign_in(layout, monkeypatch: pytest.MonkeyPatch):
    """``sign_in(owns_home)``: the pane of an account that lives in its own
    folder, or in ~/.claude."""
    vault, store, home = layout
    monkeypatch.setattr(usage_service, "_get_credential_vault", lambda: vault)
    monkeypatch.setattr(usage_service, "LOGIN_WATCH_INTERVAL_SEC", 0.01)

    def pane(owns_home: bool = False) -> _SignIn:
        slot, _, _ = _claude_accounts(vault, store, home, default_owns_home=not owns_home)
        found = _SignIn(vault, home, slot)
        real = vault.claude_login_identity

        def looked(slot_id: str | None) -> dict | None:
            found.looks += 1  # the last thing a look reads
            return real(slot_id)

        async def told(reason: str, harvested_profile_ids: list[str], **_kw) -> None:
            found.told.append((reason, harvested_profile_ids, (real(slot) or {}).get("accountUuid")))

        monkeypatch.setattr(vault, "claude_login_identity", looked)
        monkeypatch.setattr(ws_handlers, "_broadcast_profiles_changed", told)
        return found

    yield pane
    for task in list(usage_service._login_watches.values()):
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


@pytest.mark.parametrize("owns_home", [False, True], ids=["own-folder", "home"])
async def test_signing_in_again_before_the_login_ends_waits_for_the_new_login(sign_in, owns_home: bool) -> None:
    pane = sign_in(owns_home)
    ends_soon = _login_until(3)
    pane.write(ends_soon)
    watch = pane.start()
    await pane.looked()
    assert pane.told == [], "the pane only just opened"

    renewed = json.loads(ends_soon)
    renewed["claudeAiOauth"].update(accessToken="fake-renewed", refreshToken="fake-r-renewed", expiresAt=4102444900000)
    pane.write(json.dumps(renewed))  # another pane of the account kept working
    await pane.looked()
    assert pane.told == []

    pane.write(_login_until(30, "new"))
    await asyncio.wait_for(watch, 5)
    assert pane.told == [("login-harvest", [pane.slot], "uuid-active")]


@pytest.mark.parametrize("days", [30, None], ids=["end-known", "end-unknown"])
async def test_signing_in_again_with_another_account_is_recognised(sign_in, days: float | None) -> None:
    pane = sign_in()
    pane.write(_login_until(days and 3))
    watch = pane.start()
    await pane.looked()
    assert pane.told == []

    pane.write(_login_until(days, "new"), account="other")
    await asyncio.wait_for(watch, 5)
    assert pane.told == [("login-harvest", [pane.slot], "uuid-other")]


async def test_the_account_recorded_after_the_login_is_the_one_told(sign_in, monkeypatch: pytest.MonkeyPatch) -> None:
    pane = sign_in()
    pane.write(_login_until(3))
    watch = pane.start()
    await pane.looked()

    look = pane.vault.claude_login_identity

    def records_late(slot_id: str | None) -> dict | None:
        identity = look(slot_id)
        if "fake-new" in pane.login.read_text():
            pane.account.write_text(_claude_account("other"))
        return identity

    monkeypatch.setattr(pane.vault, "claude_login_identity", records_late)
    pane.login.write_text(_login_until(30, "new"))
    await asyncio.wait_for(watch, 5)
    assert pane.told == [("login-harvest", [pane.slot], "uuid-other")]


@pytest.mark.parametrize("after", ["end-never-known", "end-known-only-now", "same-end"])
async def test_a_login_that_cannot_be_told_apart_leaves_the_pane_open(sign_in, after: str) -> None:
    pane = sign_in()
    before = _login_until(3 if after == "same-end" else None)
    pane.write(before)
    watch = pane.start()
    await pane.looked()

    if after == "same-end":
        pane.write(before.replace("fake-old", "fake-new"))
    else:
        pane.write(_login_until(30 if after == "end-known-only-now" else None, "new"))
    await pane.looked()
    assert pane.told == [] and not watch.done()


async def test_a_login_that_cannot_be_read_leaves_the_pane_open(sign_in, monkeypatch: pytest.MonkeyPatch) -> None:
    """Also when only the first look fails: what follows is the old login."""
    pane = sign_in()
    pane.write(_login_until(3))
    read, tries = pane.vault.read_claude_login, []

    def unreadable(slot_id: str, **kw):
        tries.append(slot_id)
        if len(tries) <= 3:
            raise CredentialVaultError("locked")
        return read(slot_id, **kw)

    monkeypatch.setattr(pane.vault, "read_claude_login", unreadable)
    watch = pane.start()
    await pane.looked()
    assert len(tries) > 3 and pane.told == [] and not watch.done()

    pane.write(_login_until(30, "new"))
    await asyncio.wait_for(watch, 5)
    assert len(pane.told) == 1


@pytest.mark.parametrize("before", ["past-its-end", "ended-by-claude", "signed-out", "new-account"])
async def test_a_sign_in_on_an_account_that_cannot_sign_in_ends_as_before(sign_in, before: str) -> None:
    """The ordinary sign-in: done as soon as the login works."""
    pane = sign_in()
    if before == "past-its-end":
        pane.write(_login_until(-1))
    elif before == "ended-by-claude":
        ended = json.loads(_login_until(3))
        ended["claudeAiOauth"]["loginEnded"] = "time_limit"
        pane.write(json.dumps(ended))
    else:
        pane.login.unlink()
        if before == "new-account":
            pane.account.unlink()
    watch = pane.start()
    await pane.looked()
    assert pane.told == []

    # Without an end too: it is not asked for here.
    pane.write(_login_until(None if before == "signed-out" else 30, "new"))
    await asyncio.wait_for(watch, 5)
    assert pane.told == [("login-harvest", [pane.slot], "uuid-active")]
