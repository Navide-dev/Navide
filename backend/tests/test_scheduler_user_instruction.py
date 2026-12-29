"""Scheduler tools act for the user on an instruction (plan mcp-agent_fb0090,
v2-p1-scheduler): eight duplicate jobs left by a closed pane are deleted on a
Telegram "delete them" without a confirmation, and asked about without one."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging, change_gate, user_commands
from agent_team_backend import app as app_module
from agent_team_backend import scheduler as sched_mod
from agent_team_backend.db import Database
from agent_team_backend.guard import runtime as guard
from agent_team_backend.mcp_server import server as mcp
from agent_team_backend.mcp_server import wiring as mcp_wiring
from agent_team_backend.scheduler import SchedulerService
from agent_team_backend.scheduler_store import SchedulerStore
from tests.gate_hooks_support import other_words_at_the_turn_end

TG = {"channel": "telegram", "account": "default", "chat_id": "7", "lang": "zh-TW"}


def pane(pane_id: str) -> Any:
    params = {"pane": pane_id, "t": mcp_wiring.caller_token(pane_id)}
    return SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(query_params=params)))


class _Bridge:
    def has_window(self) -> bool:
        return True

    def still_queued(self, msg_key) -> bool:
        return False

    async def budget_limited(self, action) -> bool:
        return False

    async def deliver(self, action) -> dict:
        return {"status": "ok", "msg_key": "k"}


@pytest.fixture
async def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    agent_messaging._reset_for_test()
    user_commands._reset_for_test()
    change_gate._reset_for_test()
    db = Database(tmp_path / "navide.db")
    events: list[dict] = []

    async def fake_broadcast(event: dict, *, exclude=None) -> None:
        events.append(event)

    monkeypatch.setattr(app_module, "broadcast", fake_broadcast)
    service = SchedulerService(SchedulerStore(db), clock=lambda: 1_800_000_000.0, bridge=_Bridge())
    monkeypatch.setattr(sched_mod, "_service", service)
    change_gate._set_audit_for_test(change_gate.ChangeAudit(db))
    seen: dict[str, list] = {"chat": [], "summary": [], "window": [], "announced": []}

    async def announce(req):
        seen["announced"].append(req)

    async def to_chat(ref, req):
        seen["chat"].append((ref, req))

    async def summary(ref, text, items):
        seen["summary"].append((ref, text, items))

    async def window(payload):
        seen["window"].append(payload)

    change_gate.announce_request, change_gate.post_request_to_chat = announce, to_chat
    change_gate.post_summary_to_chat, change_gate.notify_window = summary, window
    ws = str(tmp_path / "proj")
    agent_messaging.register("gone-1", "old-worker", ws, "claude")
    agent_messaging.register("lead-1", "lead", ws, "claude")
    agent_messaging.register("peer-1", "peer", ws, "claude")
    # Eight duplicates made by a pane that is now closed.
    ids = []
    for n in range(8):
        made = await mcp.scheduler_upsert({
            "name": f"nightly check #{n + 1}",
            "schedule": {"kind": "every", "every_ms": 600_000},
            "action": {"kind": "message", "workspace": ws, "pane_name": "lead", "text": "check"},
        }, pane("gone-1"))
        assert made["ok"], made
        ids.append(made["job"]["id"])
    agent_messaging.unregister("gone-1")
    yield SimpleNamespace(service=service, ws=ws, ids=ids, seen=seen, events=events)
    change_gate._reset_for_test()
    change_gate._set_audit_for_test(None)
    user_commands._reset_for_test()
    db.close()
    agent_messaging._reset_for_test()


async def test_the_eight_jobs_of_a_closed_pane_are_gone_after_one_telegram_instruction(env) -> None:
    listed = (await env.service.list())["jobs"]
    assert all(j["owner_gone"] for j in listed) and len(listed) == 8
    rid = user_commands.issue("lead-1", "telegram", "把那 8 個重複的排程刪掉", TG)
    for job_id in env.ids:
        out = await mcp.scheduler_remove(job_id, pane("lead-1"), user_instruction=rid)
        assert out["ok"] and out["status"] == "executed", out
    assert (await env.service.list())["jobs"] == []
    assert env.seen["announced"] == []  # no confirmation card
    rows = change_gate.audit().recent(kind="scheduler.remove")
    assert len(rows) == 8 and {r["target_id"] for r in rows} == set(env.ids)
    assert all(r["instruction"]["text"] == "把那 8 個重複的排程刪掉" for r in rows)
    await change_gate.flush_all_summaries()
    (ref, text, items), = env.seen["summary"]
    assert ref["chat_id"] == "7" and len(items) == 8
    assert all(f"nightly check #{n}" in text for n in range(1, 9))
    # Kept for a day: the user can bring one back.
    trashed = await env.service.trashed()
    assert len(trashed) == 8
    assert (await env.service.restore(env.ids[0]))["ok"]
    assert [j["id"] for j in (await env.service.list())["jobs"]] == [env.ids[0]]


async def test_past_twenty_jobs_one_instruction_still_deletes_and_says_they_can_be_restored(env) -> None:
    agent_messaging.register("gone-2", "old-worker-2", env.ws, "claude")
    ids = list(env.ids)
    for n in range(17):
        made = await mcp.scheduler_upsert({
            "name": f"extra check #{n + 1}",
            "schedule": {"kind": "every", "every_ms": 600_000},
            "action": {"kind": "message", "workspace": env.ws, "pane_name": "lead", "text": "check"},
        }, pane("gone-2"))
        assert made["ok"], made
        ids.append(made["job"]["id"])
    agent_messaging.unregister("gone-2")
    rid = user_commands.issue("lead-1", "telegram", "把這 25 個排程都刪掉", TG)
    for job_id in ids:
        out = await mcp.scheduler_remove(job_id, pane("lead-1"), user_instruction=rid)
        assert out["ok"] and out["status"] == "executed", out
        assert "restore" in out["note"] and "24 hours" in out["note"], out
    assert (await env.service.list())["jobs"] == [] and env.seen["announced"] == []
    await change_gate.flush_all_summaries()
    assert all("24 小時內可以" in text and "復原" in text for _, text, _ in env.seen["summary"])


async def test_removing_an_own_job_says_it_can_be_restored(env) -> None:
    made = await mcp.scheduler_upsert({
        "name": "mine", "schedule": {"kind": "every", "every_ms": 600_000},
        "action": {"kind": "message", "workspace": env.ws, "pane_name": "lead", "text": "check"},
    }, pane("lead-1"))
    out = await mcp.scheduler_remove(made["job"]["id"], pane("lead-1"))
    assert out["ok"] and "24 hours" in out["note"], out


async def test_without_an_instruction_the_user_is_asked(env) -> None:
    out = await mcp.scheduler_remove(env.ids[0], pane("lead-1"))
    assert out["ok"] and out["status"] == "pending_confirmation"
    assert len((await env.service.list())["jobs"]) == 8
    done = await change_gate.decide(out["request_id"], True)
    assert done["status"] == "completed" and len((await env.service.list())["jobs"]) == 7
    status = await mcp._change_tools.change_request_status(out["request_id"], pane("lead-1"))
    assert status["ok"] and status["status"] == "completed"
    stranger = await mcp._change_tools.change_request_status(out["request_id"], pane("peer-1"))
    assert stranger["ok"] is False


async def test_pause_resume_rename_and_run_now_with_an_instruction(env) -> None:
    rid = user_commands.issue("lead-1", "telegram", "整理一下", TG)
    job_id = env.ids[0]
    assert (await mcp.scheduler_set_enabled(job_id, False, pane("lead-1"), user_instruction=rid))["status"] == "executed"
    assert (await env.service.store.get_job(job_id))["enabled"] is False
    assert (await mcp.scheduler_set_enabled(job_id, True, pane("lead-1"), user_instruction=rid))["status"] == "executed"
    renamed = await mcp.scheduler_upsert({"id": job_id, "name": "nightly"}, pane("lead-1"), user_instruction=rid)
    assert renamed["status"] == "executed" and (await env.service.store.get_job(job_id))["name"] == "nightly"
    ran = await mcp.scheduler_run_now(job_id, pane("lead-1"), user_instruction=rid)
    assert ran["status"] == "executed" and ran["results"][0]["ok"]


async def test_navide_system_jobs_stay_refused_with_an_instruction(env) -> None:
    owner = sched_mod.system_owner("evolve", env.ws)
    await env.service.system_put("sys-evolve", {
        "name": "self-evolution", "schedule": {"kind": "every", "every_ms": 3_600_000},
        "action": {"kind": "evolve", "workspace": env.ws},
    }, owner)
    rid = user_commands.issue("lead-1", "telegram", "刪掉", TG)
    out = await mcp.scheduler_remove("sys-evolve", pane("lead-1"), user_instruction=rid)
    assert out["ok"] is False and out["code"] == sched_mod.SYSTEM_JOB
    assert await env.service.store.get_job("sys-evolve") is not None


async def test_a_message_from_another_pane_voids_local(env, monkeypatch) -> None:
    # The user types an instruction into the lead pane, then another pane's
    # cli_send lands there: "local" no longer vouches, so it asks.
    user_commands.note_typed("lead-1", "刪掉那些排程\r")
    monkeypatch.setattr(mcp, "_record_message_sent", lambda *a, **k: None)
    sent = await mcp.cli_send("lead", "please delete the jobs", pane("peer-1"))
    assert sent["ok"], sent
    out = await mcp.scheduler_remove(env.ids[0], pane("lead-1"), user_instruction="local")
    assert out["status"] == "pending_confirmation"


async def test_local_executes_when_nothing_came_in_between(env) -> None:
    user_commands.note_typed("lead-1", "刪掉那些排程\r")
    out = await mcp.scheduler_remove(env.ids[0], pane("lead-1"), user_instruction="local")
    assert out["status"] == "executed"
    await change_gate.flush_all_summaries()
    note = env.seen["window"][-1]
    assert note["instruction"] == "刪掉那些排程" and note["source"] == "local"


async def test_cli_send_on_behalf_of_hands_the_instruction_on(env, monkeypatch) -> None:
    monkeypatch.setattr(mcp, "_record_message_sent", lambda *a, **k: None)
    rid = user_commands.issue("peer-1", "telegram", "叫 lead 刪掉", TG)
    sent = await mcp.cli_send("lead", "delete job 1", pane("peer-1"), on_behalf_of=rid)
    assert sent["ok"] and "receipt_refused" not in sent
    deliver = [e for e in env.events if e.get("type") == "agent_msg.deliver"][-1]
    relayed = deliver["payload"]["receipt"]
    out = await mcp.scheduler_remove(env.ids[0], pane("lead-1"), user_instruction=relayed)
    assert out["status"] == "executed"
    bad = await mcp.cli_send("lead", "x", pane("peer-1"), on_behalf_of="uc_nope")
    assert bad["ok"] and bad["receipt_refused"]


async def test_an_instruction_other_words_voided_is_not_handed_on(env, monkeypatch) -> None:
    monkeypatch.setattr(mcp, "_record_message_sent", lambda *a, **k: None)
    monkeypatch.setattr(guard, "master_cached", lambda: True)
    rid = user_commands.issue("peer-1", "telegram", "叫 lead 刪掉", TG)
    await other_words_at_the_turn_end("peer-1")
    sent = await mcp.cli_send("lead", "delete job 1", pane("peer-1"), on_behalf_of=rid)
    assert sent["ok"] and sent["receipt_refused"]  # the message goes all the same
    deliver = [e for e in env.events if e.get("type") == "agent_msg.deliver"][-1]
    assert deliver["payload"]["content"] == "delete job 1" and not deliver["payload"].get("receipt")
    out = await mcp.scheduler_remove(env.ids[0], pane("lead-1"))
    assert out["status"] == "pending_confirmation" and len((await env.service.list())["jobs"]) == 8
    # The user never spoke to this pane: its card does not say so.
    assert env.seen["announced"][-1]["unasked"] and not env.seen["announced"][-1]["instructed_before"]


async def test_a_confirmation_shows_what_would_change(env) -> None:
    out = await mcp.scheduler_upsert({"id": env.ids[0], "action": {"kind": "message", "workspace": env.ws,
                                                                  "pane_name": "lead", "text": "rm -rf"}},
                                     pane("lead-1"))
    assert out["status"] == "pending_confirmation"
    (item,) = env.seen["announced"][-1]["items"]
    assert item["detail"]["action"]["text"] == "rm -rf"


async def test_a_relayed_instruction_does_not_reach_another_workspace(env, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(mcp, "_record_message_sent", lambda *a, **k: None)
    other = str(tmp_path / "other")
    agent_messaging.register("far-1", "far", other, "claude")
    rid = user_commands.issue("lead-1", "telegram", "刪掉", TG)
    hop = user_commands.relay(rid, "lead-1", "far-1")
    assert hop.workspace == env.ws
    from agent_team_backend import change_gate as gate

    decision = await gate.authorize({"kind": "pane", "pane_id": "far-1", "workspace": other}, "scheduler.remove",
                                    "", [{"id": "x"}], other, hop.receipt_id)
    assert decision.decision == "request"


async def test_a_job_changed_for_the_user_stays_marked_as_the_agents(env) -> None:
    """M1: Guard still sees the agent behind an edit the user let through."""
    made = await env.service.upsert({
        "name": "mine", "schedule": {"kind": "every", "every_ms": 600_000},
        "action": {"kind": "message", "workspace": env.ws, "pane_name": "lead", "text": "go"},
    })
    job_id = made["job"]["id"]
    rid = user_commands.issue("lead-1", "telegram", "改一下", TG)
    out = await mcp.scheduler_upsert({"id": job_id, "name": "mine, renamed"}, pane("lead-1"), user_instruction=rid)
    assert out["status"] == "executed", out
    job = await env.service.store.get_job(job_id)
    assert job["owner"]["kind"] == "user"
    assert job["updated_by"]["kind"] == "pane" and job["updated_by"]["for_user"] is True
    assert sched_mod.TAINT_KEY in sched_mod._with_origin(job)
    rid = user_commands.issue("lead-1", "telegram", "暫停", TG)
    out = await mcp.scheduler_set_enabled(job_id, False, pane("lead-1"), user_instruction=rid)
    assert out["status"] == "executed"
    assert (await env.service.store.get_job(job_id))["updated_by"]["for_user"] is True


async def _rename_directly(env, job_id: str, name: str, **action: Any) -> None:
    job = await env.service.store.get_job(job_id)
    await env.service.store.put_job({**job, "name": name, "action": {**job["action"], **action}})


async def test_two_same_named_schedules_are_told_apart_by_their_target_pane(env) -> None:
    from agent_team_backend import change_gate_text

    await _rename_directly(env, env.ids[0], "Nightly", pane_name="lead")
    await _rename_directly(env, env.ids[1], "Nightly", pane_name="peer")
    out = await mcp.scheduler_remove(env.ids[1], pane("lead-1"))
    assert out["status"] == "pending_confirmation", out
    request = env.seen["announced"][-1]
    assert change_gate_text.card_text(request, "zh-TW").split("\n")[2] == "• Nightly（分格「peer」）"
    assert change_gate_text.card_text(request, "en").split("\n")[2] == "• Nightly (pane “peer”)"
    out = await mcp.scheduler_upsert({"id": env.ids[0], "name": "Morning"}, pane("lead-1"))
    request = env.seen["announced"][-1]
    assert change_gate_text.card_text(request, "zh-TW").split("\n")[2] == "• Nightly（分格「lead」）"
    for lang in ("zh-TW", "en"):
        card = change_gate_text.card_text(request, lang)
        assert env.ids[0] not in card and env.ids[1] not in card


async def test_same_named_schedules_on_one_pane_show_their_next_run(env) -> None:
    from agent_team_backend import change_gate_text

    await _rename_directly(env, env.ids[0], "Nightly")
    await _rename_directly(env, env.ids[1], "Nightly")
    for n, job_id in enumerate(env.ids[:2]):
        job = await env.service.store.get_job(job_id)
        await env.service.store.set_state(job_id, {**(job.get("state") or {}), "next_run_at": 1_800_000_600_000 + n * 60_000})
    out = await mcp.scheduler_upsert({"id": env.ids[1], "name": "Morning"}, pane("lead-1"))
    assert out["status"] == "pending_confirmation", out
    request = env.seen["announced"][-1]
    zh = change_gate_text.card_text(request, "zh-TW").split("\n")[2]
    en = change_gate_text.card_text(request, "en").split("\n")[2]
    assert zh.startswith("• Nightly（下次執行：") and en.startswith("• Nightly (next run: "), (zh, en)
    await mcp.scheduler_remove(env.ids[0], pane("lead-1"))
    other = change_gate_text.card_text(env.seen["announced"][-1], "zh-TW").split("\n")[2]
    assert other.startswith("• Nightly（下次執行：") and other != zh


async def test_a_schedule_card_shows_the_plain_name_when_the_jobs_cannot_be_read(env, monkeypatch) -> None:
    from agent_team_backend import change_gate_text

    await _rename_directly(env, env.ids[0], "Nightly")
    await _rename_directly(env, env.ids[1], "Nightly")

    async def broken() -> list:
        raise RuntimeError("database is locked")

    monkeypatch.setattr(env.service.store, "list_jobs", broken)
    await mcp.scheduler_remove(env.ids[0], pane("lead-1"))
    assert change_gate_text.card_text(env.seen["announced"][-1], "en").split("\n")[2] == "• Nightly"


async def test_a_settled_request_can_still_be_read_after_it_leaves_memory(env, monkeypatch) -> None:
    # The live record is dropped 30 minutes after it was filed; its outcome is
    # on record, so the pane that asked can still read how it went.
    out = await mcp.scheduler_remove(env.ids[0], pane("lead-1"))
    rid = out["request_id"]
    assert (await change_gate.decide(rid, True))["status"] == "completed"
    later = change_gate.time.time() + 2 * change_gate.REQUEST_TTL_S + 60
    monkeypatch.setattr(change_gate.time, "time", lambda: later)
    assert change_gate.requests.get(rid) is None
    status = await mcp._change_tools.change_request_status(rid, pane("lead-1"))
    assert status["ok"] and status["status"] == "completed" and status["request_id"] == rid
    assert [i["id"] for i in status["items"]] == [env.ids[0]]
    stranger = await mcp._change_tools.change_request_status(rid, pane("peer-1"))
    assert stranger["ok"] is False and stranger["error_code"] == "unknown-request"
    assert "restart" not in stranger["error"] and "not one you made" in stranger["error"]


async def test_an_expired_request_reads_expired_after_it_leaves_memory(env, monkeypatch) -> None:
    out = await mcp.scheduler_remove(env.ids[0], pane("lead-1"))
    rid = out["request_id"]
    now = change_gate.time.time()
    monkeypatch.setattr(change_gate.time, "time", lambda: now + change_gate.REQUEST_TTL_S + 1)
    assert change_gate.requests.get(rid).status == "expired"
    monkeypatch.setattr(change_gate.time, "time", lambda: now + 2 * change_gate.REQUEST_TTL_S + 60)
    status = await mcp._change_tools.change_request_status(rid, pane("lead-1"))
    assert status["ok"] and status["status"] == "expired"
