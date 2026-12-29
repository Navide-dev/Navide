"""D2's list of warnings no longer holds prompts or MCP servers: both are asked
about before they sync (test_sync_confirm, test_sync_confirm_prompts)."""

from __future__ import annotations

import pytest

from agent_team_backend import app, native_memory, sync_scopes
from agent_team_backend.mcp_settings import MCPSettingsStore
from tests.test_sync_engine import FakeSettingsStore

TOKEN = "sk-" + "A1b2C3d4" * 6


@pytest.fixture
def setup(tmp_path, monkeypatch):
    settings = FakeSettingsStore({sync_scopes.SCOPES_SETTING: {"prompts": True, "memory": True, "mcp": True}})
    monkeypatch.setattr(app, "ui_settings_store", settings)
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    monkeypatch.setattr(native_memory, "_home", lambda: home)
    store = MCPSettingsStore(tmp_path / "mcp.json")
    store.replace_servers([])
    monkeypatch.setattr(app, "mcp_settings_store", store)
    return settings, home, store


def _ids(warnings):
    return {(w["scope"], w["itemId"]) for w in warnings}


def test_a_prompt_or_an_mcp_server_is_not_on_this_list(setup):
    settings, home, store = setup
    settings.doc[sync_scopes.PROMPT_SKILLS_KEY] = [{"id": "p1", "name": "deploy", "prompt": f"api_key={TOKEN}"}]
    store.replace_servers([
        {"name": "gh", "transport": "stdio", "command": "npx", "args": [f"x{TOKEN}"], "env": {}, "enabled": True},
    ])
    assert sync_scopes.secret_warnings() == []
    assert _ids(sync_scopes.confirmations()) == {("prompts", "p1"), ("mcp", "gh")}
