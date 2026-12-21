"""A spent "-model" quota window never stops a scheduled run; a run that then
stops at that model's spent quota is recorded as failed and told, naming the
model and when it resets."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging, scheduler, usage_service
from agent_team_backend.db import Database
from agent_team_backend.scheduler import MODEL_QUOTA, MODEL_QUOTA_AFTER_RUN_MS, SchedulerService
from agent_team_backend.scheduler_store import SchedulerStore

T0 = 1_800_000_000.0
MINUTE = 60_000
RESET = "2027-01-22T08:00:00Z"


async def test_a_spent_claude_weekly_model_window_does_not_skip_the_run(monkeypatch) -> None:
    snap = usage_service._snapshot("claude", "ok", windows=[
        usage_service._window("session", "Session", 10, None),
        usage_service._window("weekly", "Weekly", 40, None),
        usage_service._window("weekly-model", "Fable only", 100, None),
    ])
    monkeypatch.setattr(scheduler, "commander_target", lambda action: action)
    monkeypatch.setattr(agent_messaging, "current", lambda pane_id: SimpleNamespace(agent_key="claude"))
    monkeypatch.setattr(usage_service.service, "payload", lambda: {"providers": {"claude": snap}})
    bridge = object.__new__(scheduler.LiveBridge)
    assert await bridge.budget_limited({"pane_id": "p"}) is False


class Bridge:
    def __init__(self) -> None:
        self.delivered: list[dict[str, Any]] = []
        self.told: list[tuple[dict[str, Any], dict[str, Any]]] = []

    def has_window(self) -> bool:
        return True

    async def window_holds(self, workspace: str) -> bool:
        return True

    def still_queued(self, msg_key: str | None) -> bool:
        return False

    def message_outcome(self, msg_key: str | None) -> dict[str, Any] | None:
        return None

    async def budget_limited(self, action: dict[str, Any]) -> bool:
        return False

    async def deliver(self, action: dict[str, Any]) -> dict[str, Any]:
        self.delivered.append(action)
        return {"status": "ok", "detail": "delivered", "msg_key": "k1"}

    async def target_pane_id(self, action: dict[str, Any]) -> str:
        return action.get("pane_id") or ""

    async def notify_not_sent(self, job: dict[str, Any], outcome: dict[str, Any]) -> None:
        self.told.append((job, outcome))


@pytest.fixture
async def env(tmp_path: Path):
    db = Database(tmp_path / "navide.db")
    clock = SimpleNamespace(t=T0)
    bridge = Bridge()

    async def sleep(seconds: float) -> None:
        clock.t += seconds

    async def notify(jobs: list) -> None:
        pass

    service = SchedulerService(SchedulerStore(db), clock=lambda: clock.t, sleep=sleep,
                               bridge=bridge, notify=notify)
    out = await service.upsert({
        "name": "nightly", "schedule": {"kind": "every", "every_ms": 10 * MINUTE},
        "action": {"kind": "message", "workspace": "/ws", "pane_id": "p1", "text": "hi"},
    })
    assert out["ok"], out
    job = out["job"]
    clock.t += 10 * 60
    await service.tick()
    for task, _manual in list(service._runs.values()):  # noqa: SLF001
        await task
    yield SimpleNamespace(service=service, bridge=bridge, job=job, clock=clock)
    db.close()


async def _state(env) -> dict[str, Any]:
    return (await env.service.store.get_job(env.job["id"]))["state"]


async def _runs(env) -> list[dict[str, Any]]:
    return (await env.service.runs(env.job["id"], 20))["runs"]


async def test_the_run_goes_out_then_its_model_quota_stop_is_told(env) -> None:
    assert len(env.bridge.delivered) == 1
    started = (await _state(env))["last_run_at"]
    assert (await _state(env))["last_status"] == "ok"

    told = await env.service.note_model_quota("p1", "Fable", RESET, started + 5 * MINUTE)

    assert told == [env.job["id"]]
    st = await _state(env)
    assert st["last_status"] == "error" and st["last_error_code"] == MODEL_QUOTA
    assert "Fable" in st["last_error"] and RESET in st["last_error"]
    run = (await _runs(env))[0]
    assert run["status"] == "error" and run["reason"] == MODEL_QUOTA
    [(job, outcome)] = env.bridge.told
    assert job["id"] == env.job["id"]
    assert outcome["reason"] == MODEL_QUOTA
    assert outcome["model"] == "Fable" and outcome["resets_at"] == RESET


async def test_a_model_quota_failure_keeps_the_schedule_on_time(env) -> None:
    before = await _state(env)
    started, next_run = before["last_run_at"], before["next_run_at"]
    await env.service.note_model_quota("p1", "Fable", RESET, started + MINUTE)

    st = await _state(env)
    assert st["consecutive_errors"] == 0 and st["backoff_until"] is None
    assert st["next_run_at"] == next_run == started + 10 * MINUTE
    env.clock.t = next_run / 1000
    await env.service.tick()
    for task, _manual in list(env.service._runs.values()):  # noqa: SLF001
        await task
    assert len(env.bridge.delivered) == 2
    st = await _state(env)
    assert st["last_run_at"] == next_run and st["last_status"] == "ok"
    assert st["next_run_at"] == next_run + 10 * MINUTE


async def test_the_same_run_is_told_once(env) -> None:
    started = (await _state(env))["last_run_at"]
    await env.service.note_model_quota("p1", "Fable", RESET, started + MINUTE)
    assert await env.service.note_model_quota("p1", "Fable", RESET, started + 2 * MINUTE) == []
    assert len(env.bridge.told) == 1


@pytest.mark.parametrize(("pane", "after_ms"), [
    ("p2", MINUTE),                              # another pane ran out
    ("p1", MODEL_QUOTA_AFTER_RUN_MS + MINUTE),   # long after the run
    ("p1", -MINUTE),                             # before the run
])
async def test_an_unrelated_limit_leaves_the_run_ok(env, pane: str, after_ms: int) -> None:
    started = (await _state(env))["last_run_at"]
    assert await env.service.note_model_quota(pane, "Fable", RESET, started + after_ms) == []
    assert (await _state(env))["last_status"] == "ok"
    assert [r["status"] for r in await _runs(env)] == ["ok"]
    assert env.bridge.told == []


async def test_live_bridge_puts_the_model_and_reset_on_both_notices(monkeypatch) -> None:
    from agent_team_backend import app

    events: list[tuple[str, dict[str, Any]]] = []
    chats: list[dict[str, Any]] = []

    async def broadcast(event: dict[str, Any]) -> None:
        events.append((event["type"], event["payload"]))

    async def notify_schedule_not_sent(**kw: Any) -> int:
        chats.append(kw)
        return 1

    monkeypatch.setattr(app, "broadcast", broadcast, raising=False)
    from agent_team_backend import channels

    monkeypatch.setattr(channels, "get_manager",
                        lambda: SimpleNamespace(notify_schedule_not_sent=notify_schedule_not_sent))
    bridge = object.__new__(scheduler.LiveBridge)
    job = {"id": "j1", "name": "nightly", "owner": {"kind": "user"},
           "action": {"kind": "message", "workspace": "/ws", "pane_id": "p1", "text": "hi"}}
    await bridge.notify_not_sent(job, {"status": "error", "reason": MODEL_QUOTA, "detail": "d",
                                       "model": "Fable", "resets_at": RESET})
    [(kind, notice)] = [e for e in events if e[0] == "scheduler.job_not_sent"]
    assert notice["reason"] == MODEL_QUOTA and notice["model"] == "Fable" and notice["resets_at"] == RESET
    [kw] = chats
    assert kw["model"] == "Fable" and kw["resets_at"] == RESET
