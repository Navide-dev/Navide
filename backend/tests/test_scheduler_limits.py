"""Limits on agent-owned scheduler jobs, under a fake clock. The user's own jobs
are never limited."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging
from agent_team_backend import app as app_module
from agent_team_backend import scheduler as sched_mod
from agent_team_backend.db import Database
from agent_team_backend.mcp_server import server as plan_mcp
from agent_team_backend.mcp_server import wiring as plan_mcp_wiring
from agent_team_backend.scheduler import (
    AGENT_CREATE_BURST,
    AGENT_CREATE_BURST_WINDOW_MS,
    AGENT_ONCE_KEEP_MS,
    RUNAWAY_BACKOFF_MS,
    SchedulerService,
)
from agent_team_backend.scheduler_store import SchedulerStore

T0 = 1_800_000_000.0
MINUTE = 60_000
DAY = 86_400_000


class Clock:
    def __init__(self) -> None:
        self.t = T0

    def __call__(self) -> float:
        return self.t

    def advance_ms(self, ms: int) -> None:
        self.t += ms / 1000


class Bridge:
    def __init__(self) -> None:
        self.delivered: list = []
        self.runaways: list = []
        self.bursts: list = []

    def has_window(self) -> bool:
        return True

    def still_queued(self, msg_key) -> bool:
        return False

    async def budget_limited(self, action) -> bool:
        return False

    async def deliver(self, action) -> dict:
        self.delivered.append(action)
        return {"status": "ok", "msg_key": None}

    async def notify_create_burst(self, owner, count) -> None:
        self.bursts.append((owner.get("pane_id"), count))

    async def notify_runaway(self, job, used) -> None:
        self.runaways.append((job["id"], used))


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    agent_messaging._reset_for_test()
    db = Database(tmp_path / "navide.db")

    async def fake_broadcast(event: dict, *, exclude=None) -> None:
        pass

    monkeypatch.setattr(app_module, "broadcast", fake_broadcast)
    clock = Clock()
    bridge = Bridge()
    service = SchedulerService(SchedulerStore(db), clock=clock, bridge=bridge)
    monkeypatch.setattr(sched_mod, "_service", service)
    ws = str(tmp_path / "proj")
    yield SimpleNamespace(service=service, clock=clock, bridge=bridge, ws=ws, db=db)
    for task, _manual in list(service._runs.values()):  # noqa: SLF001
        task.cancel()
    db.close()
    agent_messaging._reset_for_test()


def agent(env, pane_id: str) -> dict[str, Any]:
    if agent_messaging.get(pane_id) is None:
        agent_messaging.register(pane_id, pane_id, env.ws, "claude")
    return {"kind": "pane", "pane_id": pane_id, "pane_name": pane_id, "workspace": env.ws}


def job(env, **extra: Any) -> dict[str, Any]:
    return {
        "name": "j",
        "schedule": {"kind": "every", "every_ms": 10 * MINUTE},
        "action": {"kind": "message", "workspace": env.ws, "pane_name": "p", "text": "go"},
        **extra,
    }


async def settle(env) -> None:
    for task, _manual in list(env.service._runs.values()):  # noqa: SLF001
        await task


async def test_an_agent_may_keep_more_than_ten_jobs_enabled(env) -> None:
    me = agent(env, "a")
    for _ in range(15):
        assert (await env.service.upsert(job(env), me))["ok"] is True
    parked = (await env.service.upsert(job(env, enabled=False), me))["job"]
    assert await env.service.set_enabled(parked["id"], True, me) == {"ok": True}
    assert (await env.service.list())["limits"]["agent_enabled"] == 16
    assert env.bridge.bursts == []


async def test_a_creation_burst_is_saved_and_reported_once(env) -> None:
    me = agent(env, "a")
    for _ in range(AGENT_CREATE_BURST):
        assert (await env.service.upsert(job(env), me))["ok"] is True
    assert env.bridge.bursts == []
    # One past the threshold: still saved, and the creator is told once.
    for _ in range(5):
        assert (await env.service.upsert(job(env), me))["ok"] is True
    assert env.bridge.bursts == [("a", AGENT_CREATE_BURST + 1)]
    bursts = (await env.service.list())["limits"]["agent_create_bursts"]
    assert [(b["owner"]["pane_id"], b["count"]) for b in bursts] == [("a", AGENT_CREATE_BURST + 1)]
    # Another agent's creations are its own count.
    assert (await env.service.upsert(job(env), agent(env, "b")))["ok"] is True
    assert len(env.bridge.bursts) == 1
    # A new burst after the window is reported again.
    env.clock.advance_ms(AGENT_CREATE_BURST_WINDOW_MS)
    for _ in range(AGENT_CREATE_BURST + 1):
        await env.service.upsert(job(env, enabled=False), me)
    assert len(env.bridge.bursts) == 2


async def test_steady_creation_and_edits_never_count_as_a_burst(env) -> None:
    me = agent(env, "a")
    first = (await env.service.upsert(job(env), me))["job"]
    for n in range(60):
        await env.service.upsert({"id": first["id"], "name": f"edit {n}"}, me)
    for _ in range(40):
        env.clock.advance_ms(MINUTE)
        assert (await env.service.upsert(job(env, enabled=False), me))["ok"] is True
    # The user's own creations are never counted.
    for _ in range(30):
        await env.service.upsert(job(env))
    assert env.bridge.bursts == []
    assert (await env.service.list())["limits"]["agent_create_bursts"] == []


async def test_a_delete_and_recreate_loop_is_a_burst_and_each_job_is_still_watched(env) -> None:
    """Deleting a job does not reset the creation count, and a re-created job
    gets no fresh runaway allowance of its own beyond the per-job bound."""
    me = agent(env, "a")
    current = None
    for _ in range(AGENT_CREATE_BURST + 1):
        if current is not None:
            assert (await env.service.remove(current, me))["ok"] is True
        current = (await env.service.upsert(job(env), me))["job"]["id"]
    assert env.bridge.bursts == [("a", AGENT_CREATE_BURST + 1)]
    assert len((await env.service.list())["jobs"]) == 1
    # The last re-created job is held on its own once it starts in a loop.
    for _ in range(10):
        assert (await env.service.run_now(current, me))["ok"] is True
        await settle(env)
    assert (await env.service.run_now(current, me))["limit"] == "runaway"
    assert env.bridge.runaways == [(current, 10)]


async def test_agents_may_keep_more_than_a_hundred_jobs_enabled(env) -> None:
    # Ten agents, ten jobs each, then more: no machine-wide cap on enabled jobs.
    for n in range(10):
        me = agent(env, f"p{n}")
        for _ in range(10):
            assert (await env.service.upsert(job(env), me))["ok"] is True
    late = agent(env, "late")
    assert (await env.service.upsert(job(env), late))["ok"] is True
    parked = (await env.service.upsert(job(env, enabled=False), late))["job"]
    assert await env.service.set_enabled(parked["id"], True, late) == {"ok": True}
    listed = await env.service.list()
    assert listed["limits"]["agent_enabled"] == 102
    assert "agent_enabled_total" not in listed["limits"]
    # Every one of them still fires on schedule.
    env.clock.advance_ms(10 * MINUTE)
    await env.service.tick()
    await settle(env)
    assert len(env.bridge.delivered) == 102
    assert env.bridge.bursts == []


async def test_agent_interval_and_daily_cap_bounds(env) -> None:
    me = agent(env, "a")
    # One minute by default: 60 s is saved, 59 s is refused.
    assert (await env.service.upsert(job(env, schedule={"kind": "every", "every_ms": MINUTE}), me))["ok"] is True
    with pytest.raises(sched_mod.JobInvalid):
        await env.service.upsert(job(env, schedule={"kind": "every", "every_ms": MINUTE - 1_000}), me)
    # The user raises the agents' shortest interval: it applies at once.
    await env.service.set_settings({"agent_min_every_ms": 5 * MINUTE})
    too_fast = await env.service.upsert(
        job(env, schedule={"kind": "every", "every_ms": 5 * MINUTE - 1}), me
    )
    assert too_fast["code"] == "SCHEDULER_LIMIT" and too_fast["limit"] == "min_every_ms"
    assert (too_fast["max"], too_fast["used"]) == (300_000, 299_999)
    ok = await env.service.upsert(job(env, schedule={"kind": "every", "every_ms": 5 * MINUTE}), me)
    assert ok["ok"] is True
    # The same bound applies to an update.
    faster = await env.service.upsert(
        {"id": ok["job"]["id"], "schedule": {"kind": "every", "every_ms": MINUTE}}, me
    )
    assert faster["limit"] == "min_every_ms"
    # The user's own jobs do not follow the agents' setting.
    assert (await env.service.upsert(job(env, schedule={"kind": "every", "every_ms": MINUTE})))["ok"] is True
    # No per-job daily cap for agents by default.
    assert (await env.service.upsert(job(env, policy={"max_runs_per_day": 1440}), me))["ok"] is True


async def test_users_jobs_have_no_limits(env) -> None:
    fast = job(env, schedule={"kind": "every", "every_ms": MINUTE}, policy={"max_runs_per_day": 1440})
    for _ in range(11):
        assert (await env.service.upsert(fast))["ok"] is True
    user_job = (await env.service.list())["jobs"][0]
    assert "expires_at" not in user_job["owner"]
    assert await env.service.run_now(user_job["id"]) == {"ok": True, "enqueued": True}
    await settle(env)
    env.clock.advance_ms(MINUTE)
    await env.service.tick()
    await settle(env)
    runs = (await env.service.runs(user_job["id"]))["runs"]
    assert [r["status"] for r in runs] == ["ok", "ok"]


async def test_agent_jobs_have_no_daily_total(env) -> None:
    """The old 300-a-day total across agent jobs is gone: past it, every
    agent job keeps firing on schedule and run_now keeps working."""
    jobs = [
        (await env.service.upsert(job(env, schedule={"kind": "every", "every_ms": 5 * MINUTE}), agent(env, p)))["job"]
        for p in ("a", "b")
    ]
    for _ in range(160):
        env.clock.advance_ms(5 * MINUTE)
        await env.service.tick()
        await settle(env)
    for mine in jobs:
        statuses = {r["status"] for r in (await env.service.runs(mine["id"], 200))["runs"]}
        assert statuses == {"ok"}
    assert len(env.bridge.delivered) == 320
    assert await env.service.run_now(jobs[0]["id"], agent(env, "a")) == {"ok": True, "enqueued": True}
    await settle(env)
    assert "agent_runs_per_day" not in (await env.service.list())["limits"]


async def test_a_runaway_job_is_held_alone_and_its_owner_told(env) -> None:
    me = agent(env, "a")
    loop = (await env.service.upsert(job(env), me))["job"]
    calm = (await env.service.upsert(job(env), agent(env, "b")))["job"]
    user_job = (await env.service.upsert(job(env)))["job"]
    # An agent calling run_now on its own job in a loop: ten starts in the
    # window are allowed, the next one holds the job.
    for _ in range(10):
        assert await env.service.run_now(loop["id"], me) == {"ok": True, "enqueued": True}
        await settle(env)
    held = await env.service.run_now(loop["id"], me)
    assert (held["code"], held["limit"], held["used"]) == ("SCHEDULER_LIMIT", "runaway", 10)
    assert env.bridge.runaways == [(loop["id"], 10)]
    state = (await env.service.store.get_job(loop["id"]))["state"]
    assert state["last_skip_reason"] == "runaway"
    assert state["backoff_until"] == env.service.now_ms() + RUNAWAY_BACKOFF_MS
    assert (await env.service.runs(loop["id"]))["runs"][0]["reason"] == "runaway"
    # Held: the agent's next run_now is refused without counting again.
    assert (await env.service.run_now(loop["id"], me))["limit"] == "runaway"
    assert env.bridge.runaways == [(loop["id"], 10)]
    # Every other job keeps running, on schedule and by hand.
    assert await env.service.run_now(calm["id"], agent(env, "b")) == {"ok": True, "enqueued": True}
    await settle(env)
    env.clock.advance_ms(10 * MINUTE)
    before = len(env.bridge.delivered)
    await env.service.tick()
    await settle(env)
    fired = env.bridge.delivered[before:]
    assert len(fired) == 2  # calm and the user's job; the runaway waits
    assert [r["status"] for r in (await env.service.runs(user_job["id"]))["runs"]] == ["ok"]
    # The hold ends by itself and the job runs on schedule again.
    env.clock.advance_ms(RUNAWAY_BACKOFF_MS)
    await env.service.tick()
    await settle(env)
    assert (await env.service.runs(loop["id"]))["runs"][0]["status"] == "ok"


async def test_scheduled_slots_never_count_as_a_runaway(env) -> None:
    fast = (await env.service.upsert(job(env, schedule={"kind": "every", "every_ms": MINUTE})))["job"]
    for _ in range(40):
        env.clock.advance_ms(MINUTE)
        await env.service.tick()
        await settle(env)
    assert {r["status"] for r in (await env.service.runs(fast["id"], 200))["runs"]} == {"ok"}
    assert env.bridge.runaways == []


async def test_an_agent_job_every_minute_for_two_hours_is_never_a_runaway(env) -> None:
    me = agent(env, "a")
    fast = (await env.service.upsert(job(env, schedule={"kind": "every", "every_ms": MINUTE}), me))["job"]
    for _ in range(120):
        env.clock.advance_ms(MINUTE)
        await env.service.tick()
        await settle(env)
    runs = (await env.service.runs(fast["id"], 200))["runs"]
    assert len(runs) == 120 and {r["status"] for r in runs} == {"ok"}
    assert env.bridge.runaways == []


async def test_the_longest_interval_follows_the_setting(env) -> None:
    me = agent(env, "a")
    # 366 days by default, for anyone's job; one more day is refused.
    assert (await env.service.upsert(job(env, schedule={"kind": "every", "every_ms": 366 * DAY}), me))["ok"] is True
    for actor in (me, None):
        with pytest.raises(sched_mod.JobInvalid, match=str(366 * DAY)):
            args = (job(env, schedule={"kind": "every", "every_ms": 367 * DAY}),)
            await (env.service.upsert(*args, actor) if actor else env.service.upsert(*args))
    # A lower setting applies at once; a job saved before keeps its interval.
    kept = (await env.service.upsert(job(env, schedule={"kind": "every", "every_ms": 30 * DAY})))["job"]
    await env.service.set_settings({"max_every_ms": 7 * DAY})
    with pytest.raises(sched_mod.JobInvalid):
        await env.service.upsert(job(env, schedule={"kind": "every", "every_ms": 8 * DAY}))
    assert (await env.service.upsert({"id": kept["id"], "name": "renamed"}))["ok"] is True
    # Off: no longest interval at all.
    await env.service.set_settings({"max_every_ms": None})
    assert (await env.service.list())["limits"]["max_every_ms"] is None
    far = job(env, schedule={"kind": "every", "every_ms": 3650 * DAY})
    assert (await env.service.upsert(far, me))["ok"] is True


async def test_the_user_may_run_a_held_job(env) -> None:
    me = agent(env, "a")
    loop = (await env.service.upsert(job(env), me))["job"]
    for _ in range(11):
        await env.service.run_now(loop["id"], me)
        await settle(env)
    assert (await env.service.store.get_job(loop["id"]))["state"]["last_skip_reason"] == "runaway"
    assert await env.service.run_now(loop["id"]) == {"ok": True, "enqueued": True}
    await settle(env)


async def test_agent_jobs_no_longer_expire_by_age(env) -> None:
    me = agent(env, "a")
    mine = (await env.service.upsert(job(env, schedule={"kind": "daily", "at": "03:00", "tz": "UTC"}), me))["job"]
    assert "expires_at" not in mine["owner"]
    for _ in range(10):
        env.clock.advance_ms(DAY)
        await env.service.tick()
        await settle(env)
    stored = await env.service.store.get_job(mine["id"])
    assert stored["enabled"] is True
    assert [r["status"] for r in (await env.service.runs(mine["id"]))["runs"]] == ["ok"] * 10


def _iso(env, ms_from_now: int) -> str:
    return sched_mod.until_iso(env.service.now_ms() + ms_from_now)


async def test_a_job_ends_at_its_until_and_is_kept(env) -> None:
    me = agent(env, "a")
    answer = await env.service.upsert(
        job(env, schedule={"kind": "every", "every_ms": 10 * MINUTE, "until": _iso(env, 35 * MINUTE)}), me
    )
    assert "advisory" not in answer
    mine = answer["job"]
    until = mine["schedule"]["until_ms"]
    assert until == (int(env.service.now_ms() / 1000) + 35 * 60) * 1000
    assert mine["schedule"]["until"] == sched_mod.until_iso(until)
    listed = next(j for j in (await env.service.list())["jobs"] if j["id"] == mine["id"])
    assert listed["schedule"]["until_ms"] == until and "until" in listed["schedule"]
    for _ in range(4):
        env.clock.advance_ms(10 * MINUTE)
        await env.service.tick()
        await settle(env)
    stored = await env.service.store.get_job(mine["id"])
    assert stored["enabled"] is False
    assert (stored["state"]["last_skip_reason"], stored["state"]["disabled_reason"]) == ("ended", "ended")
    runs = (await env.service.runs(mine["id"]))["runs"]
    assert [r["status"] for r in reversed(runs)] == ["ok", "ok", "ok", "skipped"]
    assert runs[0]["reason"] == "ended"
    # Kept, and not re-enabled while its end is past; clearing the end allows it.
    refused = await env.service.set_enabled(mine["id"], True, me)
    assert refused["ok"] is False and "until" in refused["error"]
    cleared = await env.service.upsert({"id": mine["id"], "schedule": {"kind": "every", "every_ms": 10 * MINUTE, "until": None}, "enabled": True}, me)
    assert cleared["ok"] is True and "until_ms" not in cleared["job"]["schedule"]
    assert cleared["job"]["enabled"] is True and cleared["job"]["state"]["disabled_reason"] is None


async def test_until_parsing_and_keeping(env) -> None:
    me = agent(env, "a")
    daily = {"kind": "daily", "at": "09:00", "tz": "Asia/Taipei"}
    # A bare date is the end of that day in the job's tz.
    saved = (await env.service.upsert(job(env, schedule={**daily, "until": "2027-02-01"}), me))["job"]
    from datetime import datetime
    from zoneinfo import ZoneInfo
    end = datetime(2027, 2, 1, 23, 59, 59, 999000, tzinfo=ZoneInfo("Asia/Taipei"))
    assert saved["schedule"]["until_ms"] == int(end.timestamp() * 1000)
    # Changing the time keeps the end; null clears it.
    moved = (await env.service.upsert({"id": saved["id"], "schedule": {**daily, "at": "10:00"}}, me))["job"]
    assert moved["schedule"]["until_ms"] == saved["schedule"]["until_ms"]
    for bad in ("yesterday", "2020-01-01", 3.5):
        with pytest.raises(sched_mod.JobInvalid):
            await env.service.upsert(job(env, schedule={**daily, "until": bad}), me)
    with pytest.raises(sched_mod.JobInvalid):
        await env.service.upsert(job(env, schedule={"kind": "once", "in_ms": MINUTE, "until": "2027-01-01"}), me)


async def test_a_repeating_agent_job_without_an_end_is_saved_with_an_advisory(env) -> None:
    me = agent(env, "a")
    answer = await env.service.upsert(job(env), me)
    assert answer["ok"] is True and answer["advisory"] == sched_mod.UNTIL_ADVISORY
    assert (await env.service.store.get_job(answer["job"]["id"]))["enabled"] is True
    # Not for a once job, nor for the user's own job.
    assert "advisory" not in await env.service.upsert(job(env, schedule={"kind": "once", "in_ms": MINUTE}), me)
    assert "advisory" not in await env.service.upsert(job(env))


async def test_v5_database_drops_the_auto_expiry_and_keeps_every_job_running(tmp_path: Path) -> None:
    from agent_team_backend.scheduler_store import (
        _add_owners, _create_scheduler_schema, _create_usage, _drop_daily_totals, _drop_default_run_caps,
    )

    db = Database(tmp_path / "navide.db")
    steps = (_create_scheduler_schema, _add_owners, _create_usage, _drop_default_run_caps, _drop_daily_totals)
    for version, step in enumerate(steps, 1):
        db.migrate("scheduler", version, step)
    owner = {"kind": "pane", "pane_id": "a", "pane_name": "a", "workspace": "/w"}
    rows = (
        ("soon", 1, {**owner, "expires_at": int(T0 * 1000) + MINUTE}),  # would expire in a minute
        ("kept", 1, {**owner, "expires_at": None}),  # the user pressed keep
        ("user", 1, {"kind": "user"}),
    )
    with db.transaction() as cur:
        for job_id, enabled, who in rows:
            cur.execute(
                "INSERT INTO scheduler_jobs (id, name, enabled, created_at, updated_at, schedule, action,"
                " policy, state, owner) VALUES (?, 'j', ?, 0, 0, ?, ?, '{}', ?, ?)",
                (job_id, enabled, '{"kind":"every","every_ms":600000,"anchor_ms":0}',
                 '{"kind":"message","workspace":"/w","pane_name":"p","text":"go"}',
                 '{"next_run_at":%d}' % (int(T0 * 1000) + 10 * MINUTE), json.dumps(who)),
            )
    service = SchedulerService(SchedulerStore(db), clock=Clock(), bridge=Bridge())
    assert db.schema_version("scheduler") == 8
    for job_id, _enabled, who in rows:
        stored = await service.store.get_job(job_id)
        assert stored["enabled"] is True and "expires_at" not in stored["owner"], job_id
        assert stored["owner"] == {k: v for k, v in who.items() if k != "expires_at"}
    service.clock.advance_ms(30 * DAY)
    await service.tick()
    for job_id, _enabled, _who in rows:
        assert (await service.store.get_job(job_id))["enabled"] is True, job_id
    db.close()


async def test_once_jobs_do_not_expire_and_agents_are_deleted_after_thirty_days(env) -> None:
    once = {"kind": "once", "in_ms": MINUTE}
    mine = (await env.service.upsert(job(env, schedule=once), agent(env, "a")))["job"]
    theirs = (await env.service.upsert(job(env, schedule=once)))["job"]
    env.clock.advance_ms(MINUTE)
    await env.service.tick()
    await settle(env)
    assert (await env.service.store.get_job(mine["id"]))["enabled"] is False
    env.clock.advance_ms(AGENT_ONCE_KEEP_MS - 1)
    await env.service.tick()
    assert await env.service.store.get_job(mine["id"]) is not None
    env.clock.advance_ms(1)
    await env.service.tick()
    assert await env.service.store.get_job(mine["id"]) is None
    assert await env.service.store.get_job(theirs["id"]) is not None


def _pane_ctx(pane_id: str) -> Any:
    params = {"pane": pane_id, "t": plan_mcp_wiring.caller_token(pane_id)}
    return SimpleNamespace(
        request_context=SimpleNamespace(request=SimpleNamespace(query_params=params))
    )


async def test_mcp_limit_answer_and_list_limits(env) -> None:
    agent(env, "a")
    await env.service.set_settings({"agent_min_every_ms": 5 * MINUTE})
    raw = job(env, schedule={"kind": "every", "every_ms": MINUTE})
    refused = await plan_mcp.scheduler_upsert(raw, _pane_ctx("a"))
    assert set(refused) == {"ok", "code", "limit", "max", "used", "error"}
    assert refused["code"] == "SCHEDULER_LIMIT" and (await env.service.list())["jobs"] == []
    await plan_mcp.scheduler_upsert(job(env), _pane_ctx("a"))
    limits = (await plan_mcp.scheduler_list(_pane_ctx("a")))["limits"]
    assert limits == {
        "max_runs_per_day": None,
        "agent_enabled": 1,
        "agent_min_every_ms": 5 * MINUTE, "agent_max_runs_per_day": None,
        "max_every_ms": 366 * DAY,
        "agent_once_keep_ms": AGENT_ONCE_KEEP_MS,
        "agent_create_burst": 20, "agent_create_burst_window_ms": 600_000, "agent_create_bursts": [],
        "yours_enabled": 1,
    }


async def test_v4_database_drops_the_daily_total_setting_and_keeps_the_data(tmp_path: Path) -> None:
    from agent_team_backend.scheduler_store import (
        SETTINGS_KEY, _add_owners, _create_scheduler_schema, _create_usage, _drop_default_run_caps,
    )

    db = Database(tmp_path / "navide.db")
    for version, step in enumerate((_create_scheduler_schema, _add_owners, _create_usage, _drop_default_run_caps), 1):
        db.migrate("scheduler", version, step)
    # Saved once from Settings: the old defaults ride along with a real choice.
    db.kv_set(SETTINGS_KEY, {"max_runs_per_day": 24, "agent_max_runs_per_day": 50, "agent_runs_per_day": 300}, now=0)
    job_row = (
        "INSERT INTO scheduler_jobs (id, name, enabled, created_at, updated_at, schedule, action, policy, state)"
        " VALUES ('kept', 'j', 1, 0, 0, ?, '{}', '{\"catch_up\":\"once\",\"max_runs_per_day\":5}', '{}')"
    )
    with db.transaction() as cur:
        cur.execute(job_row, ('{"kind":"every","every_ms":600000}',))
        cur.execute("INSERT INTO scheduler_usage (day, runs) VALUES ('2026-12-03', 300)")
    SchedulerStore(db)
    assert db.schema_version("scheduler") >= 5
    with db.transaction() as cur:
        # The old table and its rows stay; nothing reads or writes them any more.
        assert [tuple(r) for r in cur.execute("SELECT day, runs FROM scheduler_usage")] == [("2026-12-03", 300)]
    service = SchedulerService(SchedulerStore(db), clock=Clock(), bridge=Bridge())
    assert await service.settings() == {
        "max_runs_per_day": None, "agent_max_runs_per_day": 50,
        "agent_min_every_ms": MINUTE, "max_every_ms": 366 * DAY,
    }
    kept = await service.store.get_job("kept")
    assert kept["enabled"] is True and kept["policy"] == {"catch_up": "once", "max_runs_per_day": 5}
    assert kept["schedule"] == {"kind": "every", "every_ms": 600000}
    db.close()


# ── the run counts are the user's settings ───────────────────────────────


async def scheduled_runs(env, job_id: str, slots: int) -> list[tuple[str, str | None]]:
    for _ in range(slots):
        env.clock.advance_ms(MINUTE)
        await env.service.tick()
        await settle(env)
    runs = (await env.service.runs(job_id))["runs"]
    return [(r["status"], r.get("reason")) for r in reversed(runs)]


async def test_settings_default_to_no_cap_and_validate(env) -> None:
    defaults = {"agent_min_every_ms": MINUTE, "max_every_ms": 366 * DAY}
    assert await env.service.settings() == {"max_runs_per_day": None, "agent_max_runs_per_day": None, **defaults}
    changed = await env.service.set_settings({"max_runs_per_day": 100, "agent_max_runs_per_day": 50})
    assert changed["settings"] == {"max_runs_per_day": 100, "agent_max_runs_per_day": 50, **defaults}
    bads = (
        {"max_runs_per_day": 0}, {"agent_max_runs_per_day": 1441}, {"max_runs_per_day": "x"}, [],
        {"agent_min_every_ms": MINUTE - 1}, {"agent_min_every_ms": None}, {"max_every_ms": MINUTE - 1},
    )
    for bad in bads:
        with pytest.raises(sched_mod.JobInvalid):
            await env.service.set_settings(bad)
    # The old daily total is no setting any more; naming it changes nothing.
    assert (await env.service.set_settings({"agent_runs_per_day": 5}))["settings"] == changed["settings"]
    # Persisted: a fresh service over the same database reads them back.
    fresh = SchedulerService(SchedulerStore(env.db), clock=env.clock, bridge=env.bridge)
    assert (await fresh.settings())["agent_max_runs_per_day"] == 50
    limits = (await env.service.list())["limits"]
    assert (limits["max_runs_per_day"], limits["agent_max_runs_per_day"]) == (100, 50)


async def test_a_job_without_its_own_cap_follows_the_setting(env) -> None:
    fast = job(env, schedule={"kind": "every", "every_ms": MINUTE})
    saved = (await env.service.upsert(fast))["job"]
    assert "max_runs_per_day" not in saved["policy"]
    await env.service.set_settings({"max_runs_per_day": 2})
    statuses = await scheduled_runs(env, saved["id"], 3)
    assert [s for s, _ in statuses] == ["ok", "ok", "skipped"]
    assert statuses[2][1] == "budget"
    # No cap at all: the job keeps running.
    await env.service.set_settings({"max_runs_per_day": None})
    statuses = await scheduled_runs(env, saved["id"], 2)
    assert [s for s, _ in statuses[-2:]] == ["ok", "ok"]


async def test_agent_caps_follow_the_settings_and_may_be_off(env) -> None:
    me = agent(env, "a")
    await env.service.set_settings({"agent_max_runs_per_day": 10})
    greedy = await env.service.upsert(job(env, policy={"max_runs_per_day": 11}), me)
    assert (greedy["limit"], greedy["max"], greedy["used"]) == ("max_runs_per_day", 10, 11)
    await env.service.set_settings({"agent_max_runs_per_day": None})
    assert (await env.service.upsert(job(env, policy={"max_runs_per_day": 1440}), me))["ok"] is True


async def test_an_agent_job_following_the_setting_still_meets_the_agent_cap(env) -> None:
    me = agent(env, "a")
    mine = (await env.service.upsert(job(env, schedule={"kind": "every", "every_ms": 5 * MINUTE}), me))["job"]
    await env.service.set_settings({"max_runs_per_day": None, "agent_max_runs_per_day": 1})
    statuses = await scheduled_runs(env, mine["id"], 10)
    assert [s for s, _ in statuses] == ["ok", "skipped"]


async def test_v3_database_drops_the_old_default_cap(tmp_path: Path) -> None:
    from agent_team_backend.scheduler_store import _add_owners, _create_scheduler_schema, _create_usage

    db = Database(tmp_path / "navide.db")
    db.migrate("scheduler", 1, _create_scheduler_schema)
    db.migrate("scheduler", 2, _add_owners)
    db.migrate("scheduler", 3, _create_usage)
    with db.transaction() as cur:
        for job_id, policy in (("a", '{"catch_up":"once","max_runs_per_day":24,"timeout_s":1800}'),
                               ("b", '{"catch_up":"once","max_runs_per_day":5,"timeout_s":1800}')):
            cur.execute(
                "INSERT INTO scheduler_jobs (id, name, enabled, created_at, updated_at, schedule, action,"
                " policy, state) VALUES (?, 'j', 1, 0, 0, '{}', '{}', ?, '{}')",
                (job_id, policy),
            )
    store = SchedulerStore(db)
    assert db.schema_version("scheduler") >= 4
    assert (await store.get_job("a"))["policy"] == {"catch_up": "once", "timeout_s": 1800}
    assert (await store.get_job("b"))["policy"]["max_runs_per_day"] == 5
    db.close()


async def test_the_user_may_lift_a_runaway_hold_from_its_chat_notice(env) -> None:
    me = agent(env, "a")
    loop = (await env.service.upsert(job(env), me))["job"]
    assert await env.service.release_hold(loop["id"]) == {"ok": True, "released": False}
    for _ in range(11):
        await env.service.run_now(loop["id"], me)
        await settle(env)
    assert (await env.service.store.get_job(loop["id"]))["state"]["last_skip_reason"] == "runaway"
    assert (await env.service.release_hold(loop["id"], agent(env, "b")))["ok"] is False
    assert await env.service.release_hold(loop["id"]) == {"ok": True, "released": True}
    assert (await env.service.store.get_job(loop["id"]))["state"]["backoff_until"] is None
    # It runs on its schedule again now, not after the hold.
    env.clock.advance_ms(10 * MINUTE)
    await env.service.tick()
    await settle(env)
    assert (await env.service.runs(loop["id"]))["runs"][0]["status"] == "ok"
