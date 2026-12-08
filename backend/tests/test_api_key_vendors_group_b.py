"""API key accounts for the CLIs that take keys from several providers: aider,
opencode and qwen. The account names its provider; the key reaches only the
pane that runs on it, in the form that wins over the CLI's own files."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import agent_team_backend.app as app
from agent_team_backend import api_key_accounts as ak
from agent_team_backend.credential_vault import CredentialVault
from agent_team_backend.mcp_server import wiring as plan_mcp_wiring
from agent_team_backend.profiles_store import CliProfilesStore

# Split so no scanner reads these as real credentials.
FILLER = "fake" + "fake" + "fake" + "fake"
ANTHROPIC_KEY = "sk-ant-" + "api03-" + FILLER
OPENAI_PROJECT_KEY = "sk-" + "proj-" + FILLER
GEMINI_KEY = "AI" + "za" + FILLER
CODING_PLAN_KEY = "sk-" + "sp-" + FILLER
PLAIN_KEY = "key" + "-" + FILLER

OPENCODE_SCOPES = ["anthropic", "openai", "google", "openrouter", "opencode", "vercel", "minimax-coding-plan"]
AIDER_SCOPES = ["openrouter", "openai", "anthropic", "gemini", "deepseek"]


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
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "user-home"
    path.mkdir()
    monkeypatch.setenv("HOME", str(path))
    return path


@pytest.mark.parametrize(
    ("agent", "scopes"), [("opencode", OPENCODE_SCOPES), ("aider", AIDER_SCOPES), ("qwen", ["coding-plan"])]
)
def test_the_cli_takes_keys_for_its_providers(agent: str, scopes: list[str], home: Path) -> None:
    assert agent in ak.SUPPORTED_AGENT_KEYS
    view = ak.delivery_view()[agent]
    assert view["method"] == "env"
    assert view["perPane"] is True
    assert view["readableByOtherPrograms"] is True
    assert view["scopes"] == scopes


@pytest.mark.parametrize("agent", ["opencode", "aider"])
def test_a_key_must_name_its_provider(store: CliProfilesStore, agent: str) -> None:
    for scope in (None, "nobody"):
        with pytest.raises(ak.ApiKeyError) as err:
            ak.create(agent, "a", PLAIN_KEY, scope=scope)
        assert err.value.code == "invalid-scope"
    assert store.list()["profiles"] == []


def test_opencode_github_copilot_is_not_a_key_provider(store: CliProfilesStore) -> None:
    with pytest.raises(ak.ApiKeyError) as err:
        ak.create("opencode", "a", PLAIN_KEY, scope="github-copilot")
    assert err.value.code == "invalid-scope"


def test_the_account_keeps_its_provider_not_its_key(store: CliProfilesStore) -> None:
    key = ak.create("opencode", "a", ANTHROPIC_KEY, scope="anthropic")
    assert key["scope"] == "anthropic"
    assert ANTHROPIC_KEY not in json.dumps(store.list())


@pytest.mark.parametrize(
    ("agent", "scope", "secret"),
    [
        ("opencode", "anthropic", OPENAI_PROJECT_KEY),
        ("opencode", "openai", ANTHROPIC_KEY),
        ("opencode", "openrouter", GEMINI_KEY),
        ("aider", "gemini", ANTHROPIC_KEY),
        ("aider", "deepseek", OPENAI_PROJECT_KEY),
    ],
)
def test_another_vendors_key_is_refused_for_the_provider(
    store: CliProfilesStore, agent: str, scope: str, secret: str,
) -> None:
    with pytest.raises(ak.ApiKeyError) as err:
        ak.create(agent, "a", secret, scope=scope)
    assert err.value.code == "wrong-vendor"
    assert store.list()["profiles"] == []


@pytest.mark.parametrize(
    ("agent", "scope", "secret"),
    [
        ("opencode", "anthropic", ANTHROPIC_KEY),
        ("opencode", "openai", OPENAI_PROJECT_KEY),
        ("opencode", "google", GEMINI_KEY),
        ("opencode", "openrouter", PLAIN_KEY),
        ("aider", "gemini", GEMINI_KEY),
        ("aider", "deepseek", PLAIN_KEY),
    ],
)
def test_the_providers_own_key_is_taken(store: CliProfilesStore, agent: str, scope: str, secret: str) -> None:
    assert ak.create(agent, "a", secret, scope=scope)["scope"] == scope


def test_an_aider_key_pane_gets_the_flag_that_outranks_every_env_file(store: CliProfilesStore) -> None:
    key = ak.create("aider", "a", PLAIN_KEY, scope="openrouter")
    login = store.create(agent_key="aider", name="Work", scope="openrouter")
    assert ak.pane_env("aider", key["id"]) == {"AIDER_API_KEY": "openrouter=" + PLAIN_KEY}
    assert ak.pane_env("aider", login["id"]) == {}


def test_a_qwen_key_goes_in_as_the_coding_plan_variable(store: CliProfilesStore) -> None:
    key = ak.create("qwen", "a", CODING_PLAN_KEY)
    assert key["scope"] == "coding-plan"
    assert ak.pane_env("qwen", key["id"]) == {"BAILIAN_CODING_PLAN_API_KEY": CODING_PLAN_KEY}


@pytest.mark.parametrize(("secret", "code"), [(PLAIN_KEY, "not-coding-plan-key"), (ANTHROPIC_KEY, "wrong-vendor")])
def test_qwen_takes_only_a_coding_plan_key(store: CliProfilesStore, secret: str, code: str) -> None:
    with pytest.raises(ak.ApiKeyError) as err:
        ak.create("qwen", "a", secret)
    assert err.value.code == code
    assert store.list()["profiles"] == []


@pytest.mark.parametrize(
    ("settings", "ignored"),
    [
        (None, False),
        ({}, False),
        ({"security": {"auth": {"selectedType": "openai"}}}, False),
        ({"security": {"auth": {"selectedType": "qwen-oauth"}}}, True),
        ({"security": {"auth": {"selectedType": "anthropic"}}}, True),
    ],
)
def test_qwen_says_when_its_sign_in_leaves_the_key_unused(home: Path, settings: dict | None, ignored: bool) -> None:
    if settings is not None:
        (home / ".qwen").mkdir()
        (home / ".qwen" / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
    assert ak.delivery_view()["qwen"]["keyIgnoredNow"] is ignored
    assert ak.delivery_view()["aider"]["keyIgnoredNow"] is False


def test_an_opencode_key_pane_carries_the_key_in_navides_own_variable(store: CliProfilesStore) -> None:
    key = ak.create("opencode", "a", ANTHROPIC_KEY, scope="anthropic")
    assert ak.pane_env("opencode", key["id"]) == {"NAVIDE_OPENCODE_API_KEY": ANTHROPIC_KEY}


def _wired_env() -> dict[str, str]:
    """What Navide's MCP wiring leaves in an opencode pane's environment."""
    env: dict[str, str] = {}
    plan_mcp_wiring.wire_command("opencode", "opencode", 4321, "pane-1", env, "")
    assert "OPENCODE_CONFIG_CONTENT" in env
    return env


def test_an_opencode_key_pane_points_its_provider_at_the_variable(store: CliProfilesStore) -> None:
    key = ak.create("opencode", "a", ANTHROPIC_KEY, scope="anthropic")
    env = _wired_env()
    before = json.loads(env["OPENCODE_CONFIG_CONTENT"])
    env.update(ak.pane_env("opencode", key["id"]))

    assert ak.apply_pane_config("opencode", {ak.PANE_KEY_METADATA_KEY: key["id"]}, env) is None

    document = json.loads(env["OPENCODE_CONFIG_CONTENT"])
    assert document["provider"] == {"anthropic": {"options": {"apiKey": "{env:NAVIDE_OPENCODE_API_KEY}"}}}
    assert {name: value for name, value in document.items() if name != "provider"} == before
    assert ANTHROPIC_KEY not in env["OPENCODE_CONFIG_CONTENT"]


def test_an_opencode_key_merges_into_the_users_provider_options(store: CliProfilesStore) -> None:
    key = ak.create("opencode", "a", PLAIN_KEY, scope="openrouter")
    env = {"OPENCODE_CONFIG_CONTENT": json.dumps({"provider": {"openrouter": {"options": {"timeout": 5}}}})}
    ak.apply_pane_config("opencode", {ak.PANE_KEY_METADATA_KEY: key["id"]}, env)
    options = json.loads(env["OPENCODE_CONFIG_CONTENT"])["provider"]["openrouter"]["options"]
    assert options == {"timeout": 5, "apiKey": "{env:NAVIDE_OPENCODE_API_KEY}"}


def test_an_opencode_pane_without_a_key_keeps_its_config_byte_for_byte(store: CliProfilesStore) -> None:
    login = store.create(agent_key="opencode", name="Work", scope="anthropic")
    ak.create("opencode", "a", ANTHROPIC_KEY, scope="anthropic")
    for metadata in ({}, {"profile_id": login["id"]}, {ak.PANE_KEY_METADATA_KEY: login["id"]}):
        env = _wired_env()
        before = dict(env)
        assert ak.apply_pane_config("opencode", metadata, env) is None
        assert env == before


def test_another_clis_key_pane_is_not_given_a_config_document(store: CliProfilesStore) -> None:
    key = ak.create("aider", "a", PLAIN_KEY, scope="openrouter")
    env: dict[str, str] = {}
    ak.apply_pane_config("aider", {ak.PANE_KEY_METADATA_KEY: key["id"]}, env)
    assert env == {}


def test_an_unusable_config_document_is_left_alone_and_said(store: CliProfilesStore) -> None:
    key = ak.create("opencode", "a", ANTHROPIC_KEY, scope="anthropic")
    env = {"OPENCODE_CONFIG_CONTENT": "[1]"}
    warning = ak.apply_pane_config("opencode", {ak.PANE_KEY_METADATA_KEY: key["id"]}, env)
    assert warning and ANTHROPIC_KEY not in warning
    assert env == {"OPENCODE_CONFIG_CONTENT": "[1]"}
