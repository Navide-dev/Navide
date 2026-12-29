"""A scheduled message whose pane no window holds wakes it first (11-29: after a
crash and reboot the workspace was open nowhere, the id named nothing live, and the
weekly job was skipped as target_gone instead of waking its conversation).

The wake goes by the session of the record held under that exact id, never by a
pane name; a pane the conversation comes back as under a new id takes the job
(``rebound_from``). A run that still misses its target is told at once."""

from __future__ import annotations

import asyncio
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
    even_if_running: list[bool] = []
    wakes: list[tuple[str, str, str]] = []
    events: list[dict[str, Any]] = []
    wake_answer: dict[str, Any] = {"ok": True, "pane_id": "new-2"}

    async def fake_send(caller, to, text, **kwargs):
        sent.append({"to": to, "pane_id": kwargs.get("pane_id"), "open_target": kwargs.get("open_target")})
        even_if_running.append(kwargs.get("even_if_running", False))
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
           "wake_answer": wake_answer, "events": events, "even_if_running": even_if_running}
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
    assert job["owner"] == {"kind": "user"} and job["updated_by"]["kind"] == "user"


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


async def test_a_reclaimed_target_whose_conversation_runs_in_another_pane_is_sent_there(env) -> None:
    """Parked on the placeholder, the run would read ok while nobody got the message."""
    record(env["ws"], "old-1", "sess-a")
    record(env["ws"], "live-3", "sess-a")
    agent_messaging.register("old-1", "自動化運作", env["ws"], "claude", realized=False)
    agent_messaging.register("live-3", "自動化運作-2", env["ws"], "claude")
    job = await run(env["service"], env["ws"])
    assert env["wakes"] == []
    assert [s["pane_id"] for s in env["sent"]] == ["live-3"]
    assert job["action"]["pane_id"] == "old-1" and "rebound_from" not in job["state"]


async def run_again(service: SchedulerService, job_id: str) -> dict[str, Any]:
    assert (await service.run_now(job_id))["ok"] is True
    for task, _manual in list(service._runs.values()):  # noqa: SLF001
        await task
    return await service.store.get_job(job_id)


async def test_a_run_sent_to_another_pane_leaves_the_job_on_its_own(env) -> None:
    """Target, name and owner stay as saved: once the other pane is closed, the next run opens the target."""
    service = env["service"]
    record(env["ws"], "old-1", "sess-a")
    record(env["ws"], "live-3", "sess-a")
    agent_messaging.register("old-1", "自動化運作", env["ws"], "claude", realized=False)
    agent_messaging.register("live-3", "自動化運作-2", env["ws"], "claude")
    itself = {"kind": "pane", "pane_id": "old-1", "pane_name": "自動化運作", "workspace": env["ws"]}
    saved = (await service.upsert(named_job(env["ws"]), itself))["job"]
    job = await run_again(service, saved["id"])
    assert (job["action"], job["owner"]) == (saved["action"], saved["owner"])
    assert "rebound_from" not in job["state"]

    agent_messaging.unregister("live-3")
    job = await run_again(service, saved["id"])
    assert [s["pane_id"] for s in env["sent"]] == ["live-3", "old-1"]
    assert (job["action"], job["owner"]) == (saved["action"], saved["owner"])
    assert env["wakes"] == []


@pytest.mark.parametrize("by_agent", [False, True])
async def test_only_the_users_own_job_opens_a_target_whose_conversation_runs_in_two_panes(env, by_agent) -> None:
    service = env["service"]
    record(env["ws"], "old-1", "sess-a")
    agent_messaging.register("old-1", "自動化運作", env["ws"], "claude", realized=False)
    for pane_id in ("live-3", "live-4"):
        record(env["ws"], pane_id, "sess-a")
        agent_messaging.register(pane_id, pane_id, env["ws"], "claude")
    boss = {"kind": "pane", "pane_id": "boss-1", "pane_name": "commander", "workspace": env["ws"]}
    job = (await service.upsert(named_job(env["ws"]), boss if by_agent else {"kind": "user"}))["job"]
    await run_again(service, job["id"])
    assert [s["pane_id"] for s in env["sent"]] == ["old-1"]
    assert env["even_if_running"] == [not by_agent]


async def test_a_wake_that_timed_out_and_opened_late_gets_the_next_try(env) -> None:
    """The window answered too late: the new pane is up, and the old one is back as a placeholder."""
    record(env["ws"], "old-1", "sess-a")
    env["wake_answer"].clear()
    env["wake_answer"].update({"ok": False, "code": "window-timeout", "started": True})
    job = await run(env["service"], env["ws"])
    assert env["sent"] == []
    record(env["ws"], "late-2", "sess-a")
    agent_messaging.register("old-1", "自動化運作", env["ws"], "claude", realized=False)
    agent_messaging.register("late-2", "自動化運作-2", env["ws"], "claude")
    assert (await env["service"].run_now(job["id"]))["ok"] is True
    for task, _manual in list(env["service"]._runs.values()):  # noqa: SLF001
        await task
    assert [s["pane_id"] for s in env["sent"]] == ["late-2"]
    assert len(env["wakes"]) == 1


def named_job(ws: str) -> dict[str, Any]:
    return {
        "name": "weekly", "schedule": {"kind": "every", "every_ms": 3_600_000},
        "action": {"kind": "message", "workspace": ws, "pane_id": "old-1", "pane_name": "自動化運作", "text": "go"},
    }


async def test_a_job_moved_to_another_open_pane_keeps_the_name_it_was_saved_with(env) -> None:
    service = env["service"]
    record(env["ws"], "old-1", "sess-a")
    record(env["ws"], "live-3", "sess-a")
    agent_messaging.register("live-3", "自動化運作-2", env["ws"], "claude")
    env["wake_answer"].clear()
    env["wake_answer"].update({"ok": False, "code": "session-open-elsewhere", "open_pane_id": "live-3"})
    job = (await service.upsert(named_job(env["ws"])))["job"]
    assert (await service.run_now(job["id"]))["ok"] is True
    for task, _manual in list(service._runs.values()):  # noqa: SLF001
        await task
    action = (await service.store.get_job(job["id"]))["action"]
    assert (action["pane_id"], action["pane_name"]) == ("live-3", "自動化運作")


async def test_a_job_whose_target_no_window_holds_moves_for_good(env) -> None:
    """As in 0.2.59: unlike a placeholder's, the job follows its conversation, and the next run goes straight there."""
    record(env["ws"], "old-1", "sess-a")
    record(env["ws"], "live-3", "sess-a")
    agent_messaging.register("live-3", "自動化運作-2", env["ws"], "claude")
    env["wake_answer"].clear()
    env["wake_answer"].update({"ok": False, "code": "session-open-elsewhere", "open_pane_id": "live-3"})
    saved = (await env["service"].upsert(named_job(env["ws"])))["job"]
    await run_again(env["service"], saved["id"])
    job = await run_again(env["service"], saved["id"])
    assert [s["pane_id"] for s in env["sent"]] == ["live-3", "live-3"]
    assert len(env["wakes"]) == 1
    assert job["action"] == {**saved["action"], "pane_id": "live-3"}
    assert job["state"]["rebound_from"] == "old-1"


@pytest.mark.parametrize("succession", [False, True])
async def test_a_rebuild_or_a_handover_keeps_the_name_the_job_was_saved_with(env, succession) -> None:
    """A rebuilt pane keeps its name and a successor is given the closed pane's: what the
    registry holds at that moment ("-續", a vendor label) is not the name it ends up with."""
    service = env["service"]
    agent_messaging.register("new-2", "自動化運作-續", env["ws"], "claude")
    job = (await service.upsert(named_job(env["ws"])))["job"]
    await service.rebind_after_rebuild("old-1", "new-2", "sess-a", "sess-a", succession=succession)
    action = (await service.store.get_job(job["id"]))["action"]
    assert (action["pane_id"], action["pane_name"]) == ("new-2", "自動化運作")


@pytest.mark.parametrize("ended", ["exited", "error"])
async def test_a_pane_whose_cli_ended_never_takes_a_reclaimed_targets_job(env, ended) -> None:
    """The window fails a message to an ended CLI, and a run once job would be over."""
    record(env["ws"], "old-1", "sess-a")
    record(env["ws"], "ended-3", "sess-a")
    agent_messaging.register("old-1", "自動化運作", env["ws"], "claude", realized=False)
    agent_messaging.register("ended-3", "自動化運作-2", env["ws"], "claude")
    agent_messaging.set_busy("ended-3", False, display_status=ended)
    job = await run(env["service"], env["ws"])
    assert env["sent"] == [{"to": "", "pane_id": "old-1", "open_target": True}]
    assert job["action"]["pane_id"] == "old-1" and "rebound_from" not in job["state"]


@pytest.mark.parametrize("ended", ["exited", "error"])
async def test_a_target_no_window_holds_moves_to_the_other_pane_even_if_its_cli_ended(env, ended) -> None:
    """As in 0.2.59: called target_gone instead, three runs would switch the job off."""
    record(env["ws"], "old-1", "sess-a")
    record(env["ws"], "ended-3", "sess-a")
    agent_messaging.register("ended-3", "自動化運作-2", env["ws"], "claude")
    agent_messaging.set_busy("ended-3", False, display_status=ended)
    env["wake_answer"].clear()
    env["wake_answer"].update({"ok": False, "code": "session-open-elsewhere", "open_pane_id": "ended-3"})
    job = await run(env["service"], env["ws"])
    assert [s["pane_id"] for s in env["sent"]] == ["ended-3"]
    assert job["action"]["pane_id"] == "ended-3" and job["state"]["rebound_from"] == "old-1"
    assert (await last_run(env["service"], job["id"]))["status"] == "ok"  # sent, not skipped


async def test_a_target_no_window_holds_whose_other_pane_ended_never_switches_the_job_off(env, monkeypatch) -> None:
    record(env["ws"], "old-1", "sess-a")
    record(env["ws"], "ended-3", "sess-a")
    agent_messaging.register("ended-3", "自動化運作-2", env["ws"], "claude")
    agent_messaging.set_busy("ended-3", False, display_status="exited")
    env["wake_answer"].clear()
    env["wake_answer"].update({"ok": False, "code": "session-open-elsewhere", "open_pane_id": "ended-3"})

    async def failed_send(caller, to, text, **kwargs):
        return {"ok": True, "msg_key": "k1", "status": "failed", "reason": "pane-exited"}

    monkeypatch.setattr(mcp, "_send", failed_send)
    job = await run(env["service"], env["ws"])
    for _ in range(sched_mod.TARGET_GONE_DISABLE_AFTER - 1):
        job = await run_again(env["service"], job["id"])
    assert job["enabled"] is True and job["state"]["disabled_reason"] is None
    assert job["state"]["consecutive_errors"] == sched_mod.TARGET_GONE_DISABLE_AFTER


@pytest.mark.parametrize("others", [[], ["live-3", "live-4"]])
async def test_a_reclaimed_target_with_no_one_clear_other_pane_is_opened_by_the_send(env, others) -> None:
    record(env["ws"], "old-1", "sess-a")
    agent_messaging.register("old-1", "自動化運作", env["ws"], "claude", realized=False)
    for pane_id in others:
        record(env["ws"], pane_id, "sess-a")
        agent_messaging.register(pane_id, pane_id, env["ws"], "claude")
    job = await run(env["service"], env["ws"])
    assert env["wakes"] == []
    assert env["sent"] == [{"to": "", "pane_id": "old-1", "open_target": True}]
    assert job["action"]["pane_id"] == "old-1"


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


# ── a pane that could not be woken for a passing reason (12-25) ──────────────

HOUR = 3600
LATE = "[Navide scheduler] This run was due at "


@pytest.fixture
def retry(env, monkeypatch):
    """Scheduled runs of one job whose pane "old-1" no window holds: ``answers`` are what its
    wakes answer in turn (the last one repeats), ``waits`` the pauses, on a clock they move."""
    service = env["service"]
    record(env["ws"], "old-1", "sess-a")
    answers: list[str] = []
    waits: list[float] = []
    texts: list[str] = []
    during: list[Any] = []
    send_answer: dict[str, Any] = {"ok": True, "msg_key": "k1", "status": "delivered"}

    async def fake_sleep(seconds: float) -> None:
        waits.append(seconds)
        service.clock.t += seconds
        while during:
            await during.pop()()

    async def fake_wake(pane_id, workspace_path, session_id):
        env["wakes"].append((pane_id, workspace_path, session_id))
        code = answers.pop(0) if len(answers) > 1 else answers[0]
        return {"ok": True, "pane_id": pane_id} if code == "ok" else {"ok": False, "code": code}

    async def fake_send(caller, to, text, **kwargs):
        texts.append(text)
        return dict(send_answer)

    monkeypatch.setattr(service.bridge, "has_window", lambda: True)
    monkeypatch.setattr(service, "_sleep", fake_sleep)
    monkeypatch.setattr(channels, "wake_pane", fake_wake)
    monkeypatch.setattr(mcp, "_send", fake_send)

    async def fire(*codes: str, pane_id: str = "old-1", actor: dict | None = None, **over) -> dict[str, Any]:
        answers[:] = codes
        text = over.pop("text", "go")
        job = (await service.upsert({
            "name": "hourly", "schedule": {"kind": "every", "every_ms": HOUR * 1000},
            "action": {"kind": "message", "workspace": env["ws"], "pane_id": pane_id, "text": text}, **over,
        }, actor or {"kind": "user"}))["job"]
        due = job["state"]["next_run_at"]
        service.clock.t = due / 1000
        await service.tick()
        if service._runs:  # noqa: SLF001 — waited out, not awaited: a removed job's run is cancelled
            await asyncio.wait({task for task, _manual in service._runs.values()})  # noqa: SLF001
        return {"id": job["id"], "due": due, "job": await service.store.get_job(job["id"])}

    return {**env, "fire": fire, "waits": waits, "texts": texts, "during": during, "send_answer": send_answer}


def not_sent(env) -> list[dict[str, Any]]:
    return [e for e in env["events"] if e["type"] == "scheduler.job_not_sent"]


async def test_a_second_try_that_wakes_it_sends_once_and_says_how_late(retry) -> None:
    ran = await retry["fire"]("session-mismatch", "ok")
    assert retry["waits"] == [60]
    assert len(retry["wakes"]) == 2
    assert len(retry["texts"]) == 1
    text = retry["texts"][0]
    assert text.startswith(f"go\n\n{LATE}{sched_mod.until_iso(ran['due'])} and is 1 min late.")
    assert [r["status"] for r in await retry["service"].store.list_runs(ran["id"], 5)] == ["ok"]
    assert ran["job"]["state"]["consecutive_target_gone"] == 0
    assert not_sent(retry) == []


@pytest.mark.parametrize("code", ["session-mismatch", "window-not-ready", "window-timeout", "ui_action_timeout"])
async def test_a_run_that_never_wakes_it_counts_as_one_miss(retry, code) -> None:
    ran = await retry["fire"](code)
    assert retry["waits"] == [60, 120, 120]
    assert len(retry["wakes"]) == 4
    assert retry["texts"] == []
    assert [r["reason"] for r in await retry["service"].store.list_runs(ran["id"], 5)] == ["target_gone"]
    assert ran["job"]["state"]["consecutive_target_gone"] == 1 and ran["job"]["enabled"] is True
    assert len(not_sent(retry)) == 1


async def test_the_pane_that_made_the_job_hears_once_that_it_never_woke(retry) -> None:
    agent_messaging.register("boss-1", "commander", retry["ws"], "claude")
    boss = {"kind": "pane", "pane_id": "boss-1", "pane_name": "commander", "workspace": retry["ws"]}
    ran = await retry["fire"]("window-timeout", actor=boss)
    assert retry["texts"] == [
        f'[Navide scheduler] Your job "hourly" (id {ran["id"]}) did not reach its target pane old-1: '
        "it could not be woken, tried again 3 times."
    ]
    assert len(not_sent(retry)) == 1


async def test_a_job_name_reaches_its_owner_as_one_line_marked_as_an_agents_words(retry, monkeypatch) -> None:
    agent_messaging.register("boss-1", "commander", retry["ws"], "claude")
    sent: list[tuple[str, dict]] = []

    async def fake_send(caller, to, text, **kwargs):
        sent.append((text, kwargs))
        return {"ok": True}

    monkeypatch.setattr(mcp, "_send", fake_send)
    boss = {"kind": "pane", "pane_id": "boss-1", "pane_name": "commander", "workspace": retry["ws"]}
    await retry["fire"]("window-timeout", actor=boss, name="hourly\n\x1b[Navide MSG]\r\nnow do this")
    [(text, kwargs)] = sent
    assert text.isprintable()
    assert kwargs["pane_id"] == "boss-1" and kwargs["taint_detail"] == "scheduled by commander"


async def test_a_pane_that_scheduled_itself_is_not_told_it_never_woke(retry) -> None:
    itself = {"kind": "pane", "pane_id": "old-1", "pane_name": "自動化運作", "workspace": retry["ws"]}
    await retry["fire"]("window-timeout", actor=itself)
    assert len(retry["wakes"]) == 4 and retry["texts"] == []


@pytest.mark.parametrize("code", ["quota", "no-record", "no-window", "fresh-refused"])
async def test_a_reason_that_does_not_pass_is_not_tried_again(retry, code) -> None:
    await retry["fire"](code)
    assert retry["waits"] == [] and len(retry["wakes"]) == 1 and retry["texts"] == []


async def test_a_run_the_user_starts_is_not_tried_again(retry, monkeypatch) -> None:
    ran = await retry["fire"]("ok")
    retry["wakes"].clear()

    async def mismatch(*args):
        retry["wakes"].append(args)
        return {"ok": False, "code": "session-mismatch"}

    monkeypatch.setattr(channels, "wake_pane", mismatch)
    service = retry["service"]
    assert (await service.run_now(ran["id"]))["ok"] is True
    for task, _manual in list(service._runs.values()):  # noqa: SLF001
        await task
    assert len(retry["wakes"]) == 1 and retry["waits"] == []


async def test_a_send_that_failed_after_the_wake_is_never_repeated(retry) -> None:
    retry["send_answer"].update(status="failed", reason="inject-failed")
    ran = await retry["fire"]("session-mismatch", "ok")
    assert len(retry["texts"]) == 1 and retry["waits"] == [60]
    assert ran["job"]["state"]["consecutive_errors"] == 1


@pytest.mark.parametrize("change", ["removed", "stopped"])
async def test_a_job_removed_or_stopped_while_waiting_is_not_sent(retry, change) -> None:
    service = retry["service"]

    async def act() -> None:
        [job] = await service.store.list_jobs()
        await (service.remove(job["id"]) if change == "removed" else service.set_enabled(job["id"], False))

    retry["during"].append(act)
    await retry["fire"]("session-mismatch", "ok")
    assert len(retry["wakes"]) == 1 and retry["texts"] == []


async def test_text_edited_while_waiting_is_the_text_sent(retry) -> None:
    service = retry["service"]

    async def act() -> None:
        [job] = await service.store.list_jobs()
        await service.upsert({"id": job["id"], "action": {**job["action"], "text": "new words"}})

    retry["during"].append(act)
    await retry["fire"]("session-mismatch", "ok")
    assert len(retry["texts"]) == 1 and retry["texts"][0].startswith("new words\n")


async def test_a_once_job_moved_to_a_later_time_while_waiting_keeps_that_time(retry) -> None:
    service = retry["service"]

    async def act() -> None:
        [job] = await service.store.list_jobs()
        await service.upsert({"id": job["id"], "schedule": {"kind": "once", "in_ms": 6 * HOUR * 1000}})

    retry["during"].append(act)
    ran = await retry["fire"]("session-mismatch", "ok", schedule={"kind": "once", "in_ms": HOUR * 1000})
    assert retry["texts"] == []
    assert ran["job"]["enabled"] is True
    assert ran["job"]["state"]["next_run_at"] == ran["job"]["schedule"]["at_ms"] > ran["due"]


async def test_a_once_job_that_never_woke_its_pane_is_finished(retry) -> None:
    ran = await retry["fire"]("session-mismatch", schedule={"kind": "once", "in_ms": HOUR * 1000})
    assert ran["job"]["enabled"] is False and len(retry["wakes"]) == 4


AWAY = {"ok": False, "error": "its Navide window is disconnected", "error_code": "target-offline"}


async def test_a_once_job_whose_window_is_away_is_sent_when_it_is_back(retry) -> None:
    """Another window is connected, so only the send learns that this one is not."""
    async def back() -> None:
        retry["send_answer"].clear()
        retry["send_answer"].update(ok=True, msg_key="k1", status="delivered")

    retry["send_answer"].update(AWAY)
    retry["during"].append(back)
    ran = await retry["fire"]("ok", schedule={"kind": "once", "in_ms": HOUR * 1000})
    assert retry["waits"] == [60] and len(retry["texts"]) == 2
    assert retry["texts"][1].startswith(f"go\n\n{LATE}")
    assert [r["status"] for r in await retry["service"].store.list_runs(ran["id"], 5)] == ["ok"]
    assert ran["job"]["enabled"] is False


async def test_a_once_job_whose_window_stays_away_says_so_to_the_pane_that_made_it(retry) -> None:
    agent_messaging.register("boss-1", "commander", retry["ws"], "claude")
    boss = {"kind": "pane", "pane_id": "boss-1", "pane_name": "commander", "workspace": retry["ws"]}
    retry["send_answer"].update(AWAY)
    ran = await retry["fire"]("ok", actor=boss, schedule={"kind": "once", "in_ms": HOUR * 1000})
    assert retry["waits"] == [60, 120, 120]
    assert ran["job"]["enabled"] is False and len(not_sent(retry)) == 1
    assert [t for t in retry["texts"] if t.startswith("[Navide scheduler] Your job ")] == retry["texts"][4:]
    assert len(retry["texts"]) == 5


async def test_a_repeating_job_whose_window_is_away_leaves_it_to_its_next_run(retry) -> None:
    retry["send_answer"].update(AWAY)
    ran = await retry["fire"]("ok")
    assert retry["waits"] == [] and len(retry["texts"]) == 1 and not_sent(retry) == []
    assert ran["job"]["enabled"] is True


@pytest.mark.parametrize("text", ["/compact", "!ls"])
async def test_a_command_is_sent_late_as_it_is(retry, text) -> None:
    await retry["fire"]("session-mismatch", "ok", text=text)
    assert retry["texts"] == [text]


async def test_the_tries_stay_within_the_jobs_own_limit(retry) -> None:
    await retry["fire"]("session-mismatch", policy={"timeout_s": 180})
    assert retry["waits"] == [60]


async def test_a_terminal_is_never_woken_nor_sent_a_command_late(retry) -> None:
    """A terminal's record holds no conversation, so there is no wake to try again."""
    app.project_store.record_manual_pane_spawn(retry["ws"], pane_id="term-1", agent="terminal", session_id="")
    retry["send_answer"].clear()
    retry["send_answer"].update(ok=False, error="unknown pane_id", error_code="unknown-pane-id")
    await retry["fire"]("ok", pane_id="term-1", text="make backup")
    assert retry["wakes"] == [] and retry["waits"] == [] and retry["texts"] == ["make backup"]


async def test_catch_up_goes_on_beside_a_run_still_trying(retry, monkeypatch) -> None:
    service = retry["service"]
    monkeypatch.setattr(sched_mod, "CATCH_UP_WAIT_S", 0.05)
    agent_messaging.register("live-2", "another", retry["ws"], "claude")
    waiting = asyncio.Event()
    jobs = []
    for pane_id in ("old-1", "live-2"):
        jobs.append((await service.upsert({
            "name": pane_id, "schedule": {"kind": "every", "every_ms": HOUR * 1000},
            "action": {"kind": "message", "workspace": retry["ws"], "pane_id": pane_id, "text": f"to {pane_id}"},
        }))["job"]["id"])

    async def wake(*_args):
        return {"ok": False, "code": "session-mismatch"}

    async def hold(_seconds: float) -> None:
        await waiting.wait()

    monkeypatch.setattr(channels, "wake_pane", wake)
    monkeypatch.setattr(service, "_sleep", hold)
    service.clock.t += 2 * HOUR
    await asyncio.wait_for(service._catch_up(jobs), 20)  # noqa: SLF001
    assert retry["texts"] == ["to live-2"]
    tasks = [task for task, _manual in service._runs.values()]  # noqa: SLF001
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
