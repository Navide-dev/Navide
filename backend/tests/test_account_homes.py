"""One config home per codex / kimi account (account_home_migration,
account_homes): the migration needs no new sign-in, panes run on the home of
their own account side by side, and a switch moves no credential."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
import base64
import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

from agent_team_backend import (
    account_home_migration as migration,
    account_homes,
    api_key_accounts as ak,
    app,
    quota_failover,
    usage_service,
    ws_handlers,
)
from agent_team_backend.cli_vendors.codex import CodexHomeManager
from agent_team_backend.credential_vault import CredentialVault, CredentialVaultError, LiveCredentials
from agent_team_backend.profiles_store import CliProfilesStore
from agent_team_backend.db import Database
from agent_team_backend.quota_failover import QuotaFailoverService

DEFAULT = "__default__"


def _codex_auth(name: str) -> str:
    """A fake codex login, built at runtime (no token-shaped literal)."""
    claims = base64.urlsafe_b64encode(json.dumps({"email": f"{name}@example.test"}).encode()).decode().rstrip("=")
    id_token = ".".join(("hdr", claims, "sig"))
    return json.dumps({"tokens": {"access_token": "fake-" + name, "id_token": id_token, "account_id": name}})


def _kimi_auth(name: str) -> str:
    return json.dumps({"access_token": "fake-" + name, "expires_at": 4102444800})


@pytest.fixture
def layout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    root = tmp_path / "root"
    store = CliProfilesStore(path=tmp_path / "cli-profiles.json", profiles_root=root)
    vault = CredentialVault(
        root=root, real_home=tmp_path / "home",
        security_runner=lambda args, input_text=None: (44, ""),
        platform="linux", home_owner=store.get_home_owner,
    )
    monkeypatch.setattr(app, "credential_vault", vault)
    monkeypatch.setattr(app, "cli_profiles_store", store)
    # A manual switch moves the failover authority's epoch: a throwaway one,
    # so the process-wide service carries nothing into the next test.
    monkeypatch.setattr(app, "quota_failover", QuotaFailoverService(db=Database(tmp_path / "navide.db")))
    monkeypatch.setattr(ak, "_codex_system_config", lambda: tmp_path / "system-config.toml")
    # The installed app's backend: the only one allowed to migrate.
    monkeypatch.setattr("agent_team_backend.credential_vault.is_packaged_production_app", lambda: True)
    return vault, store, tmp_path / "home"


def _live(home: Path, agent: str) -> Path:
    if agent == "codex":
        return home / ".codex" / "auth.json"
    return home / ".kimi-code" / "credentials" / "kimi-code.json"


def _codex_accounts(vault: CredentialVault, store: CliProfilesStore, home: Path) -> tuple[str, str]:
    """A active (its login live in ~/.codex), B parked in its slot, and the
    built-in Default parked in its own slot — the layout before migration."""
    a = store.create(agent_key="codex", name="A")["id"]
    b = store.create(agent_key="codex", name="B")["id"]
    vault.write_live("codex", LiveCredentials(secret=_codex_auth("a")))
    vault.write_slot("codex", b, LiveCredentials(secret=_codex_auth("b")))
    vault.write_slot("codex", DEFAULT, LiveCredentials(secret=_codex_auth("d")))
    store.set_default("codex", a)
    return a, b


# ---- migration ----------------------------------------------------------

def test_migration_moves_every_login_into_its_own_home_without_a_new_sign_in(layout) -> None:
    vault, store, home = layout
    a, b = _codex_accounts(vault, store, home)
    live = _live(home, "codex")
    before = (live.read_bytes(), live.stat().st_ino)

    results = migration.migrate(vault, store, "codex")

    assert {r.slot_id: r.action for r in results} == {
        DEFAULT: migration.MIGRATED, a: migration.ACTIVE, b: migration.MIGRATED,
    }
    assert vault.account_home_single_login("codex")
    # The active account's login moved into its home, not copied (same
    # inode), and ~/.codex/auth.json is a link to it: codex run outside
    # Navide keeps running on the active account.
    own = vault.account_home_secret_path("codex", a)
    assert (own.read_bytes(), own.stat().st_ino) == before
    assert live.is_symlink() and live.resolve() == own.resolve()
    assert vault.account_home_secret_path("codex", b).read_text() == _codex_auth("b")
    assert vault.account_home_secret_path("codex", DEFAULT).read_text() == _codex_auth("d")
    if sys.platform != "win32":  # NTFS has no POSIX mode bits
        assert oct(vault.account_home_path("codex", b).stat().st_mode & 0o777) == oct(0o700)
    # Reads come from the homes now; the vault keeps no copy of its own.
    assert vault.read_slot("codex", b).secret == _codex_auth("b")
    assert vault.identity("codex", b) == {"email": "b@example.test", "signedIn": True}
    vault.write_slot("codex", b, LiveCredentials(secret=_codex_auth("x")))
    assert vault.read_slot("codex", b).secret == _codex_auth("b")
    assert vault.harvest("codex", b) is False
    vault.restore("codex", b)
    assert live.read_text() == _codex_auth("a")
    assert store.list()["homeOwners"].get("codex") is None


def test_migration_is_idempotent(layout) -> None:
    vault, store, home = layout
    a, b = _codex_accounts(vault, store, home)
    migration.migrate(vault, store, "codex")
    # The CLI refreshes B's token in its home after the migration.
    vault.account_home_secret_path("codex", b).write_text(_codex_auth("b2"))

    assert migration.migrate(vault, store, "codex") == []
    # Even an interrupted run that is retried never writes a home twice.
    vault.account_home_single_login_marker("codex").unlink()
    again = migration.migrate(vault, store, "codex")
    assert {r.slot_id: r.action for r in again} == {
        DEFAULT: migration.EXISTING, a: migration.ACTIVE, b: migration.EXISTING,
    }
    assert vault.account_home_secret_path("codex", b).read_text() == _codex_auth("b2")
    assert _live(home, "codex").read_text() == _codex_auth("a")


def test_migration_folds_in_an_unharvested_sign_in(layout) -> None:
    vault, store, home = layout
    a, b = _codex_accounts(vault, store, home)
    login_home = vault.login_home_path("codex", b)
    login_home.mkdir(parents=True)
    (login_home / "auth.json").write_text(_codex_auth("b-new"))

    migration.migrate(vault, store, "codex")

    assert vault.account_home_secret_path("codex", b).read_text() == _codex_auth("b-new")
    assert not login_home.exists()


def test_an_account_without_a_login_gets_an_empty_home_to_sign_in_to(layout) -> None:
    vault, store, home = layout
    a, b = _codex_accounts(vault, store, home)
    c = store.create(agent_key="codex", name="C")["id"]

    migration.migrate(vault, store, "codex")

    assert vault.has_account_home("codex", c)
    assert vault.read_slot("codex", c).secret is None
    env_set, env_remove = vault.login_spawn_env("codex", c)
    assert env_set == {"CODEX_HOME": str(vault.account_home_path("codex", c))} and env_remove == []
    assert vault.login_spawn_env("codex", a) == (
        {"CODEX_HOME": str(vault.account_home_path("codex", a))}, [],
    )
    assert not vault.login_home_path("codex", c).exists()


def test_api_key_accounts_keep_their_key_in_the_slot(layout) -> None:
    vault, store, home = layout
    a, b = _codex_accounts(vault, store, home)
    key = "sk-" + "proj-" + "fakefakefake" + "9C1B"
    profile = ak.create("codex", "Key", key)

    results = migration.migrate(vault, store, "codex")

    assert profile["id"] not in {r.slot_id for r in results}
    assert not vault.has_account_home("codex", profile["id"])
    assert ak.read_secret(store.get(profile["id"])) == key


def test_migration_waits_while_an_api_key_account_is_active(layout) -> None:
    vault, store, home = layout
    key = ak.create("codex", "Key", "sk-" + "proj-" + "fakefakefake" + "9C1B")["id"]
    store.set_default("codex", key)

    assert migration.migrate(vault, store, "codex") == []
    assert not vault.account_home_single_login("codex")


def test_kimi_account_homes_share_everything_but_the_login(layout) -> None:
    vault, store, home = layout
    a = store.create(agent_key="kimi", name="A")["id"]
    b = store.create(agent_key="kimi", name="B")["id"]
    (home / ".kimi-code").mkdir(parents=True)
    (home / ".kimi-code" / "config.toml").write_text("model = 'k'\n")
    vault.write_live("kimi", LiveCredentials(secret=_kimi_auth("a")))
    vault.write_slot("kimi", b, LiveCredentials(secret=_kimi_auth("b")))
    store.set_default("kimi", a)

    migration.migrate(vault, store, "kimi")

    assert vault.account_home_secret_path("kimi", b).read_text() == _kimi_auth("b")
    env_set, env_remove = vault.account_home_spawn_env("kimi", b)
    kimi_home = Path(env_set["KIMI_CODE_HOME"])
    assert (kimi_home / "config.toml").is_symlink()
    assert (kimi_home / "sessions").resolve() == (home / ".kimi-code" / "sessions").resolve()
    assert not (kimi_home / "credentials" / "kimi-code.json").is_symlink()
    # The real login folder is a link to the active account's.
    real_credentials = home / ".kimi-code" / "credentials"
    assert real_credentials.is_symlink()
    assert real_credentials.resolve() == (vault.account_home_path("kimi", a) / "credentials").resolve()
    assert _live(home, "kimi").read_text() == _kimi_auth("a")


# ---- which account a pane runs on ---------------------------------------

def _signed_in_layout(layout) -> tuple[CredentialVault, CliProfilesStore, str, str, str]:
    vault, store, home = layout
    a, b = _codex_accounts(vault, store, home)
    c = store.create(agent_key="codex", name="C")["id"]
    vault.write_slot("codex", c, LiveCredentials(secret=_codex_auth("c")))
    migration.migrate(vault, store, "codex")
    return vault, store, a, b, c


def test_switching_one_pane_leaves_the_other_panes_on_their_account(layout) -> None:
    vault, store, a, b, c = _signed_in_layout(layout)
    spawn = lambda pin, key: account_homes.spawn_slot(vault, store, "codex", pin, key)  # noqa: E731

    assert spawn(a, "pane-1") == (a, False)
    assert spawn(a, "pane-2") == (a, False)
    # Pane 1 moves to B on its own (a restart with B as its account).
    assert spawn(b, "pane-1") == (b, True)
    # Pane 2 restarting, as it does after any restart, stays on A.
    assert spawn(a, "pane-2") == (a, False)
    assert spawn(b, "pane-1") == (b, True)


def test_an_account_switch_moves_following_panes_and_leaves_fixed_ones(layout) -> None:
    vault, store, a, b, c = _signed_in_layout(layout)
    spawn = lambda pin, key: account_homes.spawn_slot(vault, store, "codex", pin, key)  # noqa: E731
    spawn(a, "following")
    spawn(b, "fixed")

    store.set_default("codex", c)

    # The switch restart sends each pane's account as it was.
    assert spawn(a, "following") == (c, False)
    assert spawn(b, "fixed") == (b, True)
    # A pane Navide has no record of, restarting on the outgoing account.
    assert spawn(a, "unknown-pane") == (c, False)


def test_a_signed_out_account_cannot_hold_a_pane(layout) -> None:
    vault, store, a, b, c = _signed_in_layout(layout)
    vault.account_home_secret_path("codex", b).unlink()

    assert account_homes.spawn_slot(vault, store, "codex", b, "pane") == (a, False)


def test_two_panes_run_two_accounts_and_refresh_their_own_login(layout, tmp_path: Path) -> None:
    vault, store, a, b, c = _signed_in_layout(layout)
    manager = CodexHomeManager(
        real_home=vault.real_account_home("codex"), panes_root=tmp_path / "panes",
        managed_skills_root=tmp_path / "skills",
    )
    (vault.real_account_home("codex") / "config.toml").write_text("model = 'x'\n")

    one = manager.prepare("pane-1", auth_source=vault.prepare_account_home("codex", a) / "auth.json")
    two = manager.prepare("pane-2", auth_source=vault.prepare_account_home("codex", b) / "auth.json")

    assert (one / "auth.json").resolve() == (vault.real_account_home("codex") / "auth.json").resolve()
    assert (two / "auth.json").resolve() == vault.account_home_secret_path("codex", b).resolve()
    assert (two / "config.toml").is_symlink()
    # codex refreshing pane 2's token writes B's own file, nobody else's.
    (two / "auth.json").write_text(_codex_auth("b-refreshed"))
    assert vault.read_slot("codex", b).secret == _codex_auth("b-refreshed")
    assert vault.read_slot("codex", a).secret == _codex_auth("a")
    # Switching pane 2 = pointing it at another account's home.
    manager.link_pane_auth(two, vault.account_home_secret_path("codex", c))
    assert (two / "auth.json").resolve() == vault.account_home_secret_path("codex", c).resolve()
    assert (one / "auth.json").resolve() == (vault.real_account_home("codex") / "auth.json").resolve()


def test_a_pane_api_key_is_never_replaced_by_an_account_link(layout, tmp_path: Path) -> None:
    vault, store, a, b, c = _signed_in_layout(layout)
    manager = CodexHomeManager(
        real_home=vault.real_account_home("codex"), panes_root=tmp_path / "panes",
        managed_skills_root=tmp_path / "skills",
    )
    pane = manager.prepare("pane-k", auth_source=vault.account_home_secret_path("codex", b))
    key = "sk-" + "proj-" + "fakefakefake" + "9C1B"
    from agent_team_backend.cli_vendors.codex import write_pane_api_key

    write_pane_api_key(pane, key)
    manager.link_pane_auth(pane, vault.account_home_secret_path("codex", c))
    assert json.loads((pane / "auth.json").read_text())["OPENAI_API_KEY"] == key
    # Taken out again, the pane goes back to its account's login.
    write_pane_api_key(pane, None)
    manager.relink_shared(pane, vault.account_home_secret_path("codex", b))
    assert (pane / "auth.json").resolve() == vault.account_home_secret_path("codex", b).resolve()


def test_an_active_api_key_account_reaches_a_following_pane_as_its_key(layout) -> None:
    vault, store, a, b, c = _signed_in_layout(layout)
    key = ak.create("codex", "Key", "sk-" + "proj-" + "fakefakefake" + "9C1B")["id"]
    ws_handlers._codex_account_for_spawn(a, "pane-1", login=False, in_real_home=False)
    store.set_default("codex", key)

    slot, auth, fixed = ws_handlers._codex_account_for_spawn(a, "pane-1", login=False, in_real_home=False)
    assert (slot, auth) == (key, None)
    # A pane put on a login account stays on its home.
    slot, auth, fixed = ws_handlers._codex_account_for_spawn(b, "pane-2", login=False, in_real_home=False)
    assert (slot, auth, fixed) == (b, vault.account_home_secret_path("codex", b), True)


def test_a_session_kept_in_the_real_home_resumes_on_its_login(layout) -> None:
    vault, store, a, b, c = _signed_in_layout(layout)
    slot, auth, fixed = ws_handlers._codex_account_for_spawn(b, "", login=False, in_real_home=True)
    assert slot == a and auth == vault.account_home_secret_path("codex", a)


def test_a_switch_moves_no_credential_once_accounts_have_homes(layout) -> None:
    vault, store, a, b, c = _signed_in_layout(layout)
    assert quota_failover.config_dir_switch("codex") is True
    assert quota_failover.config_dir_switch("kimi") is False
    assert quota_failover.config_dir_switch("claude") is True
    assert account_homes.signed_in(vault, "codex", b) is True


# ---- terminal.create: resume on the pane's account ----------------------

class _Manager:
    def __init__(self, root: Path, sessions: dict[str, Path]) -> None:
        self.real_home = root / "real-codex"
        self.panes_root = root / "panes"
        self.sessions = sessions
        self.prepared: list[tuple[str, Any]] = []
        self.linked: list[tuple[Path, Path]] = []

    def prepare(self, home_id: str, auth_source: Path | None = None) -> Path:
        self.prepared.append((home_id, auth_source))
        return self.panes_root / home_id

    def find_session_home(self, resume_id: str) -> Path | None:
        return self.sessions.get(resume_id)

    def resolve_user_thread_id(self, resume_id: str) -> str:
        return resume_id

    def link_pane_auth(self, pane_home: Path, auth_source: Path) -> None:
        self.linked.append((pane_home, auth_source))


class _Ws:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_json(self, payload: dict[str, Any]) -> None:
        self.sent.append(payload)


class _Terminals:
    def __init__(self) -> None:
        self.created: list[dict[str, Any]] = []

    async def create_async(self, **kwargs: Any) -> Any:
        return self.create(**kwargs)

    def create(self, **kwargs: Any) -> Any:
        from types import SimpleNamespace

        self.created.append(kwargs)
        return SimpleNamespace(id=f"term-{len(self.created)}", pane_id=kwargs["pane_id"],
                               command=kwargs["command"], proc=SimpleNamespace(pid=1234))

    async def kill(self, session_id: str, force: bool = False) -> None:
        pass

    def find_live_by_resume_id(self, *args: Any, **kwargs: Any) -> list[Any]:
        return []


class _Attribution:
    def register_pane(self, pane_id: str, **kwargs: Any) -> None:
        pass

    def scan_pane_baseline(self, pane_id: str) -> None:
        pass


async def _create(session: Any, pane_id: str, command: str, pin: str, home_id: str) -> dict[str, Any]:
    await app.handle_message(session, {
        "id": pane_id, "type": "terminal.create",
        "payload": {
            "pane_id": pane_id, "agent_key": "codex", "command": command, "cwd": "/ws",
            "metadata": {"workspace_path": "/ws", "session_home_id": home_id, "profile_id": pin},
        },
    })
    return session.terminals.created[-1]


@pytest.mark.asyncio
async def test_a_restart_on_another_account_resumes_the_same_session(
    layout, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    vault, store, a, b, c = _signed_in_layout(layout)
    homes = tmp_path / "codex-panes"
    manager = _Manager(tmp_path, {"sess-1": homes / "home-1"})
    monkeypatch.setattr(app, "codex_home_manager", manager)
    monkeypatch.setattr(app, "attribution", _Attribution())
    monkeypatch.setattr(app, "_register_workspace_and_backfill", lambda _ws: None)
    monkeypatch.setattr(app, "_probe_agent_cli_for_spawn", lambda agent_key, _command=None: {
        "agent_key": agent_key, "binary_path": f"/test/bin/{agent_key}", "version": "1.0.0", "duration_ms": 1,
    })
    session = app.Session(_Ws())  # type: ignore[arg-type]
    session.terminals = _Terminals()  # type: ignore[assignment]

    first = await _create(session, "pane-1", "codex resume sess-1", a, "home-1")
    moved = await _create(session, "pane-1b", "codex resume sess-1", b, "home-1")
    other = await _create(session, "pane-2", "codex", a, "home-2")

    assert first["env"]["CODEX_HOME"] == moved["env"]["CODEX_HOME"] == str(homes / "home-1")
    assert "codex resume sess-1" in json.dumps(moved["command"])
    assert manager.linked == [
        (homes / "home-1", vault.account_home_secret_path("codex", a)),
        (homes / "home-1", vault.account_home_secret_path("codex", b)),
    ]
    assert manager.prepared == [("home-2", vault.account_home_secret_path("codex", a))]
    assert first["metadata"]["profile_id"] == a
    assert moved["metadata"]["profile_id"] == b
    assert other["metadata"]["profile_id"] == a
    assert moved["metadata"]["credential_source"] == "account-dir"
    assert other["metadata"]["credential_source"] == "vault"


@pytest.mark.parametrize("own_homes", [True, False])
@pytest.mark.parametrize("active", ["A", "key"])
@pytest.mark.parametrize("chosen", [None, "B", "key"])
@pytest.mark.parametrize("pin", ["", "A", "B", "signed out", DEFAULT, "key"])
async def test_a_key_is_looked_at_where_a_codex_pane_starts(
    layout, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, own_homes: bool, active: str, chosen: str | None, pin: str,
) -> None:
    from agent_team_backend.mcp_server import open_agent_account

    vault, store, home = layout
    a, b = _codex_accounts(vault, store, home)
    if own_homes:
        migration.migrate(vault, store, "codex")
    key = str(ak.create("codex", "key", "sk-" + "proj-" + "fake" * 4)["id"])
    ids = {"": "", "A": a, "B": b, "key": key, DEFAULT: DEFAULT,
           "signed out": str(store.create(agent_key="codex", name="C")["id"])}
    manager = _Manager(tmp_path, {})
    monkeypatch.setattr(manager, "prepare", lambda home_id, auth_source=None: _made(tmp_path / "panes" / home_id))
    monkeypatch.setattr(app, "codex_home_manager", manager)
    monkeypatch.setattr(app, "attribution", _Attribution())
    monkeypatch.setattr(app, "_register_workspace_and_backfill", lambda _ws: None)
    monkeypatch.setattr(app, "_probe_agent_cli_for_spawn", lambda agent_key, _command=None: {
        "agent_key": agent_key, "binary_path": f"/test/bin/{agent_key}", "version": "1.0.0", "duration_ms": 1,
    })
    session = app.Session(_Ws())  # type: ignore[arg-type]
    session.terminals = _Terminals()  # type: ignore[assignment]
    # A pane was opened on A before: a pane still on the account that was active
    # last goes with the switch.
    await _create(session, "pane-0", "codex", "", "home-0")
    store.set_default("codex", ids[active])
    if chosen:
        store.set_pane_default("codex", ids[chosen])

    before = account_homes._load(vault, "codex")
    refused = open_agent_account.key_refusal("codex", ids[pin])
    assert account_homes._load(vault, "codex") == before, "only looked"

    # An agent's pane that names no account is named one off a key closed to agents.
    sent = ids[pin] or open_agent_account.codex_pin_off_closed_key()
    metadata = (await _create(session, "pane-1", "codex", sent, "home-1"))["metadata"]
    on_key = metadata.get(ak.PANE_KEY_METADATA_KEY) == key or (not own_homes and active == "key")
    assert (refused is not None) == (on_key or pin == "key"), "a key asked for by name is never opened either"
    ak.update(key, {"allowAgents": True})
    assert open_agent_account.key_refusal("codex", ids[pin]) is None


def _made(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    return folder


@pytest.mark.parametrize("own_homes", [True, False])
@pytest.mark.parametrize("active", ["A", "key"])
@pytest.mark.parametrize("pin", ["", "A", "B", "signed out", DEFAULT, "key"])
async def test_a_key_is_looked_at_where_a_kimi_pane_starts(
    layout, monkeypatch: pytest.MonkeyPatch, own_homes: bool, active: str, pin: str,
) -> None:
    from agent_team_backend.mcp_server import open_agent_account

    vault, store, home = layout
    a, b, c = (str(store.create(agent_key="kimi", name=n)["id"]) for n in "ABC")
    vault.write_live("kimi", LiveCredentials(secret=_kimi_auth("a")))
    vault.write_slot("kimi", b, LiveCredentials(secret=_kimi_auth("b")))
    store.set_default("kimi", a)
    key = str(ak.create("kimi", "key", "key" + "-" + "fake" * 4)["id"])
    ids = {"": "", "A": a, "B": b, "signed out": c, DEFAULT: DEFAULT, "key": key}
    monkeypatch.setattr(app, "attribution", _Attribution())
    monkeypatch.setattr(app, "_register_workspace_and_backfill", lambda _ws: None)
    monkeypatch.setattr(app, "_probe_agent_cli_for_spawn", lambda agent_key, _command=None: {
        "agent_key": agent_key, "binary_path": f"/test/bin/{agent_key}", "version": "1.0.0", "duration_ms": 1,
    })
    session = app.Session(_Ws())  # type: ignore[arg-type]
    session.terminals = _Terminals()  # type: ignore[assignment]
    if own_homes:
        migration.migrate(vault, store, "kimi")
    if active == "key":
        await app.handle_message(session, {
            "id": "s", "type": "cli_profiles.set_default", "payload": {"agent_key": "kimi", "profile_id": key, "force": True}})
        # With a home per account the switch is refused and nothing changes.
        assert store.list()["defaults"]["kimi"] == (a if own_homes else key)

    refused = open_agent_account.key_refusal("kimi", ids[pin])
    await app.handle_message(session, {
        "id": "p", "type": "terminal.create",
        "payload": {"pane_id": "pane-1", "agent_key": "kimi", "command": "kimi", "cwd": "/ws",
                    "metadata": {"workspace_path": "/ws", "profile_id": ids[pin]}},
    })
    (made,) = session.terminals.created  # type: ignore[attr-defined]
    on_key = made["metadata"].get(ak.PANE_KEY_METADATA_KEY) == key
    assert on_key == ("KIMI_MODEL_API_KEY" in (made.get("env") or {}))
    if pin != "key":
        assert not on_key, "a pane not put on a key never lands on one"
    # A key named, or active with nothing named, is refused either way.
    assert (refused is not None) == (pin == "key" or (not pin and active == "key" and not own_homes))
    ak.update(key, {"allowAgents": True})
    assert open_agent_account.key_refusal("kimi", ids[pin]) is None


# ---- usage: read in memory from the account's own home -------------------

def test_usage_reads_the_active_accounts_own_home(layout, monkeypatch: pytest.MonkeyPatch) -> None:
    vault, store, a, b, c = _signed_in_layout(layout)
    assert usage_service._active_account_home(vault, "codex") == vault.account_home_path("codex", a)
    store.set_default("codex", b)
    account_home = usage_service._active_account_home(vault, "codex")
    assert account_home == vault.account_home_path("codex", b)

    seen: list[tuple[Path, Path | None]] = []

    async def fake_fetch(codex_home: Path, auth_home: Path | None = None) -> dict:
        from agent_team_backend.cli_vendors.codex import read_codex_credentials

        seen.append((codex_home, auth_home))
        return {"token": read_codex_credentials(auth_home)["access_token"]}

    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.setattr(usage_service, "fetch_codex", fake_fetch)
    home = vault.real_account_home("codex").parent
    snapshot = asyncio.run(usage_service._fetch_account_home("codex", account_home, home))
    assert snapshot == {"token": "fake-b"}
    assert seen == [(home / ".codex", account_home)]
    before = sorted(p.name for p in account_home.iterdir())
    assert before == ["auth.json"]


def test_kimi_usage_points_the_reader_at_the_account_home(layout, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[dict] = []

    async def fake_fetch(home: Path, env: dict | None = None) -> dict:
        seen.append(env or {})
        return {}

    monkeypatch.setattr(usage_service, "fetch_kimi", fake_fetch)
    asyncio.run(usage_service._fetch_account_home("kimi", Path("/acct"), Path("/home")))
    assert seen[0]["KIMI_CODE_HOME"] == str(Path("/acct"))


def test_kimi_panes_run_on_their_accounts_home(layout) -> None:
    vault, store, home = layout
    a = store.create(agent_key="kimi", name="A")["id"]
    b = store.create(agent_key="kimi", name="B")["id"]
    vault.write_live("kimi", LiveCredentials(secret=_kimi_auth("a")))
    vault.write_slot("kimi", b, LiveCredentials(secret=_kimi_auth("b")))
    store.set_default("kimi", a)
    migration.migrate(vault, store, "kimi")

    env_set, env_remove, slot, fixed = ws_handlers._kimi_account_for_spawn(a, "session_1", login=False)
    assert env_set == {"KIMI_CODE_HOME": str(vault.account_home_path("kimi", a))}
    assert (env_remove, slot, fixed) == ([], a, False)
    env_set, env_remove, slot, fixed = ws_handlers._kimi_account_for_spawn(b, "session_2", login=False)
    assert env_set == {"KIMI_CODE_HOME": str(vault.account_home_path("kimi", b))}
    assert (slot, fixed) == (b, True)
    # The other pane restarting keeps its account.
    assert ws_handlers._kimi_account_for_spawn(a, "session_1", login=False)[2:] == (a, False)


# ---- a dev / isolated backend never touches the installed app's accounts --

@pytest.fixture
def real_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """A vault on the default profiles root (~/.navide/cli-profiles), with the
    home itself moved into tmp."""
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    store = CliProfilesStore(path=tmp_path / "cli-profiles.json")
    vault = CredentialVault(
        real_home=tmp_path / "home", security_runner=lambda args, input_text=None: (44, ""),
        platform="linux", home_owner=store.get_home_owner,
    )
    assert vault.slot_dir("codex", "x").parent == tmp_path / "home" / ".navide" / "cli-profiles" / "codex"
    monkeypatch.setattr(app, "credential_vault", vault)
    monkeypatch.setattr(app, "cli_profiles_store", store)
    return vault, store, tmp_path / "home"


@pytest.mark.parametrize("frozen,env", [
    (False, {}),
    (True, {"AGENT_TEAM_DATA_DIR": "/tmp/dev-data"}),
    (True, {"NAVIDE_DEV_WEB": "1"}),
])
def test_a_dev_backend_never_migrates_nor_rewrites_the_real_login(
    real_root, monkeypatch: pytest.MonkeyPatch, frozen: bool, env: dict,
) -> None:
    vault, store, home = real_root
    monkeypatch.delenv("AGENT_TEAM_DATA_DIR", raising=False)
    monkeypatch.delenv("NAVIDE_DEV_WEB", raising=False)
    monkeypatch.setattr(sys, "frozen", frozen, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    a, b = _codex_accounts(vault, store, home)
    profiles = home / ".navide" / "cli-profiles" / "codex"
    before = sorted(str(p.relative_to(profiles)) for p in profiles.rglob("*"))

    assert vault.account_homes_allowed() is False
    assert migration.migrate(vault, store, "codex") == []
    assert sorted(str(p.relative_to(profiles)) for p in profiles.rglob("*")) == before
    assert store.get_home_owner("codex") == DEFAULT
    # Even a marker the installed app wrote is not taken up here.
    vault.account_home_single_login_marker("codex").touch()
    assert vault.account_home_single_login("codex") is False
    assert quota_failover.config_dir_switch("codex") is False
    assert vault.read_slot("codex", b).secret == _codex_auth("b")
    # Switching would rewrite the real ~/.codex/auth.json: refused, nothing
    # read or written (the live login and both slots are as they were).
    live_before = (_live(home, "codex").read_bytes(), _live(home, "codex").stat().st_mtime_ns)
    slots_before = {p: p.read_bytes() for p in profiles.rglob("*") if p.is_file()}
    with pytest.raises(CredentialVaultError, match="development or isolated backend"):
        vault.switch("codex", a, b)
    with pytest.raises(CredentialVaultError, match="development or isolated backend"):
        vault.restore("kimi", DEFAULT)
    assert (_live(home, "codex").read_bytes(), _live(home, "codex").stat().st_mtime_ns) == live_before
    assert {p: p.read_bytes() for p in profiles.rglob("*") if p.is_file()} == slots_before
    assert not (profiles / ".pane-accounts.json").exists()
    assert not list(profiles.glob("*/account-home"))


def test_a_dev_backend_still_switches_an_isolated_home(layout, monkeypatch: pytest.MonkeyPatch) -> None:
    """The refusal is about the user's real files only: a dev backend whose
    vault runs on a home of its own (tests, a sandbox) switches as before."""
    vault, store, home = layout
    monkeypatch.setattr("agent_team_backend.credential_vault.is_packaged_production_app", lambda: False)
    a, b = _codex_accounts(vault, store, home)
    vault.switch("codex", a, b)
    assert _live(home, "codex").read_text() == _codex_auth("b")


def test_the_installed_backend_migrates(real_root, monkeypatch: pytest.MonkeyPatch) -> None:
    vault, store, home = real_root
    monkeypatch.delenv("AGENT_TEAM_DATA_DIR", raising=False)
    monkeypatch.delenv("NAVIDE_DEV_WEB", raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    a, b = _codex_accounts(vault, store, home)

    assert vault.account_homes_allowed() is True
    assert {r.slot_id: r.action for r in migration.migrate(vault, store, "codex")}[b] == migration.MIGRATED
    assert vault.account_home_single_login("codex") is True


# ---- deleting never waits for a pane (as in v0.2.57) ---------------------

def _fake_pane(monkeypatch: pytest.MonkeyPatch, tid: str, profile_id: str) -> SimpleNamespace:
    term = SimpleNamespace(
        id=tid, pane_id="pane-" + tid, agent_key="codex", closed=False,
        metadata={"profile_id": profile_id, "credential_source": "account-dir"},
    )
    owner = SimpleNamespace(terminals={tid: term})
    monkeypatch.setitem(app._PTY_OWNERS, tid, owner)
    return term


@pytest.mark.asyncio
async def test_deleting_an_account_a_pane_runs_on_moves_that_pane_to_the_active_one(
    layout, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    vault, store, a, b, c = _signed_in_layout(layout)
    manager = CodexHomeManager(
        real_home=vault.real_account_home("codex"), panes_root=tmp_path / "panes",
        managed_skills_root=tmp_path / "skills",
    )
    pane = manager.prepare("pane-c", auth_source=vault.account_home_secret_path("codex", c))
    term = _fake_pane(monkeypatch, "t-c", c)

    await ws_handlers.delete_cli_profile(c, "codex")

    assert store.get(c) is None
    # The running pane keeps a login: the active account's (A, in ~/.codex).
    assert (pane / "auth.json").read_text() == _codex_auth("a")
    assert term.metadata["profile_id"] == a
    assert term.metadata["credential_source"] == "vault"
    # A restart with the deleted account as its pin follows the active one.
    assert account_homes.spawn_slot(vault, store, "codex", c, "pane-c") == (a, False)


# ---- codex / kimi outside Navide follow the active account ---------------

async def _switch(agent: str, to_slot: str) -> dict:
    """The manual switch handler, as the window calls it."""
    sent: list[dict] = []

    class _Session:
        async def send_json(self, message: dict) -> None:
            sent.append(message)

    await ws_handlers.cli_profiles_set_default(
        _Session(), "m1", "cli_profiles.set_default", {"agent_key": agent, "profile_id": to_slot},
    )
    return sent[-1]


@pytest.mark.asyncio
async def test_a_switch_moves_the_outside_codex_to_the_new_active_account(layout) -> None:
    vault, store, a, b, c = _signed_in_layout(layout)
    live = _live(vault.real_account_home("codex").parent, "codex")
    assert live.read_text() == _codex_auth("a")

    reply = await _switch("codex", b)

    assert reply.get("ok", True) is not False, reply
    assert store.list()["defaults"]["codex"] == b
    assert live.is_symlink() and live.resolve() == vault.account_home_secret_path("codex", b).resolve()
    assert live.read_text() == _codex_auth("b")
    # codex writes auth.json in place (open + truncate, through the link):
    # a refresh by codex outside Navide lands in the active account's file.
    with open(live, "r+", encoding="utf-8") as handle:
        handle.truncate(0)
        handle.write(_codex_auth("b-refreshed"))
    assert vault.read_slot("codex", b).secret == _codex_auth("b-refreshed")
    assert vault.read_slot("codex", a).secret == _codex_auth("a")


@pytest.mark.asyncio
async def test_a_switch_moves_the_outside_kimi_to_the_new_active_account(layout) -> None:
    vault, store, home = layout
    a = store.create(agent_key="kimi", name="A")["id"]
    b = store.create(agent_key="kimi", name="B")["id"]
    (home / ".kimi-code" / "credentials" / "mcp").mkdir(parents=True)
    (home / ".kimi-code" / "credentials" / "mcp" / "server.json").write_text("{}")
    vault.write_live("kimi", LiveCredentials(secret=_kimi_auth("a")))
    vault.write_slot("kimi", b, LiveCredentials(secret=_kimi_auth("b")))
    store.set_default("kimi", a)
    migration.migrate(vault, store, "kimi")
    real = home / ".kimi-code" / "credentials"

    await _switch("kimi", b)

    assert real.is_symlink()
    assert (real / "kimi-code.json").read_text() == _kimi_auth("b")
    # MCP sign-ins are shared by every account's login folder.
    assert (real / "mcp" / "server.json").read_text() == "{}"
    # kimi-code writes its login as a temp file renamed inside the folder:
    # through the folder link that lands in the active account's home.
    tmp = real / "kimi-code.json.tmp.1.abcd"
    tmp.write_text(_kimi_auth("b-refreshed"))
    os.replace(tmp, real / "kimi-code.json")
    assert real.is_symlink()
    assert vault.read_slot("kimi", b).secret == _kimi_auth("b-refreshed")
    assert vault.read_slot("kimi", a).secret == _kimi_auth("a")


def test_a_replaced_codex_link_is_adopted_by_the_active_account(layout, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """An older Navide's switch or a sign-in outside Navide puts a regular
    file where the link was: on the next start (or switch) that login is the
    active account's, its older one goes to the Trash, and the link returns."""
    vault, store, a, b, c = _signed_in_layout(layout)
    trash = tmp_path / "trash"
    trash.mkdir()
    monkeypatch.setattr(
        "agent_team_backend.osplat.move_to_trash",
        lambda path: os.replace(path, trash / Path(path).name),
    )
    live = _live(vault.real_account_home("codex").parent, "codex")
    live.unlink()
    live.write_text(_codex_auth("a-new"))

    migration.relink_active(vault, store, "codex")

    assert live.is_symlink()
    assert vault.read_slot("codex", a).secret == _codex_auth("a-new")
    assert (trash / "auth.json").read_text() == _codex_auth("a")
    assert vault.read_slot("codex", b).secret == _codex_auth("b")


def test_an_active_api_key_account_shows_its_key_outside_navide(layout) -> None:
    vault, store, a, b, c = _signed_in_layout(layout)
    key = "sk-" + "proj-" + "fakefakefake" + "9C1B"
    key_id = ak.create("codex", "Key", key)["id"]
    live = _live(vault.real_account_home("codex").parent, "codex")

    account_homes.point_real_home(vault, store, "codex", key_id, a)
    assert json.loads(live.read_text())["OPENAI_API_KEY"] == key
    key_file = live.resolve()

    account_homes.point_real_home(vault, store, "codex", b, key_id)
    assert live.read_text() == _codex_auth("b")
    assert not key_file.exists()
    assert not vault.has_account_home("codex", key_id)
