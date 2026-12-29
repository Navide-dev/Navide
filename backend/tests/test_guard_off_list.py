"""What agents added while Guard was off that still runs: the list shown when
it is switched on again."""

from __future__ import annotations

import time
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import (
    agent_window_actions, change_gate, executions_service, guard_off, guard_off_list, scheduler, server_link, share_links,
)
from agent_team_backend.db import Database
from agent_team_backend.guard import runtime
from agent_team_backend.guard.store import GuardStore
from agent_team_backend.mcp_server import channel_tools

PANE = {"kind": "pane", "pane_id": "p-1", "pane_name": "lead", "workspace": "/tmp/ws"}
OFF = {"source": "agent", "why": guard_off.WHY}


def _system(entries=(), agents=(), *, crontab_error=None, agents_error=None, unreadable=0) -> dict[str, Any]:
    return {"crontab": {"entries": list(entries), "error": crontab_error},
            "launch_agents": {"agents": list(agents), "error": agents_error, "unreadable": unreadable}}


@pytest.fixture
def world(tmp_path, monkeypatch):
    db = Database(tmp_path / "navide.db")
    agent_window_actions._reset_for_test(tmp_path / "actions.jsonl")
    guard = GuardStore(db)
    runtime.set_store_for_test(guard)
    change_gate._set_audit_for_test(change_gate.ChangeAudit(db))
    out = SimpleNamespace(guard=guard, jobs=[], now={"mcp": {}, "skill": {}, "webhook": {}},
                          system=_system())

    async def list_jobs() -> list[dict[str, Any]]:
        return out.jobs

    async def list_executions() -> dict[str, Any]:
        return out.system

    def reads(kind: str):
        async def read() -> dict[str, bool]:
            if out.now[kind] is None:
                raise OSError("unreadable")
            return out.now[kind]
        return read

    monkeypatch.setattr(scheduler, "_service", SimpleNamespace(store=SimpleNamespace(list_jobs=list_jobs)))
    monkeypatch.setattr(executions_service, "list_executions", list_executions)
    for kind in out.now:
        monkeypatch.setitem(guard_off_list._NOW, kind, reads(kind))
    yield out
    runtime.set_store_for_test(None)
    change_gate._set_audit_for_test(None)
    agent_window_actions._reset_for_test(None)
    db.close()


def _did(kind: str, target: str, label: str = "", *, status: str = "executed", actor: dict | None = None,
         after: Any = None) -> str:
    return change_gate.audit().add(kind=kind, target_id=target, label=label or target, before=None, after=after,
                                   actor=actor or PANE, instruction=OFF, status=status)["id"]


async def _ids() -> set[tuple[str, str]]:
    return {(i["type"], i["id"]) for i in (await guard_off_list.still_running())["items"]}


async def test_a_guard_that_was_never_off_lists_nothing(world) -> None:
    _did("mcp_server.add", "files")
    world.now["mcp"] = {"files": True}
    assert await guard_off_list.still_running() == {"since": None, "until": None, "items": []}


async def test_what_was_added_while_off_and_still_runs_is_listed_once(world, tmp_path) -> None:
    world.guard.set_enabled(False)
    rules = tmp_path / "CLAUDE.md"
    rules.write_text("x", encoding="utf-8")
    _did("mcp_server.add", "files")
    _did("mcp_server.command", "files", "files again")
    _did("mcp_server.add", "gone")
    _did("skill.create", "off-again")
    _did("webhook.create", "new", "nightly", status="confirmed", after={"id": "w-1"})
    _did("share.import", "skills/writer")
    _did("share.import", "prompts/p1")
    _did("memory.update", str(rules))
    _did("execution.enable", "launchagent:sync")
    _did("plan.rename", "plan-1")
    world.now.update(mcp={"files": True}, skill={"off-again": False, "writer": True}, webhook={"w-1": True})
    world.system = _system(agents=[{"label": "sync", "loaded": True}])
    world.guard.set_enabled(True)
    listed = await guard_off_list.still_running()
    assert {(i["type"], i["id"]) for i in listed["items"]} == {
        ("mcp", "files"), ("webhook", "w-1"), ("skill", "writer"), ("memory", str(rules)),
        ("system_job", "launchagent:sync")}
    [files] = [i for i in listed["items"] if i["type"] == "mcp"]
    assert (files["name"], files["actor"]["pane_name"], files["on"]) == ("files again", "lead", True)
    assert [i["ts"] for i in listed["items"]] == sorted((i["ts"] for i in listed["items"]), reverse=True)
    assert listed["since"] <= files["ts"] <= listed["until"]


async def test_what_failed_was_taken_back_or_is_the_users_is_not(world) -> None:
    world.guard.set_enabled(False)
    _did("mcp_server.add", "a", status="failed")
    change_gate.audit().mark_undone(_did("mcp_server.add", "b"))
    _did("mcp_server.add", "c", actor={"kind": "user"})
    world.now["mcp"] = {"a": True, "b": True, "c": True}
    assert await _ids() == set()


async def test_only_the_last_time_guard_was_off_counts(world) -> None:
    world.guard.set_enabled(False)
    world.guard.set_enabled(True)
    first = world.guard.last_off()
    world.guard.set_enabled(True)
    assert world.guard.last_off() == first and first[1] is not None
    _did("mcp_server.add", "while-on")
    world.now["mcp"] = {"while-on": True}
    assert await _ids() == set()


def test_switching_off_twice_keeps_when_it_went_off(world, monkeypatch) -> None:
    start = time.time()
    monkeypatch.setattr(time, "time", lambda: start)
    world.guard.set_enabled(False)
    monkeypatch.setattr(time, "time", lambda: start + 60)
    world.guard.set_enabled(False)
    assert world.guard.last_off() == (int(start), None)


async def test_a_schedule_an_agent_added_is_known_from_the_job(world) -> None:
    world.guard.set_enabled(False)
    now = int(time.time() * 1000) + 1

    def job(job_id: str, **over: Any) -> dict[str, Any]:
        return {"id": job_id, "name": job_id, "enabled": True, "created_at": now, "owner": PANE, **over}

    world.jobs = [job("theirs"), job("paused", enabled=False), job("mine", owner={"kind": "user"}),
                  job("older", created_at=now - 3_600_000)]
    time.sleep(0.01)
    assert await _ids() == {("schedule", "theirs")}


async def test_one_that_cannot_be_told_is_listed(world) -> None:
    world.guard.set_enabled(False)
    _did("plugin.install", "acme.a")
    _did("mcp_server.add", "files")
    world.now["mcp"] = None
    listed = (await guard_off_list.still_running())["items"]
    assert {(i["id"], i["on"]) for i in listed} == {("acme.a", None), ("files", None)}


@pytest.mark.parametrize("system, state", [
    (_system(), "left out"),
    (_system(crontab_error="crontab -l failed"), None),
    (_system(agents_error="launchctl failed", unreadable=1), "left out"),
])
async def test_a_crontab_that_could_not_be_read_does_not_say_a_line_is_gone(world, system, state) -> None:
    world.guard.set_enabled(False)
    job = executions_service.crontab_id("0 1 * * * /bin/x")
    _did("execution.enable", job)
    world.system = system
    assert {i["id"]: i["on"] for i in (await guard_off_list.still_running())["items"]} == (
        {} if state == "left out" else {job: state})


@pytest.mark.parametrize("system, state", [
    (_system(agents=[{"label": "sync", "loaded": False}]), "left out"),
    (_system(agents=[{"label": "sync", "loaded": None}]), None),
    (_system(agents=[{"label": "sync", "loaded": True}, {"label": "sync", "loaded": False}]), True),
    (_system(unreadable=1), None),
    (_system(agents_error="launchctl failed"), None),
])
async def test_a_launch_agent_is_left_out_only_when_it_is_known_to_be_off(world, system, state) -> None:
    world.guard.set_enabled(False)
    _did("execution.enable", "launchagent:sync")
    world.system = system
    assert {i["id"]: i["on"] for i in (await guard_off_list.still_running())["items"]} == (
        {} if state == "left out" else {"launchagent:sync": state})


async def test_the_same_line_twice_with_one_off_is_still_on(world) -> None:
    world.guard.set_enabled(False)
    _did("execution.enable", executions_service.crontab_id("0 1 * * * /bin/x"))
    world.system = _system([{"raw": "0 1 * * * /bin/x", "enabled": on} for on in (True, False)])
    [item] = (await guard_off_list.still_running())["items"]
    assert item["on"] is True


#: Leave something in effect, but are not of the sorts the list is for
#: (schedules, MCP servers, webhooks, plugins, skills, instruction files, bound
#: chats, share links). A plugin's publishing keeps no link id to look for.
_IN_EFFECT_NOT_LISTED = {
    "account.add", "account.switch", "app_update.channel_beta", "app_update.settings", "developer_key.register", "developer_member.add",
    "device.approve_access", "device.confirm_pairing", "device.unblock", "failover.policy",
    "guard_allow.add_exemption", "guard_allow.add_pattern", "guard_allow.branches.remove",
    "guard_allow.builtin.set_level", "guard_allow.remove_pattern", "guard_allow.rules.add",
    "guard_allow.rules.remove", "guard_allow.terminal.set_category", "pairing.approve", "plugin.git_account_add",
    "plugin.git_account_bind", "plugin.keybindings", "plugin.network_off", "plugin.notify_agents_on",
    "plugin.prerelease", "plugin.setting", "plugin.web_port", "plugin.share_publish",
    "setting.set", "skill.delivery", "skill.migrate", "testplace.join", "webhook.rotate",
}
#: Done once, or takes something away.
_NOTHING_LEFT = {
    "account.delete", "account.rename", "account.reorder", "account.sign_in", "app_update.download",
    "app_update.install", "channel.remove", "channel_bot.remove", "commander.create", "developer.apply",
    "developer.sign_in", "developer_member.remove", "device.block", "device.defer", "device.rebuild_trust",
    "device.unpair", "execution.disable", "execution.remove", "folder.start", "group_chat.create",
    "group_chat.delete", "group_chat.members", "group_chat.update", "mcp_server.disable", "pairing.remove",
    "pane.collapse", "pane.expand", "pane.minimize", "pane.mute", "pane.new_conversation", "pane.reorder",
    "pane.restore", "pane.unmute", "pane.wake_elsewhere", "pane.wake_key_unclear", "plan.approve", "plan.archive",
    "plan.delete", "plan.pin", "plan.rename", "plan.unarchive", "plan.unpin", "plan_note.delete", "plan_note.edit",
    "plan_todo.delete", "plan_todo.edit", "plugin.action_confirm", "plugin.agent_write", "plugin.backend_run",
    "plugin.browser_write", "plugin.disable", "plugin.git_account_use", "plugin.group_members",
    "plugin.issue_dispatch", "plugin.issue_spawn", "plugin.network_on", "plugin.notify_agents_off",
    "plugin.open_panes", "plugin.purge", "plugin.remove", "plugin.restart", "plugin.resume_all",
    "plugin.send_to_pane", "plugin.share_chat", "plugin.web_credential_enter",
    "plugin.web_credential_use", "plugin.web_credential_use_high", "plugin.workspace_write", "plugin_dev.remove",
    "plugin_pack.remove", "plugin_version.publish", "plugin_version.publish_changed", "plugin_version.yank",
    "scheduler.disable", "scheduler.remove", "scheduler.run_now", "share.export", "share.purge", "share.revoke",
    "ship_log.detection_confirm", "ship_log.detection_dismiss", "skill.delete", "tab.reorder",
    "testplace.code_revoke", "testplace.leave", "testplace.promote", "webhook.attended", "webhook.disable",
    "window.detach_group", "workspace.pin", "workspace.remove", "workspace.rename", "workspace.unpin",
}


def _channels(monkeypatch, *chats: str) -> None:
    held = [SimpleNamespace(platform="telegram", account="default", chat_id=c) for c in chats]
    store = SimpleNamespace(bindings=lambda: held, group_chat_bindings=lambda: [])
    monkeypatch.setattr(channel_tools, "_manager", lambda: SimpleNamespace(store=store))
    monkeypatch.setattr(channel_tools, "_chat_item", lambda _m, _p, _a, chat_id: {"chat": f"chat {chat_id}"})


async def test_a_bound_chat_is_listed_while_it_is_bound(world, monkeypatch) -> None:
    world.guard.set_enabled(False)
    _channels(monkeypatch, "1", "2")
    _did("channel.bind", "telegram/default/1", "web → Ann")
    _did("channel.bind", "telegram/default/3")

    def bound(chat_id: str, ok: bool = True) -> None:
        agent_window_actions.record("channels_bind", {"pane_id": "p-1", "address": "ws/lead"}, {
            "platform": "telegram", "account": "default", "chat_id": chat_id, "pane_id": "p-1", "pane": "lead"}, ok=ok)

    time.sleep(0.01)
    bound("2")
    agent_window_actions._entries.clear()  # Navide was started again since
    listed = (await guard_off_list.still_running())["items"]
    assert {(i["type"], i["id"], i["name"]) for i in listed} == {
        ("chat", "telegram/default/1", "web → Ann"), ("chat", "telegram/default/2", "lead → chat 2")}
    [direct] = [i for i in listed if i["id"].endswith("/2")]
    assert direct["actor"] == {"kind": "pane", "pane_id": "p-1", "pane_name": "ws/lead"}
    _channels(monkeypatch)
    assert await _ids() == set()


async def test_a_bind_that_was_refused_is_not(world, monkeypatch) -> None:
    world.guard.set_enabled(False)
    _channels(monkeypatch, "1")
    time.sleep(0.01)
    agent_window_actions.record("channels_bind", {"pane_id": "p-1"}, {
        "platform": "telegram", "account": "default", "chat_id": "1", "pane": "lead"}, ok=False)
    assert await _ids() == set()


async def test_a_share_link_is_listed_while_it_opens(world, monkeypatch) -> None:
    world.guard.set_enabled(False)
    _did("share.create", "/tmp/ws/report.html", "Report", after={"linkId": "L-1"})
    _did("share.rekey", "L-0", "Old", after={"linkId": "L-2"})
    _did("share.extend", "L-3")

    async def list_links(_client: Any) -> list[dict[str, Any]]:
        return [{"linkId": "L-1", "active": True}, {"linkId": "L-2", "active": True}, {"linkId": "L-3", "active": False}]

    monkeypatch.setattr(share_links, "list_links", list_links)
    monkeypatch.setattr(share_links, "ServerLinksClient", lambda: None)
    monkeypatch.setattr(server_link, "link_state", lambda: server_link.STATE_CONNECTED)
    assert await _ids() == {("share", "L-1"), ("share", "L-2")}
    monkeypatch.setattr(server_link, "link_state", lambda: "unreachable")
    assert {i["on"] for i in (await guard_off_list.still_running())["items"]} == {None}


def test_every_kind_is_listed_or_known_not_to_be() -> None:
    listed = set(guard_off_list._KINDS) | {"share.import", "share.import_command"}
    assert not listed & (_IN_EFFECT_NOT_LISTED | _NOTHING_LEFT)
    assert listed | _IN_EFFECT_NOT_LISTED | _NOTHING_LEFT == guard_off.DIRECT | guard_off.ASKED
