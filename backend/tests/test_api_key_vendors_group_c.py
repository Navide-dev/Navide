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
