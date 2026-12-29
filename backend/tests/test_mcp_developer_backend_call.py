"""plugins_developer_backend_call: the Developer Mode backend call (0.2.40).

What these pin: the request the Host receives (operation developerBackend,
the credential-checked caller, the call payload), the answer passed back,
the Host's refusals passed through with their codes, argument checks made
before anything is sent, and one activity row per call, ok or not, that the
automatic-pause rules count (a tool-call row of the plugin).
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging, app, user_commands
from agent_team_backend.mcp_server import developer_backend_tool, server as core, wiring


@pytest.fixture(autouse=True)
def _clean_registry() -> Any:
    agent_messaging._reset_for_test()
    # The caller's origin comes from the receipts held for its pane: none from an earlier test.
    user_commands._reset_for_test()
    agent_messaging.register("pa", "dev", "/ws/alpha", agent_key="claude")
    yield
    agent_messaging._reset_for_test()
    user_commands._reset_for_test()


def _ctx(pane_id: str = "pa") -> Any:
    params = {"pane": pane_id, "t": wiring.caller_token(pane_id)}
    return SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(query_params=params)))


class FakeHost:
    def __init__(self, answer: dict[str, Any] | None) -> None:
        self.answer = answer
        self.requests: list[dict[str, Any]] = []

    async def unicast_host(self, event: dict[str, Any]) -> bool:
        if event["type"] != "agent.capability.request":
            return True
        request = event["payload"]
        self.requests.append(request)
        if self.answer is not None:
            answer = {"reqId": request["payload"]["reqId"], **self.answer}
            asyncio.get_running_loop().call_soon(core.resolve_agent_capability, request["request_id"], answer)
        return True


class FakeAudit:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    def record_tool_call(self, **row: Any) -> int:
        self.rows.append(row)
        return len(self.rows)


@pytest.fixture
def audit(monkeypatch: pytest.MonkeyPatch) -> FakeAudit:
    log = FakeAudit()
    monkeypatch.setattr(app, "plugin_audit_log", log)
    return log


def _host(monkeypatch: pytest.MonkeyPatch, answer: dict[str, Any] | None) -> FakeHost:
    fake = FakeHost(answer)
    monkeypatch.setattr(app, "unicast_host", fake.unicast_host)
    return fake


@pytest.mark.asyncio
async def test_a_call_reaches_the_host_and_is_recorded(monkeypatch: pytest.MonkeyPatch, audit: FakeAudit) -> None:
    host = _host(monkeypatch, {"ok": True, "result": {"rows": 3}, "packageVersion": "0.1.0"})
    answer = await developer_backend_tool.plugins_developer_backend_call(
        "acme.todo", "todo.count", _ctx(), arguments={"open": True},
    )
    assert answer == {"ok": True, "pluginId": "acme.todo", "pluginVersion": "0.1.0", "method": "todo.count",
                      "result": {"rows": 3}}
    request = host.requests[0]
    assert request["operation"] == "developerBackend"
    assert request["target"] == {"plugin_id": "acme.todo", "workspace_path": "/ws/alpha"}
    assert request["caller"] == {"kind": "pane", "paneId": "pa", "workspace": "/ws/alpha", "verifiedTo": "pane",
                                 "origin": "unknown", "channel": None}
    assert request["payload"] == {"reqId": request["request_id"], "name": "todo.count", "args": {"open": True},
                                  "timeoutMs": 30_000}
    [row] = audit.rows
    assert (row["tool"], row["plugin_id"], row["plugin_version"], row["outcome"], row["risk"]) == (
        "plugins_developer_backend_call", "acme.todo", "0.1.0", "ok", "write")
    assert row["arguments"] == {"method": "todo.count", "arguments": {"open": True}}
    assert (row["caller_kind"], row["pane_id"], row["pane_name"], row["target_workspace"]) == ("pane", "pa", "dev", "/ws/alpha")


@pytest.mark.asyncio
async def test_a_host_refusal_comes_back_with_its_code_and_is_recorded(
    monkeypatch: pytest.MonkeyPatch, audit: FakeAudit,
) -> None:
    _host(monkeypatch, {"ok": False, "error": {"code": "NOT_DEVELOPER_PLUGIN", "message": "Only a folder plugin."}})
    answer = await developer_backend_tool.plugins_developer_backend_call("acme.todo", "todo.count", _ctx())
    assert answer == {"ok": False, "error": "Only a folder plugin.", "error_code": "NOT_DEVELOPER_PLUGIN"}
    [row] = audit.rows
    assert (row["outcome"], row["error_code"], row["plugin_version"]) == ("error", "NOT_DEVELOPER_PLUGIN", "")


@pytest.mark.asyncio
async def test_a_host_that_is_not_connected_is_an_error(monkeypatch: pytest.MonkeyPatch, audit: FakeAudit) -> None:
    async def offline(_event: dict[str, Any]) -> bool:
        return False

    monkeypatch.setattr(app, "unicast_host", offline)
    answer = await developer_backend_tool.plugins_developer_backend_call("acme.todo", "todo.count", _ctx())
    assert answer["error_code"] == "HOST_UNAVAILABLE"
    assert audit.rows[0]["outcome"] == "error"


@pytest.mark.asyncio
@pytest.mark.parametrize("kwargs", [
    {"arguments": ["not", "an", "object"]},
    {"timeout_ms": 0},
    {"timeout_ms": 120_001},
    {"timeout_ms": True},
])
async def test_bad_arguments_are_refused_before_anything_is_sent(
    monkeypatch: pytest.MonkeyPatch, audit: FakeAudit, kwargs: dict[str, Any],
) -> None:
    host = _host(monkeypatch, {"ok": True, "result": None})
    answer = await developer_backend_tool.plugins_developer_backend_call("acme.todo", "m", _ctx(), **kwargs)
    assert answer["error_code"] == "BAD_REQUEST"
    assert host.requests == [] and audit.rows == []


@pytest.mark.asyncio
async def test_an_explicit_workspace_is_the_target(monkeypatch: pytest.MonkeyPatch, audit: FakeAudit) -> None:
    host = _host(monkeypatch, {"ok": True, "result": None, "packageVersion": "0.1.0"})
    await developer_backend_tool.plugins_developer_backend_call(
        "acme.todo", "m", _ctx(), workspace_path="/ws/beta", timeout_ms=5000,
    )
    assert host.requests[0]["target"]["workspace_path"] == "/ws/beta"
    assert host.requests[0]["payload"]["timeoutMs"] == 5000


def test_the_tool_is_registered_last() -> None:
    names = [tool.name for tool in core.server._tool_manager.list_tools()]  # noqa: SLF001
    core_names = [name for name in names if not name.startswith(("plan_", "skills_", "ship_log_"))]
    # 0.2.59's agent widget tools (widget_tools.py) are registered last of all,
    assert core_names[-4:] == ["widget_publish", "widget_update_data", "widget_remove", "widget_list"]
    core_names = core_names[:-4]
    # after 0.2.57's Guard rules tool (guard_tools.py),
    assert core_names[-1] == "guard_rules_change"
    core_names = core_names[:-1]
    # after 0.2.57's trust actions on other machines (device_tools.py),
    assert core_names[-5:] == ["devices_block", "devices_unblock", "devices_unpair", "devices_defer",
                               "devices_rebuild_trust"]
    core_names = core_names[:-5]
    # after 0.2.57's window admin tools (window_admin_tools.py),
    assert core_names[-12:] == ["settings_app_update_status", "settings_app_update_check", "settings_app_update_download",
                                "settings_app_update_install", "settings_app_update_set", "workspace_reorder_tabs",
                                "window_detach_group", "cli_minimize_pane", "cli_collapse_pane", "cli_mute_pane",
                                "workspace_recent_pin", "workspace_recent_remove"]
    core_names = core_names[:-12]
    # after 0.2.57's plugin admin tools (plugin_admin_tools.py),
    assert core_names[-12:] == ["plugins_enable_all", "plugins_set_network_strict",
                                "plugins_set_prerelease", "plugins_set_notify_agents", "plugins_restart",
                                "plugins_pack_list", "plugins_pack_remove", "plugins_dev_reload", "plugins_dev_remove",
                                "marketplace_testplace_join", "marketplace_testplace_leave",
                                "marketplace_testplace_manage"]
    core_names = core_names[:-12]
    # after 0.2.57's gated system tools (gated_system_tools.py),
    assert core_names[-14:] == ["scheduler_system_list", "scheduler_system_set_enabled", "scheduler_system_remove",
                                "pipeline_webhook_list", "pipeline_webhook_create", "pipeline_webhook_set_enabled",
                                "pipeline_webhook_set_unattended", "pipeline_webhook_rotate", "channels_unbind_many",
                                "cli_failover_set_policy", "share_rekey", "share_export", "share_import_preview",
                                "share_import_apply"]
    core_names = core_names[:-14]
    # after 0.2.57's gated admin tools (gated_admin_tools.py; its skills_* ones
    # are filtered out above),
    assert core_names[-11:] == ["cli_account_add", "cli_account_delete", "mcp_servers_upsert",
                                "mcp_servers_set_enabled", "memory_save", "memory_restore",
                                "group_chat_create", "group_chat_update", "group_chat_members",
                                "group_chat_delete", "commander_create"]
    core_names = core_names[:-11]
    # after 0.2.57's changes the window already offers (ui_parity_tools.py),
    assert core_names[-7:] == ["share_extend", "share_revoke_all", "cli_account_rename", "cli_account_reorder",
                               "workspace_set_display_name", "cli_reorder_pane",
                               "plugins_settings_set"]
    # after 0.2.58's change_request_status (change_tools.py).
    assert core_names[-8] == "change_request_status"
    core_names = core_names[:-8]
    # 0.2.51's commander tools (commander_tools.py) are registered after these.
    assert core_names[-28:-25] == ["cli_rename_pane", "plugins_developer_backend_call", "cli_set_model"]
    assert core_names[-25:-21] == ["commander_list", "commander_get", "commander_tree", "commander_memory_append"]
    # 0.2.52's group chat tools (group_chat_tools.py; 0.2.59's group_brief last) come after those.
    assert core_names[-21:-10] == ["group_list", "group_read", "group_say", "group_pass", "group_summary",
                                  "group_moderate_start", "group_moderate_next", "group_moderate_converge",
                                  "group_moderate_end", "group_intervene", "group_brief"]
    # 0.2.52's Ask several (arena_tools.py) after them.
    assert core_names[-10:-9] == ["cli_multi_ask"]
    # 0.2.54's settings tools (settings_tools.py) after it.
    assert core_names[-9:-4] == ["settings_list", "settings_get", "settings_set", "settings_reset",
                                 "settings_request_status"]
    # 0.2.55's cli_rebuild_pane (pane_rebuild_tool.py) after them.
    assert core_names[-4:-3] == ["cli_rebuild_pane"]
    # 0.2.55's pane rescue tools (pane_rescue_tool.py) after it.
    assert core_names[-3:-1] == ["cli_rescue_scan", "cli_rescue_pane"]
    # 0.2.55's cli_set_cli (pane_cli_tool.py) after them.
    assert core_names[-1:] == ["cli_set_cli"]
