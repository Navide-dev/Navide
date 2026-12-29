"""The list of changes agents made, and taking one back: only while what it
left is still in force."""

from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging
from agent_team_backend import app as app_module
from agent_team_backend import (
    change_gate,
    change_gate_text,
    change_log,
    executions_service,
    settings_changes,
    settings_registry,
)
from agent_team_backend import scheduler as sched_mod
from agent_team_backend.db import Database
from agent_team_backend.scheduler import SchedulerService
from agent_team_backend.scheduler_store import SchedulerStore

PANE = {"kind": "pane", "pane_id": "p-1", "pane_name": "lead", "workspace": "/tmp/ws"}


class _Session:
    def __init__(self, main: bool) -> None:
        self.main = main
        self.sent: list[dict] = []

    async def send_json(self, frame: dict) -> None:
        self.sent.append(frame)


@pytest.fixture
def env(tmp_path: Path, monkeypatch):
    db = Database(tmp_path / "navide.db")
    change_gate._set_audit_for_test(change_gate.ChangeAudit(db))
    settings_changes._set_audit_for_test(settings_changes.SettingsAudit(db))

    async def broadcast(event: dict, *, exclude=None) -> None:
        pass

    monkeypatch.setattr(app_module, "broadcast", broadcast)
    monkeypatch.setattr(app_module, "broadcast_main_windows", broadcast)
    monkeypatch.setattr(app_module, "is_main_window", lambda s: getattr(s, "main", False))
    service = SchedulerService(SchedulerStore(db), clock=lambda: 1_800_000_000.0, bridge=SimpleNamespace())
    monkeypatch.setattr(sched_mod, "_service", service)
    yield SimpleNamespace(service=service, ws=str(tmp_path))
    change_gate._set_audit_for_test(None)
    settings_changes._set_audit_for_test(None)
    agent_messaging._reset_for_test()
    db.close()


def _record(kind: str, target_id: str, before: Any, after: Any, *, label: str = "nightly", status: str = "executed",
            actor: dict | None = None, instruction: dict | None = None) -> str:
    return change_gate.audit().add(kind=kind, target_id=target_id, label=label, before=before, after=after,
                                   actor=actor or PANE, instruction=instruction or {}, status=status)["id"]


def _page(**kw: Any) -> list[dict]:
    return change_log.page(change_log._rows(), lang="en-US", **kw)["changes"]


async def _job(env, minutes: int = 10) -> dict:
    return (await env.service.upsert({
        "name": "nightly", "schedule": {"kind": "every", "every_ms": minutes * 60_000},
        "action": {"kind": "message", "workspace": env.ws, "pane_name": "x", "text": "go"},
    }))["job"]


async def _edited(env) -> tuple[str, str]:
    """A job an agent moved from every 10 to every 20 minutes: (job, change)."""
    before = await _job(env)
    after = (await env.service.upsert({"id": before["id"], "schedule": {"kind": "every", "every_ms": 1_200_000}}))["job"]
    return before["id"], _record("scheduler.update", before["id"], before, after)


async def test_an_edited_schedule_goes_back_once(env) -> None:
    job_id, change = await _edited(env)
    row, = _page()
    assert (row["who"], row["undo"], row["was"] != row["now"]) == ("lead", "yes", True)
    assert await change_log.undo("gate", change) == {"ok": True}
    assert (await env.service.store.get_job(job_id))["schedule"]["every_ms"] == 600_000
    assert _page()[0]["undo"] == "undone" and _page(undoable=True) == []
    assert (await change_log.undo("gate", change))["code"] == "changed"


async def test_one_changed_again_since_is_left_alone(env) -> None:
    job_id, change = await _edited(env)
    await env.service.upsert({"id": job_id, "schedule": {"kind": "every", "every_ms": 3_600_000}})
    assert (await change_log.undo("gate", change))["code"] == "changed"
    assert (await env.service.store.get_job(job_id))["schedule"]["every_ms"] == 3_600_000
    assert _page()[0]["undo"] == "yes"


async def test_what_a_schedule_sends_is_recorded_only_when_it_may_be(env) -> None:
    from agent_team_backend import guard_off
    from agent_team_backend.mcp_server.server import _job_snapshot

    job = await _job(env)
    assert _job_snapshot(job)["action"] == job["action"]
    secret = "Authoriz" + "ation: Bearer " + "a1B2" * 10
    for key, text in (("text", secret), ("task", secret), ("text", "x" * (guard_off.KEEP_MAX + 1))):
        held = _job_snapshot({**job, "action": {"kind": "message", "pane_name": "x", key: text}})
        kept = change_gate.audit().get(_record("scheduler.remove", job["id"], held, None))["before"]
        assert kept["action"] == {"kind": "message", "pane_name": "x", "not_kept": True}
        # Only such an edit is not offered back; a pause and a deletion do not go by the text.
        for before, after in ((held, _job_snapshot(job)), (_job_snapshot(job), held)):
            _record("scheduler.update", job["id"], before, after)
            assert _page()[0]["undo"] == "no"
        for kind in ("scheduler.disable", "scheduler.enable", "scheduler.remove"):
            _record(kind, job["id"], held, None)
            assert _page()[0]["undo"] == "yes"
    _record("scheduler.update", job["id"], _job_snapshot(job), _job_snapshot({**job, "name": "other"}))
    assert _page()[0]["undo"] == "yes"


async def test_a_deleted_schedule_comes_back_from_the_trash(env) -> None:
    job = await _job(env)
    await env.service.remove(job["id"], trash=True)
    change = _record("scheduler.remove", job["id"], job, None)
    assert await change_log.undo("gate", change) == {"ok": True}
    assert await env.service.store.get_job(job["id"]) is not None
    gone = _record("scheduler.remove", "no-such-job", job, None)
    assert (await change_log.undo("gate", gone))["code"] == "gone"


async def test_a_deleted_schedule_is_offered_back_only_while_it_is_kept(env, monkeypatch) -> None:
    job = await _job(env)
    change, now = _record("scheduler.remove", job["id"], job, None), time.time()
    monkeypatch.setattr(time, "time", lambda: now + 23 * 3600)
    assert _page()[0]["undo"] == "yes" and len(_page(undoable=True)) == 1
    monkeypatch.setattr(time, "time", lambda: now + 25 * 3600)
    assert _page()[0]["undo"] == "no" and _page(undoable=True) == []
    # A list read before then still has the button: it says the same as ever.
    assert (await change_log.undo("gate", change))["code"] == "gone"


@pytest.mark.parametrize("lang", change_gate_text.LOCALES)
async def test_what_there_is_no_getting_back_says_so_in_the_list(env, lang: str) -> None:
    words = change_gate_text.s("cannot_undo", lang)
    for kind in sorted(change_gate_text.CANNOT_UNDO | {"scheduler.remove", "skill.create"}):
        _record(kind, "x", {"name": "x"}, None)
    shown = {row["kind"]: row.get("cannot_undo") for row in change_log.page(change_log._rows(), lang=lang)["changes"]}
    assert shown == {**dict.fromkeys(change_gate_text.CANNOT_UNDO, words), "scheduler.remove": None, "skill.create": None}


@pytest.mark.parametrize(("old", "new", "gone"), [(30, 7, True), (None, 30, True), (7, 30, False), (30, None, False)])
async def test_fewer_days_of_messages_are_not_offered_back(env, old: Any, new: Any, gone: bool) -> None:
    settings_changes.audit().add(key="agent_message_log.retention_days", old=old, new=new, tier="b", actor=PANE,
                                 reason="", status="approved")
    row, = _page()
    assert (row["undo"], "cannot_undo" in row) == ("no" if gone else "yes", gone)
    assert len(_page(undoable=True)) == int(not gone)


async def test_a_publishing_key_that_took_the_place_of_another_says_so(env) -> None:
    _record("developer_key.register", "developer/key", None, {"key": "replaced"})
    _record("developer_key.register", "developer/key", None, None)
    assert ["cannot_undo" in row for row in _page()] == [False, True]


async def test_a_paused_schedule_runs_again(env) -> None:
    job = await _job(env)
    await env.service.set_enabled(job["id"], False)
    change = _record("scheduler.disable", job["id"], job, None)
    assert await change_log.undo("gate", change) == {"ok": True}
    assert (await env.service.store.get_job(job["id"]))["enabled"] is True


@pytest.fixture
def crontab(monkeypatch):
    world = SimpleNamespace(lines=["0 3 * * * /bin/true"], restored=[], toggled=[])

    async def listing() -> dict:
        return {"crontab": {"entries": [
            {"raw": line, "enabled": not line.startswith("#")} for line in world.lines]}, "launch_agents": {"agents": []}}

    async def restore(raw: str) -> None:
        world.restored.append(raw)

    async def toggle(raw: str, enabled: bool) -> None:
        world.toggled.append((raw, enabled))

    monkeypatch.setattr(executions_service, "list_executions", listing)
    monkeypatch.setattr(executions_service, "restore_crontab_entry", restore)
    monkeypatch.setattr(executions_service, "set_crontab_enabled", toggle)
    return world


async def test_a_removed_system_job_comes_back_unless_it_is_there_again(env, crontab) -> None:
    line = "0 4 * * * /bin/date"
    job_id = executions_service.crontab_id(line)
    assert line not in job_id
    change = _record("execution.remove", job_id, {"kind": "crontab", "content": line}, {"removed": True})
    assert await change_log.undo("gate", change) == {"ok": True}
    assert crontab.restored == [line]
    again = _record("execution.remove", job_id, {"kind": "crontab", "content": line}, {"removed": True})
    crontab.lines.append(line)
    assert (await change_log.undo("gate", again))["code"] == "changed"
    kept_nothing = _record("execution.remove", job_id, {"kind": "crontab"}, {"removed": True})
    assert next(r for r in _page() if r["id"] == kept_nothing)["undo"] == "no"


async def test_a_disabled_system_job_is_looked_up_as_it_is_now(env, crontab) -> None:
    line = crontab.lines[0]
    change = _record("execution.disable", executions_service.crontab_id(line), {"enabled": True}, {"enabled": False})
    assert (await change_log.undo("gate", change))["code"] == "changed"
    crontab.lines = [executions_service.DISABLED_PREFIX + line]
    assert await change_log.undo("gate", change) == {"ok": True}
    assert crontab.toggled == [(executions_service.DISABLED_PREFIX + line, True)]
    # One that was off already took nothing away.
    idle = _record("execution.disable", executions_service.crontab_id(line), {"enabled": False}, {"enabled": False})
    assert (await change_log.undo("gate", idle))["code"] == "changed"


async def test_a_setting_goes_back_only_while_it_is_what_the_agent_left(env, monkeypatch) -> None:
    held = {"value": 20}

    async def read() -> Any:
        return held["value"]

    async def write(value: Any) -> None:
        held["value"] = value

    spec = SimpleNamespace(key="x.y", title="A number", label_key="", settings_path="", tier="a", default=1,
                           store=SimpleNamespace(read=read, write=write, change=None))
    monkeypatch.setattr(settings_registry, "lookup", lambda key: spec)
    monkeypatch.setattr(settings_registry, "effective", lambda _spec, value: value)
    change = settings_changes.audit().add(key="x.y", old=10, new=20, tier="a", actor=PANE, reason="", status="applied")
    row, = _page()
    assert (row["source"], row["old"], row["new"], row["undo"]) == ("setting", 10, 20, "yes")
    held["value"] = 30
    assert (await change_log.undo("setting", change["id"]))["code"] == "changed"
    held["value"] = 20
    assert await change_log.undo("setting", change["id"]) == {"ok": True}
    assert held["value"] == 10
    # The undo is no line of its own.
    assert [r["undo"] for r in _page()] == ["undone"]


def test_the_list_filters_searches_and_pages(env) -> None:
    for n in range(change_log.PAGE + 5):
        _record("commander.create", f"c{n}", None, {"name": "x"}, label=f"team {n}")
    _record("workspace.rename", "/tmp/ws", {"name": "Old"}, {"name": "New"}, label="Old",
            actor={"kind": "external", "client_name": "my-script"}, instruction={"read_outside": True})
    _record("scheduler.remove", "j", None, {"error": "x"}, status="failed")
    whole = change_log.page(change_log._rows(), lang="en-US")
    assert (whole["total"], len(whole["changes"])) == (change_log.PAGE + 6, change_log.PAGE)
    assert len(_page(offset=change_log.PAGE)) == 6
    row, = _page(undoable=True)
    assert (row["was"], row["now"], row["read_outside"]) == ("Old", "New", True)
    assert _page(query="MY-SCRIPT") == [row] and _page(query="no such words") == []


async def test_only_a_main_window_reads_or_takes_back(env) -> None:
    _, change = await _edited(env)
    for handler, payload in ((change_log.ws_list, {}), (change_log.ws_undo, {"source": "gate", "id": change})):
        plugin = _Session(main=False)
        await handler(plugin, "1", "t", payload)
        assert plugin.sent[-1].get("error")
    assert _page()[0]["undo"] == "yes"
    main = _Session(main=True)
    await change_log.ws_list(main, "2", "change_log.list", {"lang": "zh-TW"})
    assert main.sent[-1]["payload"]["total"] == 1


async def test_an_undone_job_stays_the_agents(env) -> None:
    """Whose words a job runs decides how Guard treats them (scheduler.view)."""
    agent = {"kind": "pane", "pane_id": "p-1", "pane_name": "lead", "workspace": env.ws}
    agent_messaging.register("p-1", "lead", env.ws, agent_key="claude")
    before = (await env.service.upsert({
        "name": "nightly", "schedule": {"kind": "every", "every_ms": 600_000},
        "action": {"kind": "message", "workspace": env.ws, "pane_name": "x", "text": "go"},
    }, agent))["job"]
    after = (await env.service.upsert({"id": before["id"], "name": "other"}))["job"]
    assert sched_mod.is_agent(before["updated_by"]) and not sched_mod.is_agent(after["updated_by"])
    assert await change_log.undo("gate", _record("scheduler.update", before["id"], before, after)) == {"ok": True}
    assert sched_mod.is_agent((await env.service.store.get_job(before["id"]))["updated_by"])
    assert (await env.service.set_enabled(before["id"], False, agent))["ok"] is True
    paused = _record("scheduler.disable", before["id"], {"enabled": True}, None)
    assert await change_log.undo("gate", paused) == {"ok": True}
    assert sched_mod.is_agent((await env.service.store.get_job(before["id"]))["updated_by"])


async def test_an_end_added_to_a_job_is_taken_off_again(env) -> None:
    before = (await env.service.upsert({
        "name": "nightly", "schedule": {"kind": "every", "every_ms": 600_000},
        "action": {"kind": "message", "workspace": env.ws, "pane_name": "x", "text": "go"},
    }))["job"]
    after = (await env.service.upsert(
        {"id": before["id"], "schedule": {**before["schedule"], "until": "2099-01-01T00:00:00+00:00"}}))["job"]
    assert after["schedule"]["until_ms"]
    assert await change_log.undo("gate", _record("scheduler.update", before["id"], before, after)) == {"ok": True}
    assert not (await env.service.store.get_job(before["id"]))["schedule"].get("until_ms")


def test_an_agents_own_undo_is_listed_and_a_users_is_not(env) -> None:
    log = settings_changes.audit()
    first = log.add(key="x.y", old=1, new=2, tier="a", actor=PANE, reason="", status="applied")
    log.add(key="x.y", old=2, new=1, tier="a", actor={**PANE, "read_outside": True}, reason="", status="applied",
            reverts=first["id"])
    second = log.add(key="x.z", old=1, new=2, tier="a", actor=PANE, reason="", status="applied")
    log.add(key="x.z", old=2, new=1, tier="a", actor={"kind": "user"}, reason="undo", status="reverted",
            reverts=second["id"])
    assert sorted((r["key"], r["undo"], r["read_outside"]) for r in _page()) == [
        ("x.y", "undone", False), ("x.y", "yes", True), ("x.z", "undone", False)]


async def test_a_kind_without_a_way_back_says_so(env) -> None:
    change = _record("commander.create", "c", {"name": "x"}, {"name": "x"})
    assert _page()[0]["undo"] == "no"
    assert (await change_log.undo("gate", change))["code"] == "failed"
    assert (await change_log.undo("gate", "no-such-change"))["code"] == "gone"


async def test_a_list_of_commands_is_shown_with_its_keys_hidden(env) -> None:
    key = "k" + "9" * 24
    rule = f"curl -H 'x-api-key: {key}'"
    settings_changes.audit().add(key="guard.allow_prefixes", old=["ls"], new=["ls", rule], tier="b", actor=PANE,
                                 reason="", status="applied")
    row, = _page()
    assert row["old"] == ["ls"] and row["new"][0] == "ls"
    assert key not in str(row)
    # What it is taken back by is as it was.
    assert settings_changes.audit().recent(limit=1)[0]["new"] == ["ls", rule]


async def test_a_record_from_before_that_goes_by_the_whole_line_does_not_show_it(env) -> None:
    key = "k" + "9" * 24
    line = f"0 3 * * * curl -H 'x-api-key: {key}' https://example.com"
    change = _record("execution.disable", f"crontab:{line}", {"enabled": True}, {"enabled": False}, label="backup")
    row = change_gate.audit().get(change)
    assert key in row["target_id"]  # kept as it was recorded
    assert key not in str(_page()) and key not in str(change_log.detail(row))
