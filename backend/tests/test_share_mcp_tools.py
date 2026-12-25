"""share_create / share_list / share_revoke on the Navide MCP server.

The tools are registered for every user (there is no conditional
registration), so what is pinned here is that they change nothing else and
do nothing without Navide Cloud: the existing tool list is exactly main's
(data/mcp_core_tools_main.json, dumped from main's server), the new tools come
after it, and a call while not connected answers one sentence without
touching the link, the vault, the log or the UI.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging, app, server_link, share_links, sync_keyring
from agent_team_backend.mcp_server import server as mcp

from .test_share_links import FakeLinks, _plan
from .tool_text import without_indentation

SHARE_TOOLS = ["share_create", "share_list", "share_revoke"]
#: Core tools registered after the share tools: plan B's read-only Marketplace tools (B2-a).
MARKETPLACE_TOOLS = ["marketplace_search", "marketplace_detail", "plugins_list_installed"]
#: Core tools registered after those: plan B's Marketplace requests, disable and enable (B2-c).
MARKETPLACE_REQUEST_TOOLS = [
    "marketplace_request_install", "marketplace_request_update", "marketplace_request_rollback",
    "plugins_request_remove", "marketplace_request_status", "plugins_disable", "plugins_enable",
    # Plan P3 (plugin-comms-security): stop every third-party plugin at once.
    "plugins_disable_all",
]
#: Core tools registered after those: plan mcp_614482's read-only failover state and accounts (P1)
#: and account sign-in (P2).
ACCOUNT_TOOLS = ["cli_failover_state", "cli_accounts_list", "cli_account_sign_in", "cli_account_switch"]
#: Core tools registered after those: plan mcp-navide-0-2-27 W3's developer forms (marketplace_forms.py).
FORM_TOOLS = [
    "marketplace_developer_application_open",
    "marketplace_developer_application_fill",
    "marketplace_developer_status",
    "marketplace_publish_open",
    "marketplace_publish_fill",
    "marketplace_publish_status",
    "marketplace_publish_yank_open",
    "marketplace_publish_yank_fill",
    "marketplace_developer_sign_in",
    "marketplace_developer_key_register",
    "marketplace_developer_member_add",
    "marketplace_developer_member_remove",
]
#: Core tools registered after those: plan mcp-navide-0-2-27 W5's Testplace invitations (testplace_tools.py).
TESTPLACE_TOOLS = ["marketplace_testplace_invite_open", "marketplace_testplace_invite_fill"]
#: Core tools registered after those: plan W1's local Navide plugin package tools
#: (mcp_server/plugin_local_tools.py, imported at the end of server.py).
LOCAL_PACKAGE_TOOLS = [
    "marketplace_open", "plugins_install_file_open", "plugins_developer_mode_open",
    "plugins_validate_package", "plugins_package", "plugins_install_file_fill",
]
#: Core tools registered after those: DESIGN-C S3's window tools
#: (mcp_server/window_tools.py, imported after plugin_local_tools).
WINDOW_TOOLS = ["window_list", "window_focus", "window_close", "workspace_close", "window_move_pane"]
#: Core tools registered after those: self-evolution S5b's reclaim retrospective
#: (mcp_server/evolve_retro_tool.py, imported after window_tools).
EVOLVE_RETRO_TOOLS = ["evolve_retro"]
#: Core tools registered after those: 0.2.39's chat-channel tools
#: (mcp_server/channel_tools.py, imported after evolve_retro_tool).
CHANNEL_TOOLS = [
    "channels_status",
    "channels_bindings",
    "channels_chats",
    "channels_pairing_requests",
    "channels_link_code",
    "channels_bind",
    "channels_unbind",
    "channels_set_verbosity",
    "channels_bot_rename",
    "channels_bot_set_enabled",
    "channels_pairing_reject",
    "channels_bot_add_open",
    "channels_bot_add_fill",
    "channels_managed_bot_create",
    "channels_pairing_approve_request",
    "channels_bot_remove_request",
    "channels_allowed",
    "channels_allow_remove",
    "channels_request_status",
]
#: Core tools registered after those: 0.2.40's pane rename
#: (mcp_server/pane_rename_tool.py, imported after channel_tools).
RENAME_TOOLS = ["cli_rename_pane"]
#: Registered after it: 0.2.40's Developer Mode backend call
#: (mcp_server/developer_backend_tool.py).
DEVELOPER_BACKEND_TOOLS = ["plugins_developer_backend_call"]
#: Registered after it: 0.2.40's running-pane model switch
#: (mcp_server/pane_model_tool.py).
SET_MODEL_TOOLS = ["cli_set_model"]
#: Registered after it: 0.2.51's commander tools (mcp_server/commander_tools.py).
COMMANDER_TOOLS = ["commander_list", "commander_get", "commander_tree", "commander_memory_append"]
#: Registered after them: 0.2.52's group chat tools (mcp_server/group_chat_tools.py).
GROUP_CHAT_TOOLS = ["group_list", "group_read", "group_say", "group_pass", "group_summary",
                    "group_moderate_start", "group_moderate_next", "group_moderate_converge",
                    "group_moderate_end", "group_intervene", "group_brief"]
#: Registered after them: 0.2.52's Ask several (mcp_server/arena_tools.py).
ARENA_TOOLS = ["cli_multi_ask"]
#: Registered after it: 0.2.54's settings tools (mcp_server/settings_tools.py).
#: Registered after them: 0.2.55's cli_rebuild_pane (mcp_server/pane_rebuild_tool.py).
REBUILD_TOOLS = ["cli_rebuild_pane"]
#: Registered after it: 0.2.55's pane rescue tools (mcp_server/pane_rescue_tool.py).
RESCUE_TOOLS = ["cli_rescue_scan", "cli_rescue_pane"]
#: Registered after it: 0.2.55's cli_set_cli (mcp_server/pane_cli_tool.py).
SET_CLI_TOOLS = ["cli_set_cli"]
#: Registered last: 0.2.58's changes the window already offers, through the
#: change gate (mcp_server/ui_parity_tools.py).
UI_PARITY_TOOLS = ["share_extend", "share_revoke_all", "cli_account_rename", "cli_account_reorder",
                   "workspace_set_display_name", "cli_reorder_pane", "plugins_settings_set"]
#: Registered after them: 0.2.57's trust actions on other machines
#: (mcp_server/device_tools.py).
DEVICE_TOOLS = ["devices_block", "devices_unblock", "devices_unpair", "devices_defer", "devices_rebuild_trust"]
GUARD_TOOLS = ["guard_rules_change"]
#: Registered after them: 0.2.59's agent widget tools (mcp_server/widget_tools.py).
WIDGET_TOOLS = ["widget_publish", "widget_update_data", "widget_remove", "widget_list"]
SETTINGS_TOOLS = ["settings_list", "settings_get", "settings_set", "settings_reset", "settings_request_status"]
#: Registered after them: 0.2.58's change_request_status (mcp_server/change_tools.py).
CHANGE_GATE_TOOLS = ["change_request_status"]
#: Registered last: 0.2.57's gated admin tools (mcp_server/gated_admin_tools.py);
#: its skills_* tools are left out with the built-in plugins' below.
GATED_ADMIN_TOOLS = ["cli_account_add", "cli_account_delete", "mcp_servers_upsert", "mcp_servers_set_enabled",
                     "memory_save", "memory_restore", "group_chat_create", "group_chat_update",
                     "group_chat_members", "group_chat_delete", "commander_create"]
#: Right after them: 0.2.57's gated system tools (mcp_server/gated_system_tools.py).
GATED_SYSTEM_TOOLS = ["scheduler_system_list", "scheduler_system_set_enabled", "scheduler_system_remove",
                      "pipeline_webhook_list", "pipeline_webhook_create", "pipeline_webhook_set_enabled",
                      "pipeline_webhook_set_unattended", "pipeline_webhook_rotate", "channels_unbind_many",
                      "cli_failover_set_policy", "share_rekey", "share_export", "share_import_preview",
                      "share_import_apply"]
#: Right after them: 0.2.57's plugin admin tools (mcp_server/plugin_admin_tools.py).
PLUGIN_ADMIN_TOOLS = ["plugins_enable_all", "plugins_set_network_strict",
                      "plugins_set_prerelease", "plugins_set_notify_agents", "plugins_restart", "plugins_pack_list",
                      "plugins_pack_remove", "plugins_dev_reload", "plugins_dev_remove", "marketplace_testplace_join",
                      "marketplace_testplace_leave", "marketplace_testplace_manage"]
#: Right after them: 0.2.57's window admin tools (mcp_server/window_admin_tools.py).
WINDOW_ADMIN_TOOLS = ["settings_app_update_status", "settings_app_update_check", "settings_app_update_download",
                      "settings_app_update_install", "settings_app_update_set", "workspace_reorder_tabs",
                      "window_detach_group", "cli_minimize_pane", "cli_collapse_pane", "cli_mute_pane",
                      "workspace_recent_pin", "workspace_recent_remove"]
#: Tools the built-in Navide plugins install at startup (navide.plans, navide.skills,
#: navide.shipped-log).
PLUGIN_PREFIXES = ("plan_", "skills_", "ship_log_")
BASELINE = Path(__file__).parent / "data" / "mcp_core_tools_main.json"


def _tools() -> list[dict[str, Any]]:
    return [
        {"name": t.name, "description": t.description, "parameters": t.parameters}
        for t in mcp.server._tool_manager.list_tools()  # noqa: SLF001
    ]


def test_the_existing_tools_are_exactly_mains_and_the_share_tools_come_after() -> None:
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    core = {t["name"] for t in baseline}
    # Other tests install the built-in Navide plugins' tools (plan_*, skills_*)
    # onto the same server; those are left out by their known prefixes, and
    # anything else that is not main's must make this fail.
    tools = [t for t in _tools() if t["name"] in core or not t["name"].startswith(PLUGIN_PREFIXES)]
    added = SHARE_TOOLS + MARKETPLACE_TOOLS + MARKETPLACE_REQUEST_TOOLS + ACCOUNT_TOOLS + FORM_TOOLS + TESTPLACE_TOOLS + LOCAL_PACKAGE_TOOLS + WINDOW_TOOLS + EVOLVE_RETRO_TOOLS + CHANNEL_TOOLS + RENAME_TOOLS + DEVELOPER_BACKEND_TOOLS + SET_MODEL_TOOLS + COMMANDER_TOOLS + GROUP_CHAT_TOOLS + ARENA_TOOLS + SETTINGS_TOOLS + REBUILD_TOOLS + RESCUE_TOOLS + SET_CLI_TOOLS + CHANGE_GATE_TOOLS + UI_PARITY_TOOLS + GATED_ADMIN_TOOLS + GATED_SYSTEM_TOOLS + PLUGIN_ADMIN_TOOLS + WINDOW_ADMIN_TOOLS + DEVICE_TOOLS + GUARD_TOOLS + WIDGET_TOOLS
    existing = [t for t in tools if t["name"] not in added]
    assert without_indentation(json.loads(json.dumps(existing, sort_keys=True))) == without_indentation(baseline)
    assert [t["name"] for t in tools[-len(added):]] == added


@pytest.mark.parametrize("name", SHARE_TOOLS)
def test_each_share_tool_says_it_needs_navide_cloud(name: str) -> None:
    [tool] = [t for t in _tools() if t["name"] == name]
    assert "requires Navide Cloud" in tool["description"]


@pytest.fixture
def pane_caller(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mcp, "_resolve_caller", lambda ctx: mcp._Caller(kind="pane", pane_id="p1"))
    monkeypatch.setattr(
        agent_messaging, "get", lambda pane_id: SimpleNamespace(name="release", agent_key="claude", workspace_path="")
    )


@pytest.fixture
def broadcasts(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    sent: list[dict[str, Any]] = []

    async def broadcast(event: dict[str, Any]) -> None:
        sent.append(event)

    monkeypatch.setattr(app, "broadcast", broadcast)
    return sent


class _Untouchable:
    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"the vault was used ({name}) while Navide Cloud is not connected")


@pytest.mark.parametrize("state", [server_link.STATE_UNCONFIGURED, server_link.STATE_UNREACHABLE])
@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("share_create", {"path": "/tmp/x.html"}),
        ("share_list", {}),
        ("share_revoke", {"link_id": "ab" * 16}),
    ],
)
async def test_without_navide_cloud_a_call_does_nothing_at_all(
    monkeypatch, caplog, pane_caller, broadcasts, state, tool, args
) -> None:
    monkeypatch.setattr(server_link, "link_state", lambda: state)

    async def no_network(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("the link was used while Navide Cloud is not connected")

    monkeypatch.setattr(server_link, "links_request", no_network)
    monkeypatch.setattr(app, "credential_vault", _Untouchable())
    monkeypatch.setattr("subprocess.run", lambda *a, **k: pytest.fail(f"subprocess.run{a!r}"))
    caplog.set_level(logging.DEBUG)

    result = await getattr(mcp, tool)(**args, ctx=None)

    assert result["ok"] is False and "Navide Cloud" in result["error"]
    assert broadcasts == []
    assert [r for r in caplog.records if r.name.startswith("agent_team_backend")] == []


@pytest.mark.parametrize("tool", ["share_list", "share_create", "share_revoke"])
async def test_a_server_without_share_links_says_so_with_a_code(monkeypatch, pane_caller, broadcasts, tool) -> None:
    """F7-4: connected to a server without links is not 'not connected'."""
    monkeypatch.setattr(server_link, "link_state", lambda: server_link.STATE_CONNECTED)
    sent: list[str] = []

    async def old_server(verb: str, payload: dict) -> dict:
        sent.append(verb)
        return {"ok": False, "error": {"code": "UNKNOWN_TYPE", "message": "links." + verb}}

    monkeypatch.setattr(server_link, "links_request", old_server)
    args = {"share_create": {"path": "/nowhere/.agent-team/plans/x_abc123.html"}, "share_revoke": {"link_id": "ab" * 16}}
    result = await getattr(mcp, tool)(ctx=None, **args.get(tool, {}))
    assert result["ok"] is False and result["code"] == "UNSUPPORTED"
    assert "not connected" not in result["error"] and broadcasts == []
    if tool == "share_create":
        assert sent == ["caps"]


def test_send_to_chat_promises_only_the_bound_direct_chat() -> None:
    """B7-6/F7-3: the private-chat fallback is gone (R6-F2)."""
    [tool] = [t for t in _tools() if t["name"] == "share_create"]
    assert "private chat" not in tool["description"]
    assert "direct" in tool["description"]


@pytest.fixture
def ring():
    sync_keyring.ensure_account_key()
    yield
    sync_keyring.forget_account_key()


@pytest.fixture
def home(tmp_path: Path, set_home, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("AGENT_TEAM_DATA_DIR", str(tmp_path / "data"))
    (tmp_path / "home").mkdir()
    return set_home(tmp_path / "home")


@pytest.fixture
def told(home: Path, pane_caller, monkeypatch: pytest.MonkeyPatch):
    """The pane works in the plans' workspace and the user told it to share:
    the receipt for that instruction (share_create asks the user without one)."""
    from agent_team_backend import change_gate, user_commands

    monkeypatch.setattr(agent_messaging, "get", lambda pane_id: SimpleNamespace(
        name="release", agent_key="claude", workspace_path=str(home / "work")))
    change_gate._reset_for_test()
    user_commands._reset_for_test()
    yield user_commands.issue("p1", "local", "share the roadmap")
    change_gate._reset_for_test()
    user_commands._reset_for_test()
    mcp._share_revoked_on.clear()


@pytest.fixture
def connected(monkeypatch: pytest.MonkeyPatch) -> FakeLinks:
    fake = FakeLinks()
    monkeypatch.setattr(server_link, "link_state", lambda: server_link.STATE_CONNECTED)

    async def links_request(verb: str, payload: dict) -> dict:
        try:
            return {"ok": True, "payload": await fake.request(verb, payload)}
        except share_links.ShareRemoteError as err:
            return {"ok": False, "error": {"code": err.code, "message": str(err)}}

    monkeypatch.setattr(server_link, "links_request", links_request)
    monkeypatch.setattr(share_links, "_http_put", fake.put)
    return fake


async def test_an_agent_share_is_marked_with_its_pane_and_announced(
    ring, home, connected, told, broadcasts
) -> None:
    result = await mcp.share_create(path=str(_plan(home, "<p/>")), ctx=None, user_instruction=told)

    assert result["ok"] is True and result["url"].startswith("https://share.navide.dev/s/")
    [event] = broadcasts
    assert event["type"] == "share.created"
    assert event["payload"]["createdBy"] == "agent" and event["payload"]["pane"] == "release"
    assert "#k=" not in json.dumps(event)
    [listed] = (await mcp.share_list(ctx=None))["links"]
    assert listed["createdBy"] == "agent" and listed["pane"] == "release" and listed["agent"] == "claude"


async def test_a_key_file_is_refused_with_its_reason(ring, home, connected, pane_caller, broadcasts) -> None:
    key_file = home / ".ssh" / "id_ed25519"
    key_file.parent.mkdir()
    key_file.write_text("x")
    result = await mcp.share_create(path=str(key_file), ctx=None)
    assert result["ok"] is False and result["reason"] == "denied_name"
    assert connected.calls == [("caps", {})] and broadcasts == []


async def test_revoke_goes_through(ring, home, connected, told, broadcasts) -> None:
    created = await mcp.share_create(path=str(_plan(home, "<p/>")), ctx=None, user_instruction=told)
    result = await mcp.share_revoke(link_id=created["linkId"], ctx=None, user_instruction=told)
    assert result["ok"] is True
    assert connected.rows[created["linkId"]]["active"] is False


@pytest.fixture
def chat(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    from agent_team_backend.channels import share_cmds

    sent: list[dict[str, Any]] = []

    async def notify_link_created(link: dict[str, Any]) -> None:
        sent.append(link)

    monkeypatch.setattr(share_cmds, "notify_link_created", notify_link_created, raising=False)
    return sent


async def test_an_agent_share_reaches_chat_only_with_send_to_chat(
    ring, home, connected, told, broadcasts, chat
) -> None:
    await mcp.share_create(path=str(_plan(home, "<p/>")), ctx=None, user_instruction=told)
    assert chat == []
    result = await mcp.share_create(path=str(_plan(home, "<p/>")), ctx=None, send_to_chat=True, user_instruction=told)
    [link] = chat
    assert link["url"] == result["url"] and link["paneId"] == "p1" and link["createdBy"] == "agent"
