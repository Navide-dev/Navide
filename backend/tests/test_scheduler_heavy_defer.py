"""Heavy scheduled jobs wait while memory is critical, then run in order (plan mac-1129_572d9a, R3).

Only a job marked ``policy.heavy`` and started by the scheduler waits; a run
started by hand and an unmarked job are never held. Nothing is dropped: the
held slot runs once the level drops, deferrals in the order they happened.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from agent_team_backend import resource_limits, resource_monitor as rm
from agent_team_backend.db import Database
from agent_team_backend.scheduler import (
    DEFER_HEAVY_KEY,
    SKIP_DEFERRED_RESOURCE,
    JobInvalid,
    SchedulerService,
)
from agent_team_backend.scheduler_store import SchedulerStore

T0 = 1_800_000_000.0
MINUTE = 60_000


class Clock:
    def __init__(self) -> None:
        self.t = T0

    def __call__(self) -> float:
        return self.t

    def advance_ms(self, ms: int) -> None:
        self.t += ms / 1000


class Bridge:
    def __init__(self) -> None:
        self.delivered: list[dict[str, Any]] = []
        self.counter = 0

    def has_window(self) -> bool:
        return True

    def still_queued(self, msg_key: str | None) -> bool:
        return False

    def message_outcome(self, msg_key: str | None) -> dict[str, Any] | None:
        return None

    async def budget_limited(self, action: dict[str, Any]) -> bool:
        return False

    async def deliver(self, action: dict[str, Any]) -> dict[str, Any]:
        self.delivered.append(action)
        self.counter += 1
        return {"status": "ok", "detail": "delivered", "msg_key": f"k{self.counter}"}


@pytest.fixture
def env(tmp_path: Path, monkeypatch):
    rm._reset_for_tests()

    async def no_broadcast(event: dict[str, Any]) -> None:
        return None

    monkeypatch.setattr(rm, "_broadcast", no_broadcast)
    settings: dict[str, Any] = {}
    monkeypatch.setattr(resource_limits, "_settings_reader", lambda: settings)
    db = Database(tmp_path / "navide.db")
    clock = Clock()
    bridge = Bridge()

    async def fake_sleep(seconds: float) -> None:
        clock.advance_ms(int(seconds * 1000))

    async def notify(jobs: list) -> None:
        return None

    service = SchedulerService(SchedulerStore(db), clock=clock, sleep=fake_sleep, bridge=bridge, notify=notify)
    yield {"service": service, "clock": clock, "bridge": bridge, "settings": settings}
    db.close()
    rm._reset_for_tests()


def job_def(text: str, minutes: int = 2, heavy: bool | None = True) -> dict:
    job: dict[str, Any] = {
        "name": text,
        "schedule": {"kind": "every", "every_ms": minutes * MINUTE},
        "action": {"kind": "message", "workspace": "/ws", "pane_name": "worker", "text": text},
    }
    if heavy is not None:
        job["policy"] = {"heavy": heavy}
    return job


async def create(service: SchedulerService, text: str, **kw) -> dict:
    return (await service.upsert(job_def(text, **kw)))["job"]


async def settle(service: SchedulerService) -> None:
    for task, _manual in list(service._runs.values()):  # noqa: SLF001
        await task


async def runs(service: SchedulerService, job_id: str) -> list[dict]:
    return (await service.runs(job_id, 50))["runs"]


async def state(service: SchedulerService, job_id: str) -> dict:
    return (await service.store.get_job(job_id))["state"]


def texts(bridge: Bridge) -> list[str]:
    return [a["text"] for a in bridge.delivered]


async def test_a_heavy_job_waits_while_critical_without_losing_its_slot(env) -> None:
    service = env["service"]
    job = await create(service, "heavy")
    await rm._set_level(rm.CRITICAL, None)
    env["clock"].advance_ms(2 * MINUTE)
    await service.tick()
    await settle(service)
    assert env["bridge"].delivered == []
    st = await state(service, job["id"])
    assert st["deferred_at"] is not None
    assert st["last_status"] == "skipped" and st["last_skip_reason"] == SKIP_DEFERRED_RESOURCE
    assert st["next_run_at"] == job["state"]["next_run_at"]  # the slot is kept
    assert st["consecutive_errors"] == 0
    # Later ticks while still critical add nothing.
    env["clock"].advance_ms(5 * MINUTE)
    await service.tick()
    rows = await runs(service, job["id"])
    assert [(r["status"], r["reason"]) for r in rows] == [("skipped", SKIP_DEFERRED_RESOURCE)]


async def test_recovery_runs_the_deferred_jobs_once_each_in_deferral_order(env) -> None:
    service = env["service"]
    late = await create(service, "late", minutes=3)  # listed first, deferred second
    early = await create(service, "early", minutes=2)
    await rm._set_level(rm.CRITICAL, None)
    env["clock"].advance_ms(2 * MINUTE)
    await service.tick()
    env["clock"].advance_ms(1 * MINUTE)
    await service.tick()
    assert env["bridge"].delivered == []
    await rm._set_level(rm.WARNING, None)
    await service.tick()
    await service._drain_task  # noqa: SLF001
    assert texts(env["bridge"]) == ["early", "late"]
    for job in (early, late):
        st = await state(service, job["id"])
        assert st["deferred_at"] is None and st["last_status"] == "ok"
        assert st["next_run_at"] > service.now_ms()
        assert [r["status"] for r in await runs(service, job["id"])] == ["ok", "skipped"]


async def test_a_manual_run_is_never_held(env) -> None:
    service = env["service"]
    job = await create(service, "heavy")
    await rm._set_level(rm.CRITICAL, None)
    assert (await service.run_now(job["id"]))["ok"] is True
    await settle(service)
    assert texts(env["bridge"]) == ["heavy"]


async def test_an_unmarked_job_keeps_running_while_critical(env) -> None:
    service = env["service"]
    job = await create(service, "plain", heavy=None)
    assert "heavy" not in job["policy"]
    await rm._set_level(rm.CRITICAL, None)
    env["clock"].advance_ms(2 * MINUTE)
    await service.tick()
    await settle(service)
    assert texts(env["bridge"]) == ["plain"]
    assert (await state(service, job["id"])).get("deferred_at") is None


async def test_the_setting_turns_deferral_off(env) -> None:
    service = env["service"]
    env["settings"][DEFER_HEAVY_KEY] = False
    await create(service, "heavy")
    await rm._set_level(rm.CRITICAL, None)
    env["clock"].advance_ms(2 * MINUTE)
    await service.tick()
    await settle(service)
    assert texts(env["bridge"]) == ["heavy"]


async def test_turning_the_setting_off_while_held_replays_the_job(env) -> None:
    service = env["service"]
    await create(service, "heavy")
    await rm._set_level(rm.CRITICAL, None)
    env["clock"].advance_ms(2 * MINUTE)
    await service.tick()
    assert env["bridge"].delivered == []
    env["settings"][DEFER_HEAVY_KEY] = False
    await service.tick()
    await service._drain_task  # noqa: SLF001
    assert texts(env["bridge"]) == ["heavy"]


async def test_heavy_must_be_a_boolean_and_false_unmarks(env) -> None:
    service = env["service"]
    bad = job_def("x")
    bad["policy"] = {"heavy": "yes"}
    with pytest.raises(JobInvalid):
        await service.upsert(bad)
    job = await create(service, "x")
    assert job["policy"]["heavy"] is True
    again = (await service.upsert({"id": job["id"], "policy": {"heavy": False}}))["job"]
    assert "heavy" not in again["policy"]
