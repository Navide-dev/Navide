"""Agents and API key accounts (plan 0-2-55-api-cli_d62071, F3 and F6).

A key spends money, so an agent may open a pane on it, or switch to it, only
when the user turned allowAgents on for that key. Off, it is refused as before
and the error says where the user turns it on. cli_accounts_list says which
kind every account is and, for a key, whether agents may use it.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import agent_team_backend.app as app
from agent_team_backend import account_homes, agent_messaging, arena, arena_estimate, channels
from agent_team_backend import api_key_accounts as ak
from agent_team_backend import claude_switch_dirs, cli_handoff, commander_service, commander_swap, pane_cli_switch
from agent_team_backend.channels import account_menu
from agent_team_backend.credential_vault import CredentialVault
from agent_team_backend.db import Database
from agent_team_backend.guard import runtime as guard_runtime
from agent_team_backend.guard.store import GuardStore
from agent_team_backend.mcp_server import arena_tools, open_agent_account, pane_cli_tool, wiring
from agent_team_backend.mcp_server import server as plan_mcp
from agent_team_backend.profiles_store import CliProfilesStore

from .commander_fakes import World, service

# Split so no scanner reads these as real credentials.
ANTHROPIC_KEY = "sk-ant-" + "api03-" + "fakefakefake" + "7F2A"
OPENAI_KEY = "sk-" + "proj-" + "fakefakefake" + "9C1B"


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> CliProfilesStore:
    vault = CredentialVault(
        root=tmp_path / "root",
        real_home=tmp_path / "home",
        security_runner=lambda args, input_text=None: (1, ""),
        platform="linux",
    )
    monkeypatch.setattr(app, "credential_vault", vault)
    monkeypatch.setattr(ak, "_codex_system_config", lambda: tmp_path / "system-config.toml")
    monkeypatch.setattr(ak.osplat, "impl_name", "_linux")
    s = CliProfilesStore(path=tmp_path / "cli-profiles.json", profiles_root=tmp_path / "root")
    monkeypatch.setattr(app, "cli_profiles_store", s)
    return s


def _ctx(pane_id: str = "pa") -> Any:
    params = {"pane": pane_id, "t": wiring.caller_token(pane_id)}
    return SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(query_params=params)))


@pytest.fixture
def caller() -> Any:
    agent_messaging._reset_for_test()
    agent_messaging.register("pa", "caller", "/ws/alpha", agent_key="claude")
    yield _ctx("pa")
    agent_messaging._reset_for_test()


# ── cli_open_agent account=<key id> ─────────────────────────────────────────


def test_a_key_agents_may_not_use_is_refused_and_says_where_to_allow_it(store: CliProfilesStore) -> None:
    key = ak.create("claude", "a", ANTHROPIC_KEY)["id"]

    refusal = open_agent_account.resolve("claude", key, "", "")

    assert refusal["ok"] is False
    assert refusal["error_code"] == "unsupported"
    assert "Settings → Accounts" in refusal["error"]
    assert ANTHROPIC_KEY not in json.dumps(refusal)


def test_an_allowed_claude_key_is_pinned_to_the_new_pane(store: CliProfilesStore) -> None:
    key = ak.create("claude", "a", ANTHROPIC_KEY)["id"]
    ak.update(key, {"allowAgents": True})

    resolved = open_agent_account.resolve("claude", key, "", "")

    assert isinstance(resolved, open_agent_account.Resolved)
    assert (resolved.mode, resolved.pin, resolved.api_key) == (key, key, True)
    assert open_agent_account.report(resolved, "new-pane", "claude") == {
        "mode": key, "profile_id": key, "runs_on": "api-key", "fixed": True,
    }


def test_the_spawn_runs_an_allowed_claude_key_in_its_own_folder(store: CliProfilesStore) -> None:
    """The pin reaches the one per-pane path that exists: the key account's
    own folder, signed in by its key helper."""
    from agent_team_backend import ws_handlers

    key = ak.create("claude", "a", ANTHROPIC_KEY)["id"]
    ak.update(key, {"allowAgents": True})

    assert ws_handlers._claude_spawn_slot(key) == (key, True)


def test_an_allowed_codex_key_is_pinned_to_the_new_pane(store: CliProfilesStore) -> None:
    """Codex runs one pane on a key in that pane's own CODEX_HOME."""
    key = ak.create("codex", "a", OPENAI_KEY)["id"]
    ak.update(key, {"allowAgents": True})

    resolved = open_agent_account.resolve("codex", key, "", "")

    assert isinstance(resolved, open_agent_account.Resolved)
    assert (resolved.pin, resolved.api_key) == (key, True)
    assert ak.pane_key_for_spawn("codex", resolved.pin, None, resuming=False) == key


def test_a_key_that_cannot_reach_one_pane_is_refused(
    store: CliProfilesStore, monkeypatch: pytest.MonkeyPatch,
) -> None:
    key = ak.create("codex", "a", OPENAI_KEY)["id"]
    ak.update(key, {"allowAgents": True})
    monkeypatch.setattr(ak, "delivery", lambda agent_key: SimpleNamespace(method="config-file", per_pane=False))

    refusal = open_agent_account.resolve("codex", key, "", "")

    assert refusal["error_code"] == "unsupported"
    assert "cli_account_switch" in refusal["error"]


def test_an_allowed_env_key_is_pinned_to_the_new_pane(
    store: CliProfilesStore, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A CLI that takes its key from the environment: the pin is what puts
    the key into that pane's environment (ak.pane_env reads it)."""
    from agent_team_backend.cli_vendors.base import API_KEY_ENV

    row = {"id": "k-env", "agentKey": "grok", "name": "Grok key", "authKind": "api-key", "allowAgents": True}
    store_doc = {"profiles": [row], "defaults": {}, "defaultNames": {}, "paneDefaults": {}}
    monkeypatch.setattr(store, "list", lambda: store_doc)
    monkeypatch.setattr(ak, "delivery", lambda agent_key: SimpleNamespace(method=API_KEY_ENV, per_pane=True))

    resolved = open_agent_account.resolve("grok", "k-env", "", "")

    assert isinstance(resolved, open_agent_account.Resolved)
    assert resolved.pin == "k-env"


# ── cli_account_switch onto a key ───────────────────────────────────────────


class _Ui:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, workspace_path: str, kind: str, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        return {"ok": True, "result": {"status": "switched-pane", "from": "A", "to": "B"}}


@pytest.fixture
def ui(monkeypatch: pytest.MonkeyPatch) -> _Ui:
    fake = _Ui()
    monkeypatch.setattr(plan_mcp, "_ui_request", fake)
    monkeypatch.setattr(app, "account_switch_log", SimpleNamespace(
        record_request=lambda **kw: None, finish=lambda *a, **kw: True,
    ), raising=False)
    return fake


def test_switching_to_a_key_agents_may_not_use_is_refused(
    store: CliProfilesStore, caller: Any, ui: _Ui,
) -> None:
    key = ak.create("claude", "a", ANTHROPIC_KEY)["id"]

    answer = asyncio.run(plan_mcp.cli_account_switch(caller, agent="claude", profile_id=key, reason="x", pane_id="pa"))

    assert answer["error_code"] == "api-key-account"
    assert "Settings → Accounts" in answer["error"]
    assert ui.calls == []


def test_an_allowed_claude_key_moves_one_pane(store: CliProfilesStore, caller: Any, ui: _Ui) -> None:
    key = ak.create("claude", "a", ANTHROPIC_KEY)["id"]
    ak.update(key, {"allowAgents": True})

    answer = asyncio.run(plan_mcp.cli_account_switch(caller, agent="claude", profile_id=key, reason="x", pane_id="pa"))

    assert answer["status"] == "switched-pane"
    assert ui.calls[0]["args"]["profileId"] == key
    assert ui.calls[0]["args"]["paneId"] == "pa"


def test_an_allowed_claude_key_never_becomes_the_live_login(
    store: CliProfilesStore, caller: Any, ui: _Ui,
) -> None:
    key = ak.create("claude", "a", ANTHROPIC_KEY)["id"]
    ak.update(key, {"allowAgents": True})

    answer = asyncio.run(plan_mcp.cli_account_switch(caller, agent="claude", profile_id=key, reason="x"))

    assert answer["error_code"] == "unsupported"
    assert "pane_id" in answer["error"]
    assert ui.calls == []


def test_an_allowed_codex_key_becomes_the_live_login(store: CliProfilesStore, caller: Any, ui: _Ui) -> None:
    key = ak.create("codex", "a", OPENAI_KEY)["id"]
    ak.update(key, {"allowAgents": True})

    asyncio.run(plan_mcp.cli_account_switch(caller, agent="codex", profile_id=key, reason="x"))

    assert ui.calls[0]["args"]["profileId"] == key
    assert "paneId" not in ui.calls[0]["args"]


# ── cli_accounts_list ───────────────────────────────────────────────────────


def test_accounts_list_names_every_kind_and_whether_agents_may_use_a_key(
    store: CliProfilesStore, caller: Any, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agent_team_backend.mcp_server import pane_accounts

    monkeypatch.setattr(pane_accounts, "pane_rows", lambda doc, agent: [])
    login = store.create(agent_key="claude", name="Work")
    shut = ak.create("claude", "shut", ANTHROPIC_KEY)
    allowed = ak.create("codex", "open", OPENAI_KEY)
    ak.update(allowed["id"], {"allowAgents": True})

    result = asyncio.run(plan_mcp.cli_accounts_list(caller))

    rows = {row["id"]: row for row in result["accounts"]}
    assert rows[login["id"]]["authKind"] == "login"
    assert "allowAgents" not in rows[login["id"]]
    assert (rows[shut["id"]]["authKind"], rows[shut["id"]]["allowAgents"]) == ("api-key", False)
    assert (rows[allowed["id"]]["authKind"], rows[allowed["id"]]["allowAgents"]) == ("api-key", True)
    assert "last4" not in json.dumps(result)
    assert ANTHROPIC_KEY not in json.dumps(result) and OPENAI_KEY not in json.dumps(result)


# ── Telegram /account (F6) ──────────────────────────────────────────────────


def test_the_chat_menu_marks_an_allowed_key_as_billed_per_use() -> None:
    row = account_menu.AccountRow.from_window({"id": "k1", "label": "Team key", "apiKey": True, "signedOut": True})

    assert row.api_key is True
    assert row.shown("en-US") == "Team key · API key, billed per use"


def test_every_language_words_the_key_row_and_the_pane_switch() -> None:
    for lang, table in account_menu.STRINGS.items():
        assert table["api_key"], lang
        assert "{to}" in table["ok_pane"], lang
        if lang != "en-US":
            assert table["api_key"] != account_menu.STRINGS["en-US"]["api_key"], lang
            assert table["ok_pane"] != account_menu.STRINGS["en-US"]["ok_pane"], lang


def test_the_chat_moves_only_its_own_pane_onto_a_key(
    store: CliProfilesStore, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agent_team_backend import channels

    key = ak.create("claude", "a", ANTHROPIC_KEY)["id"]
    login = store.create(agent_key="claude", name="Work")["id"]
    asked: list[dict[str, Any]] = []

    async def request(**kwargs: Any) -> dict[str, Any]:
        asked.append(kwargs)
        return {"status": "switched-pane"}

    monkeypatch.setattr(plan_mcp, "request_account_switch", request)
    monkeypatch.setattr(channels, "_audit_account_switch", lambda *a: None)
    agent_messaging._reset_for_test()
    agent_messaging.register("pa", "main", "/ws/alpha", agent_key="claude")
    seams = channels.default_seams()

    asyncio.run(seams.switch_account("pa", key, "__default__", "telegram:1"))
    asyncio.run(seams.switch_account("pa", login, "__default__", "telegram:1"))
    agent_messaging._reset_for_test()

    assert asked[0]["pane_id"] == "pa"
    assert asked[1]["pane_id"] == ""


# ── A pane an agent opens with no account follows the pane default ──────────


def _key_as_pane_default(store: CliProfilesStore, *, allow: bool) -> str:
    key = ak.create("claude", "a", ANTHROPIC_KEY)["id"]
    if allow:
        ak.update(key, {"allowAgents": True})
    store.set_pane_default("claude", key)
    return key


@pytest.mark.parametrize("account", ["", "inherit", "active"])
def test_an_agent_following_a_default_key_it_may_not_use_is_refused(
    store: CliProfilesStore, account: str,
) -> None:
    key = _key_as_pane_default(store, allow=False)

    refusal = open_agent_account.resolve("claude", account, "", "")

    assert refusal["ok"] is False
    assert refusal["error_code"] == "agents-not-allowed"
    assert key in refusal["error"] and "Settings → Accounts" in refusal["error"]
    assert refusal["error"].endswith("no pane was opened")


def test_a_user_pane_still_follows_the_default_key(store: CliProfilesStore) -> None:
    """The window's own spawn never goes through the agent gate: a pane the
    user opens with no account runs on the key chosen for new panes."""
    from agent_team_backend import ws_handlers

    key = _key_as_pane_default(store, allow=False)

    assert ws_handlers._claude_spawn_slot("") == (key, True)


@pytest.mark.parametrize("agent", ["claude", "codex"])
def test_a_pane_an_agent_creates_through_ui_invoke_needs_the_key_allowed(
    store: CliProfilesStore, caller: Any, ui: _Ui, agent: str,
) -> None:
    from agent_team_backend import ws_handlers

    if agent == "claude":
        key = _key_as_pane_default(store, allow=False)
        # What the user's own pane, which never comes this way, runs on: as before.
        assert ws_handlers._claude_spawn_slot("") == (key, True)
    else:
        key = ak.create("codex", "a", OPENAI_KEY)["id"]
        store.set_default("codex", key)

    def create(ctx: Any, name: str = agent) -> dict[str, Any]:
        return asyncio.run(plan_mcp.ui_invoke("", "ui.pane.create", ctx, {"agent": name}))

    refusal = create(caller)

    assert refusal["ok"] is False and refusal["result"] is None
    assert refusal["error_code"] == "agents-not-allowed" and key in refusal["error"]
    assert ui.calls == []
    # Navide's own credential passes no check: a CLI wired without a pane id carries it.
    assert create(commander_swap._host_ctx()) == refusal
    # Another CLI is not held up. With none named the window is asked, and it refuses (App.vue).
    assert create(caller, "terminal")["ok"] is True
    assert create(caller, "")["ok"] is True
    ak.update(key, {"allowAgents": True})
    assert create(caller)["ok"] is True
    assert [call["action"] for call in ui.calls] == ["ui.pane.create"] * 3


def test_an_agent_may_follow_a_default_key_once_it_is_allowed(store: CliProfilesStore) -> None:
    from agent_team_backend import ws_handlers

    key = _key_as_pane_default(store, allow=True)

    resolved = open_agent_account.resolve("claude", "", "", "")

    assert isinstance(resolved, open_agent_account.Resolved)
    assert resolved.pin == ""
    assert ws_handlers._claude_spawn_slot(resolved.pin) == (key, True)


def test_routing_probe_sees_the_default_key_an_agent_may_not_use(store: CliProfilesStore) -> None:
    from agent_team_backend import cli_routing

    probe = cli_routing.make_probe(
        profiles=store.list,
        login_state=lambda agent, slot, profile: "ok",
        snapshot=lambda agent, slot, live: None,
        supported_agents=("claude",),
    )
    key = _key_as_pane_default(store, allow=False)

    assert asyncio.run(probe("claude", "")) == "agents-not-allowed"
    assert asyncio.run(probe("claude", "active")) == "agents-not-allowed"
    ak.update(key, {"allowAgents": True})
    assert asyncio.run(probe("claude", "")) is None


def test_an_agent_following_a_codex_live_key_it_may_not_use_is_refused(store: CliProfilesStore) -> None:
    """A slot-key CLI can hold a key as its live login: a pane opened with no
    account and no pane default runs on it."""
    key = ak.create("codex", "a", OPENAI_KEY)["id"]
    store.set_default("codex", key)

    refusal = open_agent_account.resolve("codex", "", "", "")

    assert refusal["error_code"] == "agents-not-allowed"
    ak.update(key, {"allowAgents": True})
    assert isinstance(open_agent_account.resolve("codex", "", "", ""), open_agent_account.Resolved)


# ── The same for a CLI whose key reaches a pane by being named (kimi, goose) ──

PLAIN_KEY = "key" + "-" + "fake" * 4


def _env_key_as_pane_default(store: CliProfilesStore, agent: str, scope: str | None, *, allow: bool) -> str:
    key = ak.create(agent, "a", PLAIN_KEY, scope=scope)["id"]
    if allow:
        ak.update(key, {"allowAgents": True})
    store.set_pane_default(agent, key)
    return key


@pytest.mark.parametrize(("agent", "scope"), [("kimi", None), ("goose", "openrouter")])
def test_an_agent_on_active_is_refused_a_default_key_it_may_not_use(
    store: CliProfilesStore, agent: str, scope: str | None,
) -> None:
    key = _env_key_as_pane_default(store, agent, scope, allow=False)

    refusal = open_agent_account.resolve(agent, "active", "", "")

    assert refusal["error_code"] == "agents-not-allowed"
    assert key in refusal["error"]


@pytest.mark.parametrize(("agent", "scope"), [("kimi", None), ("goose", "openrouter")])
def test_an_agent_on_active_names_an_allowed_default_key(
    store: CliProfilesStore, agent: str, scope: str | None,
) -> None:
    """The backend adds no key to a pane that names none, so the allowed key
    chosen for new panes is named for the agent's pane."""
    key = _env_key_as_pane_default(store, agent, scope, allow=True)

    resolved = open_agent_account.resolve(agent, "active", "", "")

    assert isinstance(resolved, open_agent_account.Resolved)
    assert (resolved.pin, resolved.api_key) == (key, True)
    assert open_agent_account.report(resolved, "", agent)["runs_on"] == "api-key"


# ── cli_set_cli and cli_multi_ask ───────────────────────────────────────────


@pytest.fixture
def tools(caller: Any, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Both tools up to the point where something would start; the list says
    what did."""
    agent_messaging.register("pc", "child", "/ws/alpha", agent_key="opencode", spawned_by="pa", opened_by="pa")
    monkeypatch.setattr(commander_swap, "_missing_clis", lambda: set())
    monkeypatch.setattr(pane_cli_switch, "_audit", lambda *a, **kw: None)
    started: list[str] = []

    async def switch(pane: Any, agent_key: str, **kw: Any) -> dict[str, Any]:
        started.append("cli_set_cli")
        return {"ok": True}

    async def estimate(*a: Any, **kw: Any) -> dict[str, Any]:
        started.append("cli_multi_ask")  # past the check; stopped here, before a run is made
        return {"over_budget": True}

    monkeypatch.setattr(pane_cli_switch, "switch_pane_cli", switch)
    monkeypatch.setattr(arena_estimate, "estimate", estimate)
    monkeypatch.setattr(arena, "start_answer_run", lambda *a, **kw: pytest.fail("a run was started"))
    return started


async def _use(tool: str, agent: str, account: str = "") -> dict[str, Any]:
    if tool == "cli_set_cli":
        return await pane_cli_tool.cli_set_cli("child", agent, _ctx("pa"), account=account)
    return await arena_tools.cli_multi_ask(_ctx("pa"), question="Which?", answerers=[
        {"agent": "gemini"}, {"agent": agent, "account": account}])


TOOLS = pytest.mark.parametrize("tool", ["cli_set_cli", "cli_multi_ask"])
#: A switch opens no pane, so its refusal does not speak of one.
ENDS = {"cli_set_cli": "", "cli_multi_ask": "; no pane was opened"}


@TOOLS
@pytest.mark.parametrize("guard_on", [True, False])
@pytest.mark.parametrize(("agent", "secret", "scope"), [
    ("claude", ANTHROPIC_KEY, None), ("codex", OPENAI_KEY, None), ("goose", PLAIN_KEY, "openrouter")])
async def test_a_tool_that_starts_a_cli_needs_the_key_allowed(
    store: CliProfilesStore, tools: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    tool: str, guard_on: bool, agent: str, secret: str, scope: str | None,
) -> None:
    # The user's setting on the key, not a Guard rule.
    guard = GuardStore(Database(tmp_path / "guard.db"))
    guard.set_enabled(guard_on)
    monkeypatch.setattr(guard_runtime, "_store", guard)
    key = ak.create(agent, "a", secret, scope=scope)["id"]

    refused = await _use(tool, agent, key)

    assert (refused["ok"], refused["error_code"]) == (False, "agents-not-allowed")
    assert refused["error"] == f"{open_agent_account.api_key_not_allowed(key)}{ENDS[tool]}"
    assert tools == []
    ak.update(key, {"allowAgents": True})
    await _use(tool, agent, key)
    assert tools == [tool]


@TOOLS
@pytest.mark.parametrize("account", ["", "signed-out", "signed-in"])
async def test_a_claude_account_counts_by_where_the_pane_lands(
    store: CliProfilesStore, tools: list[str], monkeypatch: pytest.MonkeyPatch, tool: str, account: str,
) -> None:
    _key_as_pane_default(store, allow=False)
    login = store.create(agent_key="claude", name="Work")["id"]
    monkeypatch.setattr(claude_switch_dirs, "signed_in", lambda _v, slot: slot == login and account == "signed-in")

    out = await _use(tool, "claude", login if account else "")

    # A pane moved with none named goes to the account in use, not to the key for new panes.
    opens = account == "signed-in" or (tool == "cli_set_cli" and not account)
    assert tools == ([tool] if opens else [])
    assert (out.get("error_code") == "agents-not-allowed") is not opens


@pytest.mark.parametrize(("agent", "account"), [
    (" claude ", ""), ("claude", "no-such-account"), ("claude", "__default__")])
async def test_an_answerer_that_names_no_usable_account_lands_on_the_default_key(
    store: CliProfilesStore, tools: list[str], monkeypatch: pytest.MonkeyPatch, agent: str, account: str,
) -> None:
    _key_as_pane_default(store, allow=False)
    monkeypatch.setattr(claude_switch_dirs, "signed_in", lambda _v, slot: slot == "__default__")

    assert (await _use("cli_multi_ask", agent, account))["error_code"] == "agents-not-allowed"
    assert tools == []


def test_a_codex_account_counts_by_where_the_pane_lands(
    store: CliProfilesStore, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The live account is a key agents may not use; the same answer as the spawn's own spawn_slot."""
    key = ak.create("codex", "a", OPENAI_KEY)["id"]
    before, other, signed_out = (store.create(agent_key="codex", name=n)["id"] for n in ("A", "B", "C"))
    monkeypatch.setattr(account_homes, "signed_in", lambda _v, _agent, slot: slot in (before, other))

    def spawn(pin: str) -> str:
        return account_homes.spawn_slot(app.credential_vault, store, "codex", pin, "")[0]

    store.set_default("codex", before)
    assert spawn("") == before
    assert open_agent_account.key_refusal("codex") is None
    store.set_default("codex", key)
    # One login for every pane: naming a login account changes nothing.
    assert open_agent_account.key_refusal("codex", other) is not None
    monkeypatch.setattr(account_homes, "config_dir_switch", lambda _v, _agent: True)
    for _ in range(2):  # before and after a spawn has recorded the switch
        for pin in ("", before, other, signed_out):
            refused = open_agent_account.key_refusal("codex", pin)
            assert (refused is None) is (pin == other), pin
        assert [spawn(p) for p in ("", before, other, signed_out)] == [key, key, other, key]


@TOOLS
@pytest.mark.parametrize(("agent", "secret"), [("codex", OPENAI_KEY), ("kimi", PLAIN_KEY)])
async def test_a_named_key_needs_the_active_key_allowed_too(
    store: CliProfilesStore, tools: list[str], monkeypatch: pytest.MonkeyPatch, tool: str, agent: str, secret: str,
) -> None:
    """With a config home per account the spawn takes no key as a pin: the pane runs on the active account."""
    from agent_team_backend import ws_handlers

    active, named = (ak.create(agent, name, secret + name)["id"] for name in ("a", "b"))
    # Set by hand: with a home per account a kimi key is refused as the active one, so do not fit _key_gate to it.
    store.set_default(agent, active)
    ak.update(named, {"allowAgents": True})
    # One login for every pane: the named key reaches its own pane.
    assert open_agent_account.key_refusal(agent, named) is None
    monkeypatch.setattr(account_homes, "config_dir_switch", lambda _v, _agent: True)
    # What the spawn itself resolves; codex then writes that slot's key into the pane.
    landed = (ws_handlers._codex_account_for_spawn(named, "", login=False, in_real_home=False)[0]
              if agent == "codex" else ws_handlers._kimi_account_for_spawn(named, "", login=False)[2])
    assert landed == active

    refused = await _use(tool, agent, named)

    assert refused["error_code"] == "agents-not-allowed"
    assert refused["error"] == f"{open_agent_account.ACTIVE_KEY_NOT_ALLOWED}{ENDS[tool]}"
    assert tools == []
    # The user's own switch, from the menu or a chat, goes by precheck alone and is not asked about.
    assert await pane_cli_switch.precheck(agent_messaging.get("pc"), agent, named) is None
    ak.update(active, {"allowAgents": True})
    await _use(tool, agent, named)
    assert tools == [tool]
    # The one named still counts, whatever the pane lands on.
    ak.update(named, {"allowAgents": False})
    assert named in (await _use(tool, agent, named))["error"]
    assert tools == [tool]


@pytest.mark.parametrize(("agent", "secret"), [("codex", OPENAI_KEY), ("kimi", PLAIN_KEY)])
def test_opening_on_a_named_key_needs_the_active_key_allowed_too(
    store: CliProfilesStore, monkeypatch: pytest.MonkeyPatch, agent: str, secret: str,
) -> None:
    """cli_open_agent, the same case."""
    from agent_team_backend import ws_handlers

    active, named = (ak.create(agent, name, secret + name)["id"] for name in ("a", "b"))
    # Set by hand: with a home per account a kimi key is refused as the active one, so do not fit _key_gate to it.
    store.set_default(agent, active)
    ak.update(named, {"allowAgents": True})
    # One login for every pane: the named key reaches its own pane.
    assert open_agent_account.resolve(agent, named, "", "").pin == named
    monkeypatch.setattr(account_homes, "config_dir_switch", lambda _v, _agent: True)
    landed = (ws_handlers._codex_account_for_spawn(named, "", login=False, in_real_home=False)[0]
              if agent == "codex" else ws_handlers._kimi_account_for_spawn(named, "", login=False)[2])
    assert landed == active

    refused = open_agent_account.resolve(agent, named, "", "")

    assert isinstance(refused, dict) and refused["error_code"] == "agents-not-allowed"
    assert refused["error"] == f"{open_agent_account.ACTIVE_KEY_NOT_ALLOWED}; no pane was opened"
    ak.update(active, {"allowAgents": True})
    assert open_agent_account.resolve(agent, named, "", "").pin == named
    # On a login, the key that did not reach the pane costs nothing: as before.
    ak.update(active, {"allowAgents": False})
    store.set_default(agent, None)
    assert open_agent_account.resolve(agent, named, "", "").pin == named


@pytest.mark.parametrize(("agent", "account"), [("claude", "login"), ("claude", ""), ("codex", "")])
async def test_moving_a_commander_to_another_cli_goes_on_as_before(
    store: CliProfilesStore, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, agent: str, account: str,
) -> None:
    """The commander window names a claude login or no account at all. Navide's other own calls (a chat's
    wake and new conversation, a plugin's pane, self-improvement) have the second shape."""
    for vendor, secret in (("claude", ANTHROPIC_KEY), ("codex", OPENAI_KEY)):
        ak.create(vendor, "not the one in use", secret)
    if account:
        account = store.create(agent_key="claude", name="Work")["id"]
        monkeypatch.setattr(open_agent_account, "_signed_in", lambda _slot: True)
    monkeypatch.setattr(account_homes, "config_dir_switch", lambda _v, key: key != "claude")

    async def no_window(_workspace: str) -> bool:
        return False

    # The step after the account: a call that gets here was let through.
    monkeypatch.setattr(plan_mcp, "_wait_window_ready", no_window)
    answer = await commander_swap._open_pane(agent, "c", "go on", str(tmp_path), account, "")
    assert answer["error_code"] == "window_not_ready"


@pytest.mark.parametrize("held", ["another home", "the named key", "the user's own home", "a sub-agent"])
def test_resuming_codex_on_a_named_key_needs_the_active_key_allowed_too(
    store: CliProfilesStore, caller: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, held: str,
) -> None:
    """A resumed codex pane takes a key only from the home its conversation is in; else it runs on the active one."""
    from agent_team_backend.cli_vendors.codex import CodexHomeManager

    active, named = (ak.create("codex", name, OPENAI_KEY + name)["id"] for name in ("a", "b"))
    store.set_default("codex", active)
    ak.update(named, {"allowAgents": True})
    real = tmp_path / "home" / ".codex"
    real.mkdir(parents=True, exist_ok=True)
    homes = CodexHomeManager(real_home=real, panes_root=tmp_path / "panes", managed_skills_root=tmp_path / "skills")
    monkeypatch.setattr(app, "codex_home_manager", homes)
    session = "019a0000-0000-7000-8000-00000000000a"
    home = real if held == "the user's own home" else homes.prepare("old")
    rollout = home / "sessions" / "2026" / "12" / "25" / f"rollout-2026-12-25T00-00-00-{session}.jsonl"
    rollout.parent.mkdir(parents=True)
    rollout.write_text("{}\n", encoding="utf-8")
    if held == "the named key":
        ak.apply_pane_key("codex", home, named)
    asked = session
    if held == "a sub-agent":
        # Its own file is in a home with the named key; what opens is the conversation it came from.
        asked, other = session[:-1] + "b", homes.prepare("other")
        ak.apply_pane_key("codex", other, named)
        metas = [{"id": asked, "parent_thread_id": session, "source": {"subagent": {}}}, {"id": session}]
        child = other / "sessions" / f"rollout-2026-12-25T00-00-01-{asked}.jsonl"
        child.parent.mkdir(parents=True)
        child.write_text("".join(json.dumps({"type": "session_meta", "payload": m}) + "\n" for m in metas), encoding="utf-8")
        assert homes.find_session_home(asked) == other
    found = homes.find_session_home(homes.resolve_user_thread_id(asked))
    assert found == home
    # What the spawn itself reads: "" leaves the pane on the active account.
    reaches = ak.pane_key_for_spawn("codex", named, found, resuming=True) == named
    assert reaches is (held == "the named key")

    # The step after the account: a call that gets here was let through.
    monkeypatch.setattr(plan_mcp, "_refuse_unresumable_session", lambda *_a: {"ok": False, "error_code": "let through"})

    def reopen(ctx: Any) -> dict[str, Any]:
        return asyncio.run(plan_mcp.cli_open_agent(
            "codex", "again", "", ctx, workspace_path=str(tmp_path), session_id=asked, account=named))

    answer = reopen(caller)

    assert answer["error_code"] == ("let through" if reaches else "agents-not-allowed")
    if not reaches:
        assert answer["error"] == f"{open_agent_account.ACTIVE_KEY_NOT_ALLOWED}; no pane was opened"
    # Without a conversation the named key reaches its own pane.
    assert open_agent_account.resolve("codex", named, "", "").pin == named
    # Navide's own credential passes no check: a CLI wired without a pane id carries it.
    assert reopen(commander_swap._host_ctx()) == answer
    ak.update(active, {"allowAgents": True})
    assert reopen(caller)["error_code"] == "let through"


@TOOLS
@pytest.mark.parametrize(("agent", "scope"), [("kimi", None), ("goose", "openrouter")])
async def test_a_default_key_named_by_nobody_holds_up_a_new_pane_only(
    store: CliProfilesStore, tools: list[str], tool: str, agent: str, scope: str | None,
) -> None:
    """The window opens no new pane while the key chosen for those is closed (App.vue opensOnClosedKey),
    so asking says so first. A pane moved to another CLI goes to the account in use."""
    _env_key_as_pane_default(store, agent, scope, allow=False)

    await _use(tool, agent)

    assert tools == ([tool] if tool == "cli_set_cli" else [])
    assert ak.pane_env(agent, "") == {}


@TOOLS
async def test_a_default_codex_key_refuses_no_pane_that_names_no_account(
    store: CliProfilesStore, tools: list[str], tool: str,
) -> None:
    """An agent's new codex pane is put on the live login when the key chosen for new panes is closed to agents."""
    login = store.create(agent_key="codex", name="Work")["id"]
    store.set_default("codex", login)
    key = ak.create("codex", "a", OPENAI_KEY)["id"]
    store.set_pane_default("codex", key)

    await _use(tool, "codex")

    assert tools == [tool]
    assert open_agent_account.codex_pin_off_closed_key() == login
    assert ak.pane_key_for_spawn("codex", "", None, resuming=False) == ""
    assert account_homes.spawn_slot(app.credential_vault, store, "codex", "", "")[0] == login


async def test_the_user_switches_onto_any_key(store: CliProfilesStore, tools: list[str]) -> None:
    key = ak.create("codex", "a", OPENAI_KEY)["id"]
    pane = agent_messaging.get("pc")
    assert await pane_cli_switch.precheck(pane, "codex", key) is None
    assert pane_cli_switch.closed_key("codex", key)["error_code"] == "agents-not-allowed"


async def test_a_queued_self_switch_looks_at_the_key_again(
    store: CliProfilesStore, caller: Any, monkeypatch: pytest.MonkeyPatch,
) -> None:
    key = ak.create("codex", "a", OPENAI_KEY)["id"]
    ak.update(key, {"allowAgents": True})
    monkeypatch.setattr(commander_swap, "_missing_clis", lambda: set())
    monkeypatch.setattr(pane_cli_switch, "_audit", lambda *a, **kw: None)
    monkeypatch.setattr(pane_cli_tool, "SELF_SWITCH_POLL_S", 0)
    monkeypatch.setattr(channels, "get_manager", lambda: None)
    actions: list[str] = []
    told: list[str] = []

    async def window(workspace: str, kind: str, **kw: Any) -> dict[str, Any]:
        actions.append(kw["action"])
        return {"ok": True, "result": {"status": "idle"}}

    async def send(to: str, text: str, ctx: Any, **kw: Any) -> dict[str, Any]:
        told.append(text)
        return {"ok": True}

    monkeypatch.setattr(plan_mcp, "_ui_request", window)
    monkeypatch.setattr(plan_mcp, "cli_send", send)
    assert (await pane_cli_tool.cli_set_cli("caller", "codex", caller, account=key))["queued"] is True
    ak.update(key, {"allowAgents": False})  # turned off before the turn ended
    await asyncio.gather(*pane_cli_tool._PENDING)
    assert actions == ["ui.pane.getStatus"]
    assert "agents-not-allowed" in told[0]


@pytest.mark.parametrize("change", ["key turned off", "key made active", "nothing"])
async def test_the_key_is_looked_at_again_after_the_old_cli_wrote_its_handoff(
    store: CliProfilesStore, caller: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str,
) -> None:
    """The old CLI may take a minute and a half to write it. Refused then, the
    pane keeps its CLI and its conversation, and no handoff file is left."""
    agent_messaging.register("pc", "child", "/ws/alpha", agent_key="opencode", spawned_by="pa", opened_by="pa")
    commander_service.configure(service(tmp_path, World()))
    login = store.create(agent_key="codex", name="Work")["id"]
    store.set_default("codex", login)
    key = ak.create("codex", "a", OPENAI_KEY)["id"]
    named = "" if change == "key made active" else key
    ak.update(key, {"allowAgents": bool(named)})
    audits: list[str] = []
    actions: list[str] = []

    async def request_note(pane: Any, new_label: str, stop: asyncio.Event) -> tuple[str, str]:
        if change == "key turned off":
            ak.update(key, {"allowAgents": False})
        elif change == "key made active":
            store.set_default("codex", key)
        return "Task: the report. Next: the PDF.", ""

    async def gather(**kw: Any) -> cli_handoff.HandoffSources:
        return cli_handoff.HandoffSources(name=kw["name"], old_label=kw["old_label"], new_label=kw["new_label"],
                                          turns=[], note=kw["note"])

    async def window(workspace: str, kind: str, **kw: Any) -> dict[str, Any]:
        actions.append(kw["action"])
        return {"ok": True, "result": {"ok": True, "paneId": "p2"}}

    write_full = cli_handoff.write_full
    monkeypatch.setattr(commander_swap, "_missing_clis", lambda: set())
    monkeypatch.setattr(pane_cli_switch, "_audit", lambda *a, **kw: audits.append(kw.get("refused", "")))
    monkeypatch.setattr(pane_cli_switch, "request_note", request_note)
    monkeypatch.setattr(cli_handoff, "gather", gather)
    monkeypatch.setattr(cli_handoff, "write_full", lambda src, pid: write_full(src, pid, root=tmp_path))
    monkeypatch.setattr(plan_mcp, "_ui_request", window)
    try:
        out = await pane_cli_tool.cli_set_cli("child", "codex", caller, account=named)
        files = list((tmp_path / cli_handoff.HANDOFF_DIR).glob("*.md"))
        if change == "nothing":
            assert out["ok"] is True and out["note"] == "written"
            assert (actions, audits, len(files)) == (["ui.pane.setCli"], [""], 1)
            return
        assert out == {"ok": False, "error_code": "agents-not-allowed", "target": out["target"],
                       "error": open_agent_account.api_key_not_allowed(key)}
        assert (actions, audits, files) == ([], ["agents-not-allowed"], [])
        # Nothing was stopped, and the pane can still be switched.
        assert agent_messaging.get("pc").agent_key == "opencode"
        ak.update(key, {"allowAgents": True})
        change = "nothing"
        assert (await pane_cli_tool.cli_set_cli("child", "codex", caller, account=named))["ok"] is True
        assert actions == ["ui.pane.setCli"]
    finally:
        commander_service.configure(None)
