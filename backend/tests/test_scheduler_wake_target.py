"""A scheduled message whose pane no window holds wakes it first (11-29: after a
crash and reboot the workspace was open nowhere, the id named nothing live, and the
weekly job was skipped as target_gone instead of waking its conversation).

The wake goes by the session of the record held under that exact id, never by a
pane name; a pane the conversation comes back as under a new id takes the job
(``rebound_from``). A run that still misses its target is told at once."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from agent_team_backend import agent_messaging, app, channels
from agent_team_backend import scheduler as sched_mod
from agent_team_backend.db import Database
from agent_team_backend.mcp_server import server as mcp
from agent_team_backend.scheduler import SchedulerService
from agent_team_backend.scheduler_store import SchedulerStore

T0 = 1_800_000_000.0


class Clock:
    def __init__(self) -> None:
        self.t = T0

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def env(tmp_path: Path, monkeypatch):
    db = Database(tmp_path / "navide.db")

    async def notify(jobs: list) -> None:
        pass

    service = SchedulerService(SchedulerStore(db), clock=Clock(), bridge=sched_mod.LiveBridge(), notify=notify)
    monkeypatch.setattr(sched_mod, "_service", service)
    ws = tmp_path / "proj"
    ws.mkdir()
    agent_messaging._reset_for_test()
    sent: list[dict[str, Any]] = []
    wakes: list[tuple[str, str, str]] = []
    events: list[dict[str, Any]] = []
    wake_answer: dict[str, Any] = {"ok": True, "pane_id": "new-2"}

    async def fake_send(caller, to, text, **kwargs):
        sent.append({"to": to, "pane_id": kwargs.get("pane_id"), "open_target": kwargs.get("open_target")})
        if kwargs.get("pane_id") and agent_messaging.current(kwargs["pane_id"]) is None:
            return {"ok": False, "error": "unknown pane_id", "error_code": "unknown-pane-id"}
        return {"ok": True, "msg_key": "k1", "status": "delivered"}

    async def fake_wake(pane_id: str, workspace_path: str, session_id: str) -> dict[str, Any]:
        wakes.append((pane_id, workspace_path, session_id))
        return dict(wake_answer)

    async def fake_broadcast(event, **_kw):
        events.append(event)

    monkeypatch.setattr(mcp, "_send", fake_send)
    monkeypatch.setattr(channels, "wake_pane", fake_wake)
    monkeypatch.setattr(app, "broadcast", fake_broadcast)
    monkeypatch.setattr(channels, "get_manager", lambda: None)
    yield {"service": service, "ws": str(ws), "sent": sent, "wakes": wakes,
           "wake_answer": wake_answer, "events": events}
    agent_messaging._reset_for_test()
    db.close()


def record(ws: str, pane_id: str, session_id: str = "", name: str = "自動化運作") -> None:
    app.project_store.record_manual_pane_spawn(ws, pane_id=pane_id, agent="claude", session_id=session_id)
    app.project_store.rename_pane(ws, pane_id=pane_id, custom_name=name)


async def run(service: SchedulerService, ws: str, pane_id: str = "old-1") -> dict[str, Any]:
    job = (await service.upsert({
        "name": "weekly",
        "schedule": {"kind": "every", "every_ms": 3_600_000},
        "action": {"kind": "message", "workspace": ws, "pane_id": pane_id, "text": "go"},
    }))["job"]
    assert (await service.run_now(job["id"]))["ok"] is True
    for task, _manual in list(service._runs.values()):  # noqa: SLF001
        await task
    return await service.store.get_job(job["id"])


async def last_run(service: SchedulerService, job_id: str) -> dict[str, Any]:
    return (await service.store.list_runs(job_id, 1))[0]


async def test_a_pane_no_window_holds_is_woken_and_the_job_follows_it(env) -> None:
    """The 11-29 case: record under the old id, no registry entry at all."""
    record(env["ws"], "old-1", "sess-a")
    agent_messaging.register("new-2", "自動化運作", env["ws"], "claude")
    job = await run(env["service"], env["ws"])
    assert env["wakes"] == [("old-1", env["ws"], "sess-a")]
    assert env["sent"][-1]["pane_id"] == "new-2"
    assert (await last_run(env["service"], job["id"]))["status"] == "ok"
    assert job["action"]["pane_id"] == "new-2"
    assert job["state"]["rebound_from"] == "old-1"
    assert job["owner"] == {"kind": "user"} and job["updated_by"] == {"kind": "user"}


async def test_woken_in_place_keeps_the_id(env, monkeypatch) -> None:
    record(env["ws"], "old-1", "sess-a")

    async def wake_then_hold(pane_id, workspace_path, session_id):
        env["wakes"].append((pane_id, workspace_path, session_id))
        agent_messaging.register("old-1", "自動化運作", env["ws"], "claude")
        return {"ok": True, "pane_id": "old-1"}

    monkeypatch.setattr(channels, "wake_pane", wake_then_hold)
    job = await run(env["service"], env["ws"])
    assert env["wakes"] == [("old-1", env["ws"], "sess-a")]
    assert env["sent"][-1]["pane_id"] == "old-1"
    assert job["action"]["pane_id"] == "old-1"
    assert "rebound_from" not in job["state"]


async def test_a_held_pane_is_not_woken_here(env) -> None:
    """A placeholder a window holds is opened by the send itself (open_target)."""
    record(env["ws"], "old-1", "sess-a")
    agent_messaging.register("old-1", "自動化運作", env["ws"], "claude")
    await run(env["service"], env["ws"])
    assert env["wakes"] == []
    assert env["sent"][-1] == {"to": "", "pane_id": "old-1", "open_target": True}


async def test_the_same_name_alone_never_rebinds(env) -> None:
    """No record under the id (or one with no session): nothing to wake, and a live
    pane of the same name is not taken for it."""
    record(env["ws"], "other-9", "sess-b")
    agent_messaging.register("other-9", "自動化運作", env["ws"], "claude")
    job = await run(env["service"], env["ws"], "old-1")
    assert env["wakes"] == []
    assert job["action"]["pane_id"] == "old-1"
    assert (await last_run(env["service"], job["id"]))["reason"] == "target_gone"

    record(env["ws"], "nosess-1", "")
    job = await run(env["service"], env["ws"], "nosess-1")
    assert env["wakes"] == []
    assert job["action"]["pane_id"] == "nosess-1"


async def test_conversation_open_in_one_other_pane_takes_the_job(env) -> None:
    record(env["ws"], "old-1", "sess-a")
    record(env["ws"], "live-3", "sess-a")
    agent_messaging.register("live-3", "自動化運作", env["ws"], "claude")
    env["wake_answer"].clear()
    env["wake_answer"].update({"ok": False, "code": "session-open-elsewhere", "open_pane_id": "live-3"})
    job = await run(env["service"], env["ws"])
    assert env["sent"][-1]["pane_id"] == "live-3"
    assert job["action"]["pane_id"] == "live-3"
    assert job["state"]["rebound_from"] == "old-1"


async def test_a_failed_wake_is_told_at_once(env) -> None:
    record(env["ws"], "old-1", "sess-a")
    env["wake_answer"].clear()
    env["wake_answer"].update({"ok": False, "code": "quota", "started": False})
    job = await run(env["service"], env["ws"])
    assert env["sent"] == []
    row = await last_run(env["service"], job["id"])
    assert row["status"] == "skipped" and row["reason"] == "target_gone"
    assert "quota" in row["detail"]
    assert job["action"]["pane_id"] == "old-1" and job["enabled"] is True
    notices = [e for e in env["events"] if e["type"] == "scheduler.job_not_sent"]
    assert len(notices) == 1
    payload = notices[0]["payload"]
    assert payload["id"] == job["id"] and payload["pane_id"] == "old-1"
    assert payload["reason"] == "target_gone" and payload["wake_code"] == "quota"


async def test_no_window_is_not_target_gone(env) -> None:
    record(env["ws"], "old-1", "sess-a")
    env["wake_answer"].clear()
    env["wake_answer"].update({"ok": False, "code": "no-window", "started": False})
    job = await run(env["service"], env["ws"])
    row = await last_run(env["service"], job["id"])
    assert row["reason"] == "no_window"
    assert job["state"]["consecutive_target_gone"] == 0
    assert [e for e in env["events"] if e["type"] == "scheduler.job_not_sent"] == []


async def test_a_plain_gone_target_is_told_at_once_and_reaches_the_chats(env, monkeypatch) -> None:
    told: list[dict[str, Any]] = []

    class Manager:
        async def notify_schedule_not_sent(self, **kw):
            told.append(kw)
            return 1

    monkeypatch.setattr(channels, "get_manager", lambda: Manager())
    job = await run(env["service"], env["ws"], "gone-1")
    notices = [e for e in env["events"] if e["type"] == "scheduler.job_not_sent"]
    assert [n["payload"]["id"] for n in notices] == [job["id"]]
    assert told == [{"job_id": job["id"], "name": "weekly", "target_pane_id": "gone-1", "workspace": env["ws"],
                     "wake_code": "", "owner_pane_id": ""}]


async def test_a_target_taken_over_by_another_pane_hands_it_the_job(env) -> None:
    """Pane succession: the wake answers with the pane that took the closed target over,
    which runs another conversation; the job follows it all the same."""
    record(env["ws"], "old-1", "sess-a")
    agent_messaging.register("succ-2", "自動化運作-續", env["ws"], "claude")
    env["wake_answer"].clear()
    env["wake_answer"].update({"ok": True, "pane_id": "succ-2", "succeeded": True})
    job = await run(env["service"], env["ws"])
    assert env["sent"][-1]["pane_id"] == "succ-2"
    assert job["action"]["pane_id"] == "succ-2"
    assert job["state"]["rebound_from"] == "old-1"
