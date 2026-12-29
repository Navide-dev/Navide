"""API key accounts for mcode, pi, goose, openclaw and hermes. mcode and pi
read the key from a file in their data folder, so a key pane gets a folder of
its own (removed with the pane, swept at startup); goose, openclaw and hermes
take it from the pane's environment."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest
import yaml

import agent_team_backend.app as app
from agent_team_backend import api_key_accounts as ak
from agent_team_backend.cli_vendors import goose as goose_vendor
from agent_team_backend.credential_vault import CredentialVault
from agent_team_backend.mcp_server import wiring as plan_mcp_wiring
from agent_team_backend.profiles_store import CliProfilesStore

# Split so no scanner reads these as real credentials.
FILLER = "fake" + "fake" + "fake" + "fake"
ANTHROPIC_KEY = "sk-ant-" + "api03-" + FILLER
XAI_KEY = "xai-" + FILLER
PLAIN_KEY = "key" + "-" + FILLER
PANE = "pane-1"


@pytest.fixture
def vault(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> CredentialVault:
    v = CredentialVault(
        root=tmp_path / "root",
        real_home=tmp_path / "home",
        security_runner=lambda args, input_text=None: (1, ""),
        platform="linux",
    )
    monkeypatch.setattr(app, "credential_vault", v)
    monkeypatch.setattr(ak.osplat, "impl_name", "_linux")
    return v


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, vault: CredentialVault) -> CliProfilesStore:
    s = CliProfilesStore(path=tmp_path / "cli-profiles.json", profiles_root=tmp_path / "root")
    monkeypatch.setattr(app, "cli_profiles_store", s)
    return s


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, set_home) -> Path:
    path = tmp_path / "user-home"
    path.mkdir()
    set_home(path)
    if os.name == "nt":  # goose and hermes keep their files under %APPDATA% / %LOCALAPPDATA% there
        monkeypatch.setenv("APPDATA", str(path / "AppData" / "Roaming"))
        monkeypatch.setenv("LOCALAPPDATA", str(path / "AppData" / "Local"))
    monkeypatch.setenv("AGENT_TEAM_ISOLATED_HOME", "1")
    for name in ("OPENCLAW_STATE_DIR", "HERMES_HOME", "GOOSE_PATH_ROOT", "XDG_CONFIG_HOME"):
        monkeypatch.delenv(name, raising=False)
    return path


@pytest.mark.parametrize(
    ("agent", "scopes"),
    [
        ("mcode", ["cn", "en"]),
        ("pi", ["anthropic", "openrouter", "xai", "kimi-coding"]),
        ("goose", ["anthropic", "openai", "google", "openrouter"]),
        ("openclaw", ["anthropic", "openai", "google", "openrouter"]),
        ("hermes", ["openrouter", "openai"]),
    ],
)
def test_the_cli_takes_keys_for_its_providers(home: Path, agent: str, scopes: list[str]) -> None:
    view = ak.delivery_view()[agent]
    assert view["scopes"] == scopes
    assert view["perPane"] is True
    assert view["keyIgnoredScopes"] == []


# ── mcode: the key in a config.yaml of the pane's own ────────────────────────


def _mcode_user_home(home: Path) -> Path:
    real = home / ".minimax"
    (real / "auth").mkdir(parents=True)
    (real / "config.yaml").write_text("logLevel: debug\ndefaultModel: minimax/MiniMax-M3\n", encoding="utf-8")
    return real


def test_an_mcode_key_pane_runs_on_a_config_of_its_own(store: CliProfilesStore, home: Path) -> None:
    real = _mcode_user_home(home)
    key = ak.create("mcode", "a", PLAIN_KEY, scope="en")

    assert ak.pane_env("mcode", key["id"]) == {"MAVIS_REGION": "en"}
    env = ak.prepare_key_home("mcode", key["id"], PANE)

    folder = Path(env["MINIMAX_DATA_DIR"])
    assert folder.is_relative_to(home / ".navide-panes" / ak.KEY_HOMES_DIR)
    config = yaml.safe_load((folder / "config.yaml").read_text(encoding="utf-8"))
    assert config == {
        "logLevel": "debug",
        "defaultModel": "minimax/MiniMax-M3",
        "minimax_api": {"apiKey": PLAIN_KEY},
        "minimaxModelSource": "minimax_api_key",
    }
    if os.name != "nt":  # NTFS has no mode bits; Windows protects the file with an owner-only ACL
        assert stat.S_IMODE((folder / "config.yaml").stat().st_mode) == 0o600
    assert (folder / "auth").is_symlink() and (folder / "auth").resolve() == (real / "auth").resolve()
    assert PLAIN_KEY not in (real / "config.yaml").read_text(encoding="utf-8")
    assert PLAIN_KEY not in json.dumps(env)


def test_an_mcode_key_pane_needs_no_folder_of_the_users(store: CliProfilesStore, home: Path) -> None:
    key = ak.create("mcode", "a", PLAIN_KEY, scope="cn")
    folder = Path(ak.prepare_key_home("mcode", key["id"], PANE)["MINIMAX_DATA_DIR"])
    assert yaml.safe_load((folder / "config.yaml").read_text(encoding="utf-8"))["minimax_api"] == {"apiKey": PLAIN_KEY}


def test_an_mcode_key_needs_its_region(store: CliProfilesStore) -> None:
    with pytest.raises(ak.ApiKeyError) as err:
        ak.create("mcode", "a", PLAIN_KEY)
    assert err.value.code == "invalid-scope"


def test_closing_the_pane_takes_its_key_folder_away(store: CliProfilesStore, home: Path) -> None:
    key = ak.create("mcode", "a", PLAIN_KEY, scope="en")
    folder = Path(ak.prepare_key_home("mcode", key["id"], PANE)["MINIMAX_DATA_DIR"])
    other = Path(ak.prepare_key_home("mcode", key["id"], "pane-2")["MINIMAX_DATA_DIR"])
    ak.drop_key_home(PANE)
    assert not folder.exists()
    assert other.exists()


def test_release_of_a_closed_pane_drops_its_key_folder(
    store: CliProfilesStore, home: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agent_team_backend import agent_messaging

    key = ak.create("mcode", "a", PLAIN_KEY, scope="en")
    folder = Path(ak.prepare_key_home("mcode", key["id"], PANE)["MINIMAX_DATA_DIR"])
    monkeypatch.setitem(plan_mcp_wiring._PANE_TOKENS, PANE, "token")
    monkeypatch.setattr(agent_messaging, "names_pane", lambda pane_id: False)
    monkeypatch.setattr(plan_mcp_wiring, "_pane_has_live_pty", lambda pane_id: False)
    plan_mcp_wiring.release_pane_token(PANE)
    assert not folder.exists()


def test_startup_sweeps_the_key_folders_a_previous_run_left(store: CliProfilesStore, home: Path) -> None:
    key = ak.create("mcode", "a", PLAIN_KEY, scope="en")
    ak.prepare_key_home("mcode", key["id"], PANE)
    ak.sweep_key_homes()
    assert not (home / ".navide-panes" / ak.KEY_HOMES_DIR).exists()
    assert (home / ".navide-panes").is_dir()


# ── mcode: conversations are never deleted with the key ─────────────────────


def _mcode_pane(pane_id: str, text: str, *, at: float | None = None) -> Path:
    """A key pane whose conversation is only in its own folder: the user had
    no ``v2`` when it started."""
    folder = ak._key_homes_root() / "mcode" / pane_id
    database = folder / "v2" / "sqlite" / "runtime-state.sqlite"
    database.parent.mkdir(parents=True)
    database.write_text(text, encoding="utf-8")
    database.with_name("runtime-state.sqlite-wal").write_text(text + "-wal", encoding="utf-8")
    (folder / "config.yaml").write_text("key", encoding="utf-8")
    if at is not None:
        for path in database.parent.iterdir():
            os.utime(path, (at, at))
    return folder


def _conversation(data_dir: Path) -> str:
    return (data_dir / "v2" / "sqlite" / "runtime-state.sqlite").read_text(encoding="utf-8")


def _talk(data_dir: Path, text: str) -> None:
    """What the CLI does in its data folder."""
    database = data_dir / "v2" / "sqlite" / "runtime-state.sqlite"
    database.parent.mkdir(parents=True, exist_ok=True)
    database.write_text(text, encoding="utf-8")


def _names(folder: Path) -> list[str] | None:
    """Every name under ``folder``; None when there is no such folder."""
    return sorted(str(path.relative_to(folder)) for path in folder.rglob("*")) if folder.exists() else None


def test_a_key_panes_conversation_is_in_the_folder_the_user_has(store: CliProfilesStore, home: Path) -> None:
    real = _mcode_user_home(home)
    (real / "v2").mkdir()
    key = ak.create("mcode", "a", PLAIN_KEY, scope="en")
    folder = Path(ak.prepare_key_home("mcode", key["id"], PANE)["MINIMAX_DATA_DIR"])
    assert (folder / "v2").is_symlink()
    _talk(folder, "talk")

    ak.sweep_key_homes()

    assert _conversation(real) == "talk"
    assert not ak._key_homes_root().exists()
    again = Path(ak.prepare_key_home("mcode", key["id"], "pane-2")["MINIMAX_DATA_DIR"])
    assert _conversation(again) == "talk"


@pytest.mark.parametrize("before", ["none", "without-v2"])
def test_without_a_folder_of_the_users_each_pane_keeps_its_own_conversation(
    store: CliProfilesStore, home: Path, before: str,
) -> None:
    real = home / ".minimax"
    if before != "none":
        _mcode_user_home(home)
    users = _names(real)
    key = ak.create("mcode", "a", PLAIN_KEY, scope="en")
    left = _mcode_pane("before-update", "old")  # by the version before this one

    ak.sweep_key_homes()  # the first start after the update
    first = Path(ak.prepare_key_home("mcode", key["id"], PANE)["MINIMAX_DATA_DIR"])
    second = Path(ak.prepare_key_home("mcode", key["id"], "pane-2")["MINIMAX_DATA_DIR"])
    assert not (first / "v2").exists() and not (second / "v2").exists()
    _talk(first, "one")
    _talk(second, "two")
    ak.drop_key_home("pane-2")  # closed
    ak.sweep_key_homes()  # Navide opened again
    ak.prepare_key_home("mcode", key["id"], "pane-3")
    ak.sweep_key_homes()

    assert [_conversation(folder) for folder in (left, first, second)] == ["old", "one", "two"]
    assert not any((folder / "config.yaml").exists() for folder in (left, first, second))
    assert _names(real) == users


def test_a_pane_keeps_its_own_conversation_once_the_user_has_a_folder(store: CliProfilesStore, home: Path) -> None:
    key = ak.create("mcode", "a", PLAIN_KEY, scope="en")
    folder = Path(ak.prepare_key_home("mcode", key["id"], PANE)["MINIMAX_DATA_DIR"])
    _talk(folder, "own")
    real = _mcode_user_home(home)
    _talk(real, "mine")  # a pane on a sign-in made it since

    ak.sweep_key_homes()
    ak.prepare_key_home("mcode", key["id"], PANE)

    assert _conversation(folder) == "own" and not (folder / "v2").is_symlink()
    assert _conversation(real) == "mine"


@pytest.mark.parametrize("before", ["none", "without-v2", "empty-v2"])
def test_startup_keeps_a_conversation_only_the_pane_folder_holds(home: Path, before: str) -> None:
    real = home / ".minimax"
    if before != "none":
        _mcode_user_home(home)
    if before == "empty-v2":
        (real / "v2").mkdir()
    folder = _mcode_pane(PANE, "talk")
    ak.sweep_key_homes()
    assert _conversation(folder) == "talk"
    assert (folder / "v2" / "sqlite" / "runtime-state.sqlite-wal").read_text(encoding="utf-8") == "talk-wal"
    assert not (folder / "config.yaml").exists()


def test_a_reopened_pane_goes_on_with_the_conversation_kept_in_its_folder(store: CliProfilesStore, home: Path) -> None:
    folder = _mcode_pane(PANE, "talk")
    ak.sweep_key_homes()
    key = ak.create("mcode", "a", PLAIN_KEY, scope="en")
    assert ak.prepare_key_home("mcode", key["id"], PANE)["MINIMAX_DATA_DIR"] == str(folder)
    assert _conversation(folder) == "talk"


def test_startup_keeps_a_conversation_the_users_folder_has_no_room_for(home: Path) -> None:
    real = _mcode_user_home(home)
    (real / "v2" / "sqlite").mkdir(parents=True)
    (real / "v2" / "sqlite" / "runtime-state.sqlite").write_text("mine", encoding="utf-8")
    folder = _mcode_pane(PANE, "talk")
    (folder / "config.yaml.bak").write_text("key", encoding="utf-8")
    for _ in range(2):  # every later start as well
        ak.sweep_key_homes()
        assert _conversation(real) == "mine"
        assert _conversation(folder) == "talk"
        assert [path.name for path in folder.iterdir()] == ["v2"]


def test_a_sweep_stopped_halfway_loses_nothing(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class Stopped(BaseException):
        pass

    folders = [_mcode_pane("pane-a", "one"), _mcode_pane("pane-b", "two")]
    clear, calls = ak._clear_key_home, []

    def stop_at_the_second(folder: Path, vendor_home: object) -> None:
        calls.append(folder)
        if len(calls) == 2:
            raise Stopped
        clear(folder, vendor_home)

    with monkeypatch.context() as patch:
        patch.setattr(ak, "_clear_key_home", stop_at_the_second)
        with pytest.raises(Stopped):
            ak.sweep_key_homes()
    ak.sweep_key_homes()
    assert [_conversation(folder) for folder in folders] == ["one", "two"]
    assert not any((folder / "config.yaml").exists() for folder in folders)


def test_closing_a_pane_keeps_a_conversation_only_its_folder_holds(home: Path) -> None:
    folder = _mcode_pane(PANE, "talk")
    ak.drop_key_home(PANE)
    assert _conversation(folder) == "talk"
    assert not (folder / "config.yaml").exists()


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="needs a folder this user cannot read")
def test_a_conversation_folder_that_cannot_be_read_is_not_taken_for_empty(home: Path) -> None:
    folder = _mcode_pane(PANE, "talk")
    (home / ".minimax" / "v2" / "sqlite").mkdir(parents=True)
    os.chmod(folder / "v2", 0)
    try:
        ak.sweep_key_homes()
    finally:
        os.chmod(folder / "v2", 0o700)
    assert _conversation(folder) == "talk"


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="needs a folder this user cannot read")
@pytest.mark.parametrize("closed", ["pane", "agent", "root"])
@pytest.mark.parametrize("clear", ["startup", "close"])
def test_a_folder_that_cannot_be_read_stops_nothing(home: Path, closed: str, clear: str) -> None:
    locked, beside = _mcode_pane(PANE, "talk"), _mcode_pane("pane-2", "beside")
    folder = {"pane": locked, "agent": locked.parent, "root": locked.parent.parent}[closed]
    os.chmod(folder, 0)
    try:
        if clear == "startup":
            ak.sweep_key_homes()
        else:
            ak.drop_key_home(PANE)
            ak.drop_key_home("pane-2")
    finally:
        os.chmod(folder, 0o700)
    assert [_conversation(locked), _conversation(beside)] == ["talk", "beside"]
    assert (beside / "config.yaml").exists() is (closed != "pane")


@pytest.mark.parametrize("gone", ["pane", "agent"])
def test_a_folder_that_goes_while_the_sweep_runs_stops_nothing(
    home: Path, monkeypatch: pytest.MonkeyPatch, gone: str,
) -> None:
    import shutil

    going, beside = _mcode_pane(PANE, "gone"), _mcode_pane("pane-2", "beside")
    if gone == "agent":  # another vendor's folder, so ``beside`` is still swept
        going = ak._key_homes_root() / "pi" / PANE
        going.mkdir(parents=True)
    listed = ak._entries

    def list_then_lose(folder: Path) -> list[Path]:
        entries = listed(folder)
        lost = going if gone == "pane" else going.parent
        if lost in entries:
            shutil.rmtree(lost)
        return entries

    with monkeypatch.context() as patch:
        patch.setattr(ak, "_entries", list_then_lose)
        ak.sweep_key_homes()
    assert _conversation(beside) == "beside"
    assert not (beside / "config.yaml").exists()


def test_one_key_file_that_cannot_go_does_not_keep_the_others(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = _mcode_pane(PANE, "talk")
    (folder / "config.yaml.d").mkdir()
    (folder / "config.yaml.d" / "part").write_text("key", encoding="utf-8")
    (folder / "config.yaml.lock").write_text("key", encoding="utf-8")
    unlink = Path.unlink

    def refuse_the_lock(path: Path, missing_ok: bool = False) -> None:
        if path.name == "config.yaml.lock":
            raise PermissionError(path)
        unlink(path, missing_ok=missing_ok)

    listed = ak._entries
    with monkeypatch.context() as patch:
        patch.setattr(ak, "_entries", lambda path: sorted(listed(path), key=lambda entry: not entry.name.endswith("lock")))
        patch.setattr(Path, "unlink", refuse_the_lock)
        ak.sweep_key_homes()
    assert sorted(path.name for path in folder.iterdir()) == ["config.yaml.lock", "v2"]
    assert _conversation(folder) == "talk"


def test_two_backends_starting_at_once_both_get_through(home: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor

    kept = _mcode_pane("kept", "talk")
    with ThreadPoolExecutor(2) as pool:
        for _ in range(50):
            for number in range(5):
                (kept.parent / f"empty-{number}").mkdir()
                (kept.parent / f"empty-{number}" / "config.yaml").write_text("key", encoding="utf-8")
            for sweep in [pool.submit(ak.sweep_key_homes) for _ in range(2)]:
                sweep.result(timeout=30)
            assert [path.name for path in kept.parent.iterdir()] == ["kept"]
    assert _conversation(kept) == "talk"


def test_startup_goes_on_when_the_sweep_fails() -> None:
    import ast
    import inspect
    import textwrap

    # The call as the startup hook makes it: any error it raises is caught there.
    hook = ast.parse(textwrap.dedent(inspect.getsource(app)))
    guarded = [
        node for node in ast.walk(hook) if isinstance(node, ast.Try)
        and "api_key_accounts.sweep_key_homes" in ast.unparse(node.body)
        and any(ast.unparse(handler.type) == "Exception" for handler in node.handlers if handler.type)
    ]
    assert len(guarded) == 1


def test_startup_leaves_no_pi_key_folder_and_no_pi_session_goes(store: CliProfilesStore, home: Path) -> None:
    key = ak.create("pi", "a", ANTHROPIC_KEY, scope="anthropic")
    env = ak.prepare_key_home("pi", key["id"], PANE)
    sessions = Path(env["PI_CODING_AGENT_SESSION_DIR"])
    sessions.mkdir(parents=True)
    (sessions / "one.jsonl").write_text("talk", encoding="utf-8")
    ak.sweep_key_homes()
    assert (home / ".pi" / "agent" / "sessions" / "one.jsonl").read_text(encoding="utf-8") == "talk"
    assert not ak._key_homes_root().exists()


def test_no_key_folder_for_a_login_pane_or_another_cli(store: CliProfilesStore, home: Path) -> None:
    login = store.create(agent_key="mcode", name="Work", scope="en")
    key = ak.create("goose", "a", PLAIN_KEY, scope="openrouter")
    assert ak.prepare_key_home("mcode", login["id"], PANE) == {}
    assert ak.prepare_key_home("goose", key["id"], PANE) == {}
    assert ak.prepare_key_home("mcode", "", PANE) == {}
    assert not (home / ".navide-panes" / ak.KEY_HOMES_DIR).exists()


def test_an_unsafe_pane_id_gets_no_folder(store: CliProfilesStore, home: Path) -> None:
    key = ak.create("mcode", "a", PLAIN_KEY, scope="en")
    assert ak.prepare_key_home("mcode", key["id"], "..") == {}
    assert ak.prepare_key_home("mcode", key["id"], "a/b") == {}


def test_without_symbolic_links_the_pane_runs_on_the_sign_in(
    store: CliProfilesStore, home: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ak.osplat.paths, "symlinks_available", lambda: False)
    key = ak.create("pi", "a", ANTHROPIC_KEY, scope="anthropic")
    assert ak.prepare_key_home("pi", key["id"], PANE) == {}


# ── pi: an auth.json naming the variable, sessions shared ────────────────────


def test_a_pi_key_pane_gets_an_auth_file_that_holds_no_key(store: CliProfilesStore, home: Path) -> None:
    real = home / ".pi" / "agent"
    (real / "sessions").mkdir(parents=True)
    (real / "settings.json").write_text("{}", encoding="utf-8")
    (real / "auth.json").write_text(json.dumps({"openai-codex": {"type": "oauth", "access": "a"}}), encoding="utf-8")
    key = ak.create("pi", "a", ANTHROPIC_KEY, scope="anthropic")

    assert ak.pane_env("pi", key["id"]) == {"NAVIDE_PI_API_KEY": ANTHROPIC_KEY}
    env = ak.prepare_key_home("pi", key["id"], PANE)

    folder = Path(env["PI_CODING_AGENT_DIR"])
    auth = json.loads((folder / "auth.json").read_text(encoding="utf-8"))
    assert auth == {"anthropic": {"type": "api_key", "key": "$NAVIDE_PI_API_KEY"}}
    assert env["PI_CODING_AGENT_SESSION_DIR"] == str(real / "sessions")
    assert (folder / "settings.json").is_symlink()
    assert ANTHROPIC_KEY not in json.dumps(env)


def test_a_pi_xai_key_is_taken_for_xai(store: CliProfilesStore) -> None:
    assert ak.create("pi", "a", XAI_KEY, scope="xai")["scope"] == "xai"
    with pytest.raises(ak.ApiKeyError) as err:
        ak.create("pi", "b", XAI_KEY, scope="anthropic")
    assert err.value.code == "wrong-vendor"


# ── goose: provider and model beside the key ─────────────────────────────────


def _goose_config(home: Path, provider: str) -> None:
    folder = home / "AppData" / "Roaming" / "Block" / "goose" / "config" if os.name == "nt" else home / ".config" / "goose"
    folder.mkdir(parents=True)
    (folder / "config.yaml").write_text(f"GOOSE_PROVIDER: {provider}\nGOOSE_MODEL: my-model\n", encoding="utf-8")


def test_a_goose_key_keeps_the_users_model_for_the_same_provider(store: CliProfilesStore, home: Path) -> None:
    _goose_config(home, "anthropic")
    key = ak.create("goose", "a", ANTHROPIC_KEY, scope="anthropic")
    assert ak.pane_env("goose", key["id"]) == {"GOOSE_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": ANTHROPIC_KEY}


def test_a_goose_key_for_another_provider_starts_on_its_default_model(store: CliProfilesStore, home: Path) -> None:
    _goose_config(home, "anthropic")
    key = ak.create("goose", "a", PLAIN_KEY, scope="openrouter")
    assert ak.pane_env("goose", key["id"]) == {
        "GOOSE_PROVIDER": "openrouter",
        "GOOSE_MODEL": "anthropic/claude-sonnet-5.5",
        "OPENROUTER_API_KEY": PLAIN_KEY,
    }


def test_a_goose_key_without_a_config_starts_on_the_default_model(store: CliProfilesStore, home: Path) -> None:
    key = ak.create("goose", "a", PLAIN_KEY, scope="google")
    assert ak.pane_env("goose", key["id"])["GOOSE_MODEL"] == "gemini-2.5-pro"


def test_every_goose_key_provider_has_a_variable_and_a_default_model() -> None:
    for scope, (variable, model) in goose_vendor.GOOSE_API_KEY_PROVIDERS.items():
        assert variable.endswith("_API_KEY") and model, scope
    assert ak.delivery_view()["goose"]["scopes"] == list(goose_vendor.GOOSE_API_KEY_PROVIDERS)


# ── openclaw and hermes: which providers' keys would go unused ───────────────


def test_openclaw_names_the_providers_a_stored_profile_wins_for(store: CliProfilesStore, home: Path) -> None:
    (home / ".openclaw").mkdir()
    (home / ".openclaw" / "openclaw.json").write_text(json.dumps({"auth": {"profiles": {
        "anthropic:default": {"provider": "anthropic", "mode": "token"},
        "ollama:local": {"provider": "ollama", "mode": "api_key"},
    }}}), encoding="utf-8")
    assert ak.delivery_view()["openclaw"]["keyIgnoredScopes"] == ["anthropic"]
    key = ak.create("openclaw", "a", PLAIN_KEY, scope="openrouter")
    assert ak.pane_env("openclaw", key["id"]) == {"OPENROUTER_API_KEY": PLAIN_KEY}


def test_hermes_names_the_providers_its_env_file_sets(store: CliProfilesStore, home: Path) -> None:
    hermes_home = home / "AppData" / "Local" / "hermes" if os.name == "nt" else home / ".hermes"
    hermes_home.mkdir(parents=True)
    (hermes_home / ".env").write_text("# keys\nexport OPENROUTER_API_KEY=\"x\"\nOTHER=1\n", encoding="utf-8")
    assert ak.delivery_view()["hermes"]["keyIgnoredScopes"] == ["openrouter"]
    key = ak.create("hermes", "a", PLAIN_KEY, scope="openai")
    assert ak.pane_env("hermes", key["id"]) == {"OPENAI_API_KEY": PLAIN_KEY}


def test_an_unreadable_config_names_no_provider(home: Path) -> None:
    (home / ".openclaw").mkdir()
    (home / ".openclaw" / "openclaw.json").write_text("{ not json", encoding="utf-8")
    assert ak.delivery_view()["openclaw"]["keyIgnoredScopes"] == []
