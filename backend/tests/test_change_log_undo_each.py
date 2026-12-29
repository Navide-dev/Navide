"""Every kind of change the page offers to take back is taken back here, by the
undo itself. The kinds are the program's own list (change_log.UNDO, and a
setting): one added there with no way to try it here is a red test."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import (
    app, change_gate, change_log, executions_service, quota_failover, settings_changes, settings_registry, telemetry,
)
from agent_team_backend import scheduler as sched_mod
from agent_team_backend.guard import runtime
from agent_team_backend.guard.store import GuardStore
from agent_team_backend.mcp_server.server import _job_snapshot
from agent_team_backend.plugins.builtin.navide_plans import plan_tools
from agent_team_backend.projects import ProjectStore
from agent_team_backend.recent_workspaces import RecentWorkspacesStore
from agent_team_backend.scheduler import SchedulerService
from agent_team_backend.scheduler_store import SchedulerStore
from agent_team_backend.ui_settings import UiSettingsStore

from .test_gated_admin_tools import _cases, _receipt, env, gate  # noqa: F401 - fixtures

PANE = {"kind": "pane", "pane_id": "p-1", "pane_name": "lead"}
STUCK = "agentTeam.resources.stuckChildTimeout"
LINE = "0 3 * * * /bin/true"
PLIST = "<plist><dict/></plist>"
#: What a way answers with: the change, what it is now, what it was, what it is once taken back.
Made = tuple[str, str, Callable[[], Awaitable[Any]], Any]
Way = Callable[[SimpleNamespace], Awaitable[Made]]


@pytest.fixture
def world(env, monkeypatch) -> SimpleNamespace:  # noqa: F811
    """The real stores in a folder of the test's own. This computer's schedules
    and the Plans plugin are stood in for: no job and no plan is touched."""
    db, ws = env["db"], str(env["ws"])
    settings_changes._set_audit_for_test(settings_changes.SettingsAudit(db))
    service = SchedulerService(SchedulerStore(db), clock=lambda: 1_800_000_000.0, bridge=SimpleNamespace())
    monkeypatch.setattr(sched_mod, "_service", service)
    monkeypatch.setattr(app, "project_store", ProjectStore(), raising=False)
    monkeypatch.setattr(app, "recent_workspaces_store", RecentWorkspacesStore(path=env["tmp"] / "recent.json"), raising=False)
    monkeypatch.setattr(app, "ui_settings_store", UiSettingsStore(path=env["tmp"] / "ui_settings.json", db=db), raising=False)
    monkeypatch.setattr(telemetry, "_instance", None)
    monkeypatch.setattr(runtime, "_store", GuardStore(db))

    failover = SimpleNamespace(mode="auto")
    failover.store = SimpleNamespace(policy=lambda: {"mode": failover.mode})

    async def set_policy(mode: str) -> dict[str, Any]:
        assert mode in quota_failover.POLICY_MODES
        failover.mode = mode
        return {"mode": mode}

    failover.set_policy = set_policy
    monkeypatch.setattr(app, "quota_failover", failover, raising=False)

    system = SimpleNamespace(lines={}, agents={})

    async def listing() -> dict[str, Any]:
        return {"crontab": {"entries": [{"raw": raw, "enabled": on} for raw, on in system.lines.items()]},
                "launch_agents": {"agents": [{"label": k, "loaded": on, "managed": True} for k, on in system.agents.items()]}}

    async def set_line(raw: str, enabled: bool) -> None:
        assert raw in system.lines
        system.lines[raw] = enabled

    async def add_line(raw: str) -> None:
        system.lines[raw] = True

    async def set_agent(label: str, enabled: bool) -> None:
        assert label in system.agents
        system.agents[label] = enabled

    async def add_agent(content: str, location: str, loaded: bool) -> None:
        system.agents[Path(location).stem] = loaded if content == PLIST else None

    monkeypatch.setattr(executions_service, "list_executions", listing)
    monkeypatch.setattr(executions_service, "set_crontab_enabled", set_line)
    monkeypatch.setattr(executions_service, "restore_crontab_entry", add_line)
    monkeypatch.setattr(executions_service, "set_launch_agent_enabled", set_agent)
    monkeypatch.setattr(executions_service, "restore_launch_agent", add_agent)

    plan = {"text": "new"}

    async def card(_workspace: str, _rel: str, _part: Any = None) -> dict[str, Any]:
        return {"label": "Plan", "text": plan["text"]}

    async def call(_caller: Any, _workspace: str, method: str, arguments: dict[str, Any]) -> dict[str, Any]:
        plan["text"] = arguments["text" if method == "plans.review_note_edit" else "content"]
        return {}

    monkeypatch.setattr(plan_tools, "_plan_card", card)
    monkeypatch.setattr(plan_tools, "_plugin_plan_call", call)
    yield SimpleNamespace(env=env, ws=ws, jobs=service, failover=failover, system=system, plan=plan)
    settings_changes._set_audit_for_test(None)


def _gate(kind: str, target_id: str, before: Any, after: Any) -> tuple[str, str]:
    return "gate", change_gate.audit().add(kind=kind, target_id=target_id, label="x", before=before, after=after,
                                           actor=PANE, instruction={}, status="executed")["id"]


def _answer(value: Callable[[], Any]) -> Callable[[], Awaitable[Any]]:
    async def now() -> Any:
        return value()
    return now


# ── one way per kind ────────────────────────────────────────────────────────


def _account(default: bool) -> Way:
    async def made(w: SimpleNamespace) -> Made:
        from agent_team_backend.profiles_store import DEFAULT_SLOT_ID

        store = w.env["accounts"]
        slot = DEFAULT_SLOT_ID if default else w.env["account"]["id"]
        if default:
            store.set_default_name("codex", "Now")
        else:
            store.rename(slot, "Now")
        change = _gate("account.rename", f"codex/{slot}", {"name": "Then"}, {"name": "Now"})
        return *change, _answer(lambda: store.list()["defaultNames"].get("codex") if default else store.get(slot)["name"]), "Then"
    return made


async def _workspace(w: SimpleNamespace) -> Made:
    app.project_store.set_display_name(w.ws, "Now")
    return *_gate("workspace.rename", w.ws, {"name": "Then"}, {"name": "Now"}), _answer(
        lambda: app.project_store.peek(w.ws).display_name), "Then"


def _by_tool(case: str, now: Callable[[SimpleNamespace], Any]) -> Way:
    """Made by the agent's own tool, which writes the record."""
    async def made(w: SimpleNamespace) -> Made:
        was = now(w)
        assert (await _cases(w.env)[case].call(_receipt()))["status"] == "executed"
        assert now(w) != was
        return "gate", change_gate.audit().recent()[0]["id"], _answer(lambda: now(w)), was
    return made


def _skill_now(_w: SimpleNamespace) -> Any:
    skill = app.skills_store.get_skill("verify")["skill"]
    return skill["fields"], skill["body"]


async def _failover(w: SimpleNamespace) -> Made:
    return *_gate("failover.policy", "policy", {"mode": "notify"}, {"mode": "auto"}), _answer(lambda: w.failover.mode), "notify"


def _plan(kind: str, part: str, key: str) -> Way:
    async def made(w: SimpleNamespace) -> Made:
        return *_gate(kind, "a.html#x1", {"text": "old", "workspace": w.ws}, {"rel_path": "a.html", part: "x1", key: "new"}), _answer(
            lambda: w.plan["text"]), "old"
    return made


def _job(kind: str) -> Way:
    async def made(w: SimpleNamespace) -> Made:
        async def now() -> Any:
            job = await w.jobs.store.get_job(job_id)
            return job and (job["name"], job["enabled"], job["action"]["text"])

        job = (await w.jobs.upsert({
            "name": "nightly", "enabled": kind != "scheduler.enable", "schedule": {"kind": "every", "every_ms": 600_000},
            "action": {"kind": "message", "workspace": w.ws, "pane_name": "x", "text": "go"}}))["job"]
        job_id = job["id"]
        was = await now()
        if kind == "scheduler.update":
            await w.jobs.upsert({"id": job_id, "name": "other", "action": {**job["action"], "text": "stop"}})
        elif kind == "scheduler.remove":
            await w.jobs.remove(job_id, trash=True)
        else:
            await w.jobs.set_enabled(job_id, kind == "scheduler.enable")
        assert await now() != was
        return *_gate(kind, job_id, _job_snapshot(job), _job_snapshot(await w.jobs.store.get_job(job_id))), now, was
    return made


def _system(kind: str, crontab: bool) -> Way:
    async def made(w: SimpleNamespace) -> Made:
        held, key = (w.system.lines, LINE) if crontab else (w.system.agents, "demo.backup")
        target = executions_service.crontab_id(LINE) if crontab else "launchagent:demo.backup"
        if kind == "execution.remove":
            before, after = {"content": LINE if crontab else PLIST, "location": "/x/demo.backup.plist", "loaded": True}, {"removed": True}
        else:
            on = held[key] = kind == "execution.enable"
            before, after = {"enabled": not on}, {"enabled": on}
        return *_gate(kind, target, before, after), _answer(lambda: held.get(key)), kind != "execution.enable"
    return made


def _setting(key: str, was: Any, new: Any) -> Way:
    async def made(_w: SimpleNamespace) -> Made:
        spec = settings_registry.lookup(key)
        for value in (was, new):
            await spec.store.write(value)
        row = settings_changes.audit().add(key=key, old=was, new=new, tier=spec.tier, actor=PANE, reason="r", status="applied")
        return "setting", row["id"], lambda: settings_registry.read(spec), was
    return made


WAYS: dict[str, list[Way]] = {
    "account.rename": [_account(False), _account(True)],
    "execution.disable": [_system("execution.disable", True), _system("execution.disable", False)],
    "execution.enable": [_system("execution.enable", True), _system("execution.enable", False)],
    "execution.remove": [_system("execution.remove", True), _system("execution.remove", False)],
    "failover.policy": [_failover],
    "memory.update": [_by_tool("memory_save", lambda w: Path(w.env["memory_path"]).read_text(encoding="utf-8"))],
    "plan_note.edit": [_plan("plan_note.edit", "note_id", "text")],
    "plan_todo.edit": [_plan("plan_todo.edit", "todo_id", "content")],
    "scheduler.disable": [_job("scheduler.disable")],
    "scheduler.enable": [_job("scheduler.enable")],
    "scheduler.remove": [_job("scheduler.remove")],
    "scheduler.update": [_job("scheduler.update")],
    "skill.update": [_by_tool("skills_save", _skill_now)],
    "workspace.rename": [_workspace],
    # One value, and a list, which goes back another way.
    "setting.set": [_setting(STUCK, 20, 60), _setting("guard.allow_prefixes", ["ls"], ["ls", "git status"])],
}


# ── each taken back ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("kind", [*change_log.UNDO, "setting.set"])
async def test_each_kind_that_can_be_taken_back_is(world, kind: str) -> None:
    assert WAYS.get(kind), f"{kind} can be taken back, and nothing here tries it"
    for way in WAYS[kind]:
        source, change_id, now, was = await way(world)
        assert await now() != was
        row = next(r for r in change_log.page(change_log._rows(), lang="en-US")["changes"] if r["id"] == change_id)
        assert (row["kind"], row["undo"]) == (kind, "yes")
        assert await change_log.undo(source, change_id) == {"ok": True}
        assert await now() == was
        row = next(r for r in change_log.page(change_log._rows(), lang="en-US")["changes"] if r["id"] == change_id)
        assert row["undo"] == "undone"


def test_nothing_is_tried_that_the_program_no_longer_takes_back() -> None:
    assert set(WAYS) == {*change_log.UNDO, "setting.set"}


@pytest.mark.parametrize(("was", "new", "by_agent"), [
    (["ls"], ["ls", "git status"], False), (["ls", "git status"], ["ls"], False),
    (["ls"], ["ls", "git status"], True),  # an agent narrowing the list needs no card
])
async def test_a_rule_that_reads_as_a_secret_stays_when_another_goes_back(
        world, was: list[str], new: list[str], by_agent: bool) -> None:
    rule = "curl -H 'Authorization: Bearer " + "a1B2" * 6 + "'"
    source, change_id, now, _was = await _setting("guard.allow_prefixes", [rule, *was], [rule, *new])(world)
    assert set(await now()) == {rule, *new}
    if by_agent:
        assert (await settings_changes.reset(change_id=change_id, actor=PANE, reason="r"))["status"] == "applied"
    else:
        assert await change_log.undo(source, change_id) == {"ok": True}
    assert set(await now()) == {rule, *was}


@pytest.mark.parametrize(("dropped", "by_agent"), [(False, False), (True, False), (False, True)])
async def test_a_rule_that_reads_as_a_secret_goes_back_once_navide_started_again(
        world, caplog, dropped: bool, by_agent: bool) -> None:
    caplog.set_level("DEBUG")
    rule = "curl -H 'Authorization: Bearer " + "a1B2" * 6 + "'"
    was, new = ([rule, "ls"], ["ls"]) if dropped else (["ls"], ["ls", rule])
    _source, change_id, now, _was = await _setting("guard.allow_prefixes", was, new)(world)
    settings_changes._set_audit_for_test(settings_changes.SettingsAudit(world.env["db"]))
    if by_agent:  # narrowing the list: no card
        out = await settings_changes.reset(change_id=change_id, actor=PANE, reason="r")
    else:
        out = await change_log.undo("setting", change_id)
    assert out["ok"] is True, out
    assert set(await now()) == set(was)
    assert (await settings_changes.revert_by_user(change_id))["error_code"] == "already-reverted"
    assert "a1B2" not in caplog.text


async def test_an_agent_takes_its_own_setting_back(world) -> None:
    _source, change_id, now, was = await _setting(STUCK, 20, 60)(world)
    out = await settings_changes.reset(change_id=change_id, actor=PANE, reason="the user asked")
    assert (out["ok"], out["status"]) == (True, "applied")
    assert await now() == was
