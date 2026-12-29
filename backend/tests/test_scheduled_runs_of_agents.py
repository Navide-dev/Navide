"""A schedule that starts a pipeline: whose doing is the run? The user's when
the user was the last to save the job, or told or let an agent save it; else an
agent's, and then no pane of it opens on an API key agents may not use."""

from __future__ import annotations

import json
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging, app, change_gate, guard_off, user_commands
from agent_team_backend import scheduler as sched_mod
from agent_team_backend.mcp_server import server as mcp
from agent_team_backend.scheduler import LiveBridge
from tests.test_agent_opens_on_paid_account import world  # noqa: F401 — pytest fixture
from tests.test_automatic_switch_and_api_keys import accounts  # noqa: F401 — pytest fixture
from tests.test_scheduler_pipeline_start import PipelineBridge
from tests.test_scheduler_service import MINUTE, settle
from tests.test_scheduler_user_instruction import TG, env, pane  # noqa: F401 — pytest fixture


@pytest.fixture
def sched(env, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:  # noqa: F811
    bridge, clock = PipelineBridge(), SimpleNamespace(now=1_800_000_000.0)
    monkeypatch.setattr(env.service, "bridge", bridge)
    monkeypatch.setattr(env.service, "clock", lambda: clock.now)
    job = {"name": "nightly", "schedule": {"kind": "every", "every_ms": 10 * MINUTE},
           "action": {"kind": "pipeline_start", "workspace": env.ws, "pipeline_name": "Nightly", "task": "t"}}

    async def next_run_is_an_agents() -> bool:
        bridge.started.clear()
        clock.now += 10 * 60
        await env.service.tick()
        await settle(env.service)
        (action,) = bridge.started
        return sched_mod.BY_AGENT_KEY in action

    return SimpleNamespace(service=env.service, job=job, bridge=bridge, next_run_is_an_agents=next_run_is_an_agents)


async def test_it_goes_by_who_saved_the_job_last(sched) -> None:
    made = (await mcp.scheduler_upsert(sched.job, pane("lead-1")))["job"]
    assert await sched.next_run_is_an_agents() is True

    # The user opens it and presses Save, with nothing changed.
    shown = next(j for j in (await sched.service.list())["jobs"] if j["id"] == made["id"])
    await sched.service.upsert({k: shown[k] for k in ("id", "name", "enabled", "schedule", "action", "policy")})
    assert await sched.next_run_is_an_agents() is False

    # Its agent edits it again, on its own.
    out = await mcp.scheduler_upsert({"id": made["id"], "name": "renamed"}, pane("lead-1"))
    assert out["ok"], out
    assert await sched.next_run_is_an_agents() is True


async def test_a_job_the_user_told_an_agent_to_make_or_change_is_the_users(sched) -> None:
    rid = user_commands.issue("lead-1", "telegram", "每十分鐘跑一次", TG)
    made = (await mcp.scheduler_upsert(sched.job, pane("lead-1"), user_instruction=rid))["job"]
    assert made["updated_by"]["for_user"] is True and "for_user" not in made["owner"]
    assert await sched.next_run_is_an_agents() is False

    await mcp.scheduler_upsert({"id": made["id"], "name": "b"}, pane("lead-1"), user_instruction="made-up")
    assert await sched.next_run_is_an_agents() is True
    await mcp.scheduler_upsert({"id": made["id"], "name": "c"}, pane("lead-1"), user_instruction=rid)
    assert await sched.next_run_is_an_agents() is False


@pytest.mark.parametrize("change", [{"outlasted": True}, {"workspace": "/somewhere/else"}], ids=["other words since", "another project"])
async def test_an_instruction_that_does_not_carry_the_change_does_not_make_it_the_users(
    change: dict[str, Any], sched, monkeypatch: pytest.MonkeyPatch,
) -> None:
    rid = user_commands.issue("lead-1", "telegram", "每十分鐘跑一次", TG)
    verify = user_commands.verify
    monkeypatch.setattr(user_commands, "verify", lambda *args, **kw: replace(verify(*args, **kw), **change))
    assert (await mcp.scheduler_upsert(sched.job, pane("lead-1"), user_instruction=rid))["ok"]
    assert await sched.next_run_is_an_agents() is True


@pytest.mark.parametrize("guard", ["on", "off"])
async def test_an_agents_change_of_the_users_job_is_the_users_only_if_they_were_asked(
    guard: str, sched, monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def is_off() -> bool:
        return guard == "off"

    monkeypatch.setattr(guard_off, "is_off", is_off)
    job = (await sched.service.upsert(sched.job))["job"]
    out = await mcp.scheduler_upsert({"id": job["id"], "name": "renamed"}, pane("lead-1"))
    if guard == "on":
        assert out["status"] == "pending_confirmation"
        await change_gate.decide(out["request_id"], True)
    saved = next(j for j in (await sched.service.list())["jobs"] if j["id"] == job["id"])
    # Off, it is carried out all the same: only nobody agreed to what it spends.
    assert saved["name"] == "renamed" and saved["updated_by"]["for_user"] is True
    assert await sched.next_run_is_an_agents() is (guard == "off")


@pytest.mark.parametrize("guard", ["on", "off"])
@pytest.mark.parametrize("older", [True, False], ids=["other words since", "their latest words"])
async def test_an_instruction_makes_a_change_of_the_users_job_theirs_only_while_it_is_their_latest(
    older: bool, guard: str, sched, monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def is_off() -> bool:
        return guard == "off"

    monkeypatch.setattr(guard_off, "is_off", is_off)
    rid = user_commands.issue("lead-1", "telegram", "改名", TG)
    verify = user_commands.verify
    monkeypatch.setattr(user_commands, "verify", lambda *args, **kw: replace(verify(*args, **kw), outlasted=older))
    job = (await sched.service.upsert(sched.job))["job"]
    assert (await mcp.scheduler_upsert({"id": job["id"], "name": "renamed"}, pane("lead-1"), user_instruction=rid))["ok"]
    assert await sched.next_run_is_an_agents() is older


async def test_what_the_user_said_in_one_project_does_not_make_a_change_in_another_theirs(
    sched, tmp_path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def is_off() -> bool:
        return True

    monkeypatch.setattr(guard_off, "is_off", is_off)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    job = (await sched.service.upsert({**sched.job, "action": {**sched.job["action"], "workspace": str(elsewhere)}}))["job"]
    rid = user_commands.issue("lead-1", "telegram", "停用", TG)
    out = await mcp.scheduler_set_enabled(job["id"], False, pane("lead-1"), user_instruction=rid)
    saved = next(j for j in (await sched.service.list())["jobs"] if j["id"] == job["id"])
    assert out["ok"] and saved["enabled"] is False and sched_mod.saved_by_agent(saved)


async def test_running_it_now_goes_by_who_runs_it(sched) -> None:
    job = (await mcp.scheduler_upsert(sched.job, pane("lead-1")))["job"]
    await sched.service.run_now(job["id"])  # the button
    await settle(sched.service)
    await mcp.scheduler_run_now(job["id"], pane("lead-1"))
    await settle(sched.service)
    assert [sched_mod.BY_AGENT_KEY in action for action in sched.bridge.started] == [False, True]
    # Whoever changed the pipeline since, the press starts it.
    assert not any(sched_mod.SAVED_AT_KEY in action for action in sched.bridge.started)
    saved = (await sched.service.upsert({"id": job["id"], "name": "mine"}))["job"]
    await sched.next_run_is_an_agents()
    assert sched.bridge.started[0][sched_mod.SAVED_AT_KEY] == saved["updated_at"]
    # Navide pausing it and putting it back is nobody's look at it.
    await sched.service.store.set_enabled(job["id"], True, saved["state"], saved["updated_at"] + 9_000)
    await sched.service.set_enabled(job["id"], True, keep_author=True)
    await sched.next_run_is_an_agents()
    assert sched.bridge.started[0][sched_mod.SAVED_AT_KEY] == saved["updated_at"]


async def test_a_change_the_user_agrees_to_is_of_when_they_were_asked(sched, monkeypatch: pytest.MonkeyPatch) -> None:
    async def is_off() -> bool:
        return False

    monkeypatch.setattr(guard_off, "is_off", is_off)
    job = (await sched.service.upsert(sched.job))["job"]
    out = await mcp.scheduler_upsert({"id": job["id"], "name": "renamed"}, pane("lead-1"))
    asked = mcp.time.time() * 1000
    monkeypatch.setattr(sched.service, "now_ms", lambda: int(asked) + 60_000)
    await change_gate.decide(out["request_id"], True)
    saved = await sched.service.store.get_job(job["id"])
    assert saved["name"] == "renamed" and sched_mod.saved_at(saved) <= asked < saved["updated_at"]


async def test_a_run_the_user_agrees_to_is_of_when_they_were_asked(sched, monkeypatch: pytest.MonkeyPatch) -> None:
    async def is_off() -> bool:
        return False

    monkeypatch.setattr(guard_off, "is_off", is_off)
    job = (await sched.service.upsert(sched.job))["job"]
    out = await mcp.scheduler_run_now(job["id"], pane("lead-1"))
    asked = mcp.time.time() * 1000
    await change_gate.decide(out["request_id"], True)
    await settle(sched.service)
    (action,) = sched.bridge.started
    assert 0 < action[sched_mod.SAVED_AT_KEY] <= asked


async def test_a_job_saved_before_that_was_noted_counts_from_when_it_was_made() -> None:
    assert sched_mod.saved_at({"updated_by": None, "created_at": 7, "updated_at": 9}) == 7


def test_records_from_before_are_read_as_they_are_now() -> None:
    agent = {"kind": "pane", "pane_id": "p"}
    assert not sched_mod.saved_by_agent({})
    assert sched_mod.saved_by_agent({"owner": agent})
    assert sched_mod.saved_by_agent({"owner": {"kind": "user"}, "updated_by": agent})
    assert not sched_mod.saved_by_agent({"owner": agent, "updated_by": {**agent, "for_user": True}})
    assert not sched_mod.saved_by_agent({"owner": agent, "updated_by": {"kind": "user"}})


async def test_a_job_used_by_an_older_version_and_back(sched) -> None:
    """0.2.59 has the same table and reads each column as the JSON in it: the
    notes of now are two keys more in it, and are not there after its own save."""
    db = sched.service.store.db
    made = (await mcp.scheduler_upsert(sched.job, pane("lead-1")))["job"]
    assert await sched.next_run_is_an_agents() is True
    assert db.schema_version("scheduler") == 8, "0.2.59 refuses nothing: it has all eight steps"
    with db.transaction() as cur:
        row = dict(cur.execute("SELECT * FROM scheduler_jobs WHERE id = ?", (made["id"],)).fetchone())
    assert set(row) == {"id", "name", "enabled", "created_at", "updated_at", "schedule", "action", "policy", "state",
                        "owner", "updated_by"}
    who, state = json.loads(row["updated_by"]), json.loads(row["state"])
    assert set(who) - {"at"} == {"kind", "pane_id", "pane_name", "workspace"} and type(who["at"]) is int
    assert "last_error_about" in state and set(json.loads(row["action"])) == set(made["action"])

    # What it saves of the same agent's edit.
    del who["at"], state["last_error_about"]
    with db.transaction() as cur:
        cur.execute("UPDATE scheduler_jobs SET updated_by = ?, state = ? WHERE id = ?",
                    (json.dumps(who), json.dumps(state), made["id"]))
    assert await sched.next_run_is_an_agents() is True
    shown = next(j for j in (await sched.service.list())["jobs"] if j["id"] == made["id"])
    assert sched_mod.saved_at(shown) == shown["created_at"]
    await sched.service.upsert({k: shown[k] for k in ("id", "name", "enabled", "schedule", "action", "policy")})
    assert await sched.next_run_is_an_agents() is False


async def test_an_agents_run_is_not_begun_on_a_key_agents_may_not_use(
    accounts, world, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    async def held(*_: Any) -> bool:
        return True

    monkeypatch.setattr(mcp, "_probe_window", held)
    action = {"workspace": "/ws", "pipeline_id": world.ids["last"], "task": "t"}
    refused = await LiveBridge().deliver_pipeline({**action, sched_mod.BY_AGENT_KEY: True})
    assert (refused["status"], refused["reason"]) == ("error", "agents-not-allowed") and world.asked == []
    assert refused["about"] == {"pipeline": "last", "account": "key"}

    assert (await LiveBridge().deliver_pipeline(action))["status"] == "ok"
    world.allow()
    assert (await LiveBridge().deliver_pipeline({**action, sched_mod.BY_AGENT_KEY: True}))["status"] == "ok"
    # The window looks again at each stage: it has to know too.
    assert [args.get("byAgent") for _, args in world.asked] == [None, True]
    assert agent_messaging.get("pa") is not None


async def test_a_run_not_begun_is_said_once_and_stays_on_the_job(sched, monkeypatch: pytest.MonkeyPatch) -> None:
    told: list[Any] = []
    about = {"pipeline": "Nightly", "account": "key"}
    answers = iter([
        {"status": "error", "reason": "agents-not-allowed", "about": about},
        {"status": "error", "reason": "agents-not-allowed", "about": about},
        {"status": "ok"},
        {"status": "error", "reason": "agents-not-allowed", "about": about},
        {"status": "error", "reason": "no_window"},
    ])

    async def deliver(_action: dict[str, Any]) -> dict[str, Any]:
        return next(answers)

    async def broadcast(event: dict[str, Any]) -> None:
        if event["type"] == "pipeline.not_started":
            told.append(event["payload"])

    monkeypatch.setattr(sched.bridge, "deliver_pipeline", deliver)
    monkeypatch.setattr(sched.bridge, "notify_not_started", LiveBridge().notify_not_started, raising=False)
    monkeypatch.setattr(app, "broadcast", broadcast)
    job = (await sched.service.upsert(sched.job))["job"]
    seen = []
    for _ in range(5):
        await sched.service.run_now(job["id"])
        await settle(sched.service)
        saved = next(j for j in (await sched.service.list())["jobs"] if j["id"] == job["id"])
        seen.append((len(told), saved["state"]["last_error_about"]))
    assert seen == [(1, about), (1, about), (1, None), (2, about), (2, None)]
    assert told[0] == {"name": "nightly", "workspace": job["action"]["workspace"], "about": about}
