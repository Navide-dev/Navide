"""API key accounts for the CLIs that take a key from the pane's environment:
grok, kimi, cursor, droid, kilo, muse, copilot and antigravity. The key reaches
only the pane that runs on the account, and an antigravity key pane gets the
settings its CLI needs in its own shim, nobody else's."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

import agent_team_backend.app as app
from agent_team_backend import api_key_accounts as ak
from agent_team_backend.credential_vault import CredentialVault
from agent_team_backend.mcp_server import pane_home
from agent_team_backend.mcp_server import wiring as plan_mcp_wiring
from agent_team_backend.profiles_store import CliProfilesStore

# Split so no scanner reads these as real credentials.
FILLER = "fake" + "fake" + "fake" + "fake"
ANTHROPIC_KEY = "sk-ant-" + "api03-" + FILLER
XAI_KEY = "xai-" + FILLER
GEMINI_KEY = "AI" + "za" + FILLER
GITHUB_FINE_GRAINED = "github_" + "pat_" + FILLER
GITHUB_OAUTH = "gh" + "o_" + FILLER
GITHUB_CLASSIC = "gh" + "p_" + FILLER
PLAIN_KEY = "key" + "-" + FILLER

#: Each CLI, a key it accepts, and the variable that carries it.
VENDORS: dict[str, tuple[str, str]] = {
    "grok": (XAI_KEY, "XAI_API_KEY"),
    "kimi": (PLAIN_KEY, "KIMI_MODEL_API_KEY"),
    "cursor": (PLAIN_KEY, "CURSOR_API_KEY"),
    "droid": (PLAIN_KEY, "FACTORY_API_KEY"),
    "kilo": (PLAIN_KEY, "KILO_API_KEY"),
    "muse": (PLAIN_KEY, "META_API_KEY"),
    "copilot": (GITHUB_FINE_GRAINED, "COPILOT_GITHUB_TOKEN"),
    "antigravity": (GEMINI_KEY, "GEMINI_API_KEY"),
}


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


@pytest.mark.parametrize("agent", sorted(VENDORS))
def test_the_cli_takes_keys_through_the_pane_environment(agent: str) -> None:
    assert agent in ak.SUPPORTED_AGENT_KEYS
    view = ak.delivery_view()[agent]
    assert view["method"] == "env"
    assert view["readableByOtherPrograms"] is True
    assert view["perPane"] is True


@pytest.mark.parametrize("agent", sorted(VENDORS))
def test_the_key_goes_only_into_its_own_pane(store: CliProfilesStore, vault: CredentialVault, agent: str) -> None:
    secret, variable = VENDORS[agent]
    key = ak.create(agent, "a", secret)
    login = store.create(agent_key=agent, name="Work")

    env = ak.pane_env(agent, key["id"])
    assert env[variable] == secret
    assert [name for name, value in env.items() if value == secret] == [variable]
    # A pane of the same CLI on its login, or on nothing chosen, gets no key.
    assert ak.pane_env(agent, login["id"]) == {}
    assert ak.pane_env(agent, "") == {}
    assert secret not in json.dumps(store.list())


@pytest.mark.parametrize("agent", sorted(VENDORS))
def test_deleting_the_account_removes_its_key(store: CliProfilesStore, vault: CredentialVault, agent: str) -> None:
    key = ak.create(agent, "a", VENDORS[agent][0])
    ak.delete(key["id"])
    assert store.list()["profiles"] == []
    assert vault.read_app_secret(ak.SECRET_NAME_PREFIX + key["id"]) is None


def test_a_kimi_key_pane_runs_on_kimi_codes_endpoint(store: CliProfilesStore) -> None:
    key = ak.create("kimi", "a", PLAIN_KEY)
    env = ak.pane_env("kimi", key["id"])
    assert env["KIMI_MODEL_NAME"] == "kimi-for-coding"
    assert env["KIMI_MODEL_BASE_URL"] == "https://api.kimi.com/coding/v1"


@pytest.mark.parametrize(
    ("agent", "secret"),
    [
        ("cursor", ANTHROPIC_KEY),
        ("kilo", XAI_KEY),
        ("muse", GEMINI_KEY),
        ("droid", GITHUB_FINE_GRAINED),
        ("grok", GEMINI_KEY),
        ("copilot", XAI_KEY),
        ("antigravity", GITHUB_OAUTH),
        ("kimi", ANTHROPIC_KEY),
    ],
)
def test_another_vendors_key_is_refused(store: CliProfilesStore, agent: str, secret: str) -> None:
    with pytest.raises(ak.ApiKeyError) as err:
        ak.create(agent, "a", secret)
    assert err.value.code == "wrong-vendor"
    assert store.list()["profiles"] == []


@pytest.mark.parametrize("agent", ["grok", "cursor", "droid", "kilo", "muse", "kimi"])
def test_a_key_with_no_known_prefix_is_let_through(store: CliProfilesStore, agent: str) -> None:
    assert ak.create(agent, "a", PLAIN_KEY)["authKind"] == "api-key"


def test_copilot_refuses_a_classic_token(store: CliProfilesStore) -> None:
    with pytest.raises(ak.ApiKeyError) as err:
        ak.create("copilot", "a", GITHUB_CLASSIC)
    assert err.value.code == "classic-token"
    assert store.list()["profiles"] == []


def test_copilot_takes_an_oauth_token(store: CliProfilesStore) -> None:
    key = ak.create("copilot", "a", GITHUB_OAUTH)
    assert ak.pane_env("copilot", key["id"]) == {"COPILOT_GITHUB_TOKEN": GITHUB_OAUTH}


def test_antigravity_takes_only_a_gemini_key(store: CliProfilesStore) -> None:
    with pytest.raises(ak.ApiKeyError) as err:
        ak.create("antigravity", "a", PLAIN_KEY)
    assert err.value.code == "not-gemini-key"


def test_copilot_names_its_own_variable_as_overriding_the_login() -> None:
    from agent_team_backend.cli_vendors.registry import VENDORS as SPECS

    assert SPECS["copilot"].account_switch.shadowing_env[0] == "COPILOT_GITHUB_TOKEN"


# ---- antigravity: the key pane's settings.json ----


URL = "http://127.0.0.1:4567/plan-mcp?pane=p1&t=tok"


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    fake = tmp_path / "home"
    (fake / ".gemini" / "antigravity-cli" / "sessions").mkdir(parents=True)
    (fake / ".gemini" / "antigravity-cli" / "settings.json").write_text(
        json.dumps({"theme": "dark"}), encoding="utf-8",
    )
    monkeypatch.setattr(pane_home, "real_home", lambda: fake)
    return fake


def _folder(home: Path, pane: str = "p1") -> Path:
    return home / pane_home.PANES_DIR_NAME / "antigravity" / pane / ".gemini" / "antigravity-cli"


def _read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def test_a_pane_without_a_key_keeps_the_shared_folder(home: Path) -> None:
    assert pane_home.prepare("antigravity", "p1", URL, "navide") is not None
    assert _folder(home).is_symlink()


def test_a_key_pane_gets_its_own_settings_with_the_gemini_provider(home: Path) -> None:
    real = home / ".gemini" / "antigravity-cli"
    assert pane_home.prepare("antigravity", "p1", URL, "navide", api_key_pane=True) is not None
    folder = _folder(home)
    assert folder.is_dir() and not folder.is_symlink()
    settings = folder / "settings.json"
    assert not settings.is_symlink()
    assert _read(settings) == {"theme": "dark", "modelProvider": "gemini"}
    if os.name != "nt":  # NTFS has no mode bits
        assert oct(settings.stat().st_mode & 0o777) == oct(0o600)
    # Everything else stays the user's, and their own file is not written.
    assert (folder / "sessions").is_symlink()
    assert _read(real / "settings.json") == {"theme": "dark"}
    # The vendor directory's mirror must not adopt the key pane's folder.
    assert real.is_dir() and not (real / ak.API_KEY_PANE_MARKER).exists()


def test_a_key_pane_follows_the_users_later_settings(home: Path) -> None:
    pane_home.prepare("antigravity", "p1", URL, "navide", api_key_pane=True)
    (home / ".gemini" / "antigravity-cli" / "settings.json").write_text(json.dumps({"theme": "light"}), encoding="utf-8")
    pane_home.prepare("antigravity", "p1", URL, "navide", api_key_pane=True)
    assert _read(_folder(home) / "settings.json") == {"theme": "light", "modelProvider": "gemini"}


def test_the_same_pane_back_on_its_login_gets_the_shared_folder_again(home: Path) -> None:
    real = home / ".gemini" / "antigravity-cli"
    pane_home.prepare("antigravity", "p1", URL, "navide", api_key_pane=True)
    (_folder(home) / "new-session.json").write_text("{}", encoding="utf-8")  # made by the CLI

    pane_home.prepare("antigravity", "p1", URL, "navide")
    assert _folder(home).is_symlink()
    assert _read(_folder(home) / "settings.json") == {"theme": "dark"}
    assert (real / "new-session.json").is_file()  # moved out, not lost


def test_another_pane_is_not_touched_by_a_key_pane(home: Path) -> None:
    pane_home.prepare("antigravity", "p1", URL, "navide", api_key_pane=True)
    pane_home.prepare("antigravity", "p2", URL, "navide")
    assert _folder(home, "p2").is_symlink()


def test_a_shim_without_key_settings_ignores_the_flag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = tmp_path / "home"
    (fake / ".kimi-code").mkdir(parents=True)
    (fake / ".kimi-code" / "config.toml").write_text("[providers]", encoding="utf-8")
    monkeypatch.setattr(pane_home, "real_home", lambda: fake)
    _, root = pane_home.prepare("kimi", "p1", URL, "navide", api_key_pane=True)  # type: ignore[misc]
    assert (Path(root) / "config.toml").is_symlink()


def test_wiring_hands_the_key_pane_flag_to_the_shim(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[bool] = []

    def prepare(*_: object, api_key_pane: bool = False, **__: object) -> None:
        seen.append(api_key_pane)
        return None

    monkeypatch.setattr(pane_home, "prepare", prepare)
    monkeypatch.setattr(pane_home, "unavailable_reason", lambda _agent: None)
    plan_mcp_wiring.wire_command("antigravity", "agy", 4567, "p1", {}, api_key_pane=True)
    plan_mcp_wiring.wire_command("antigravity", "agy", 4567, "p2", {})
    assert seen == [True, False]
