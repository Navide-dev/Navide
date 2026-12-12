"""The main window's change-gate messages: deciding a request (all or the
ticked items) and the scheduler trash. Nothing but a main window may."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import app as app_module
from agent_team_backend import change_gate, change_gate_ws
from agent_team_backend import scheduler as sched_mod
from agent_team_backend.db import Database
from agent_team_backend.scheduler import SchedulerService
from agent_team_backend.scheduler_store import SchedulerStore


class _Bridge:
    def has_window(self) -> bool:
        return True

    def still_queued(self, msg_key) -> bool:
        return False

    async def budget_limited(self, action) -> bool:
        return False

    async def deliver(self, action) -> dict:
        return {"status": "ok", "msg_key": "k"}


class _Session:
    def __init__(self, main: bool) -> None:
        self.main = main
        self.sent: list[dict] = []

    async def send_json(self, frame: dict) -> None:
        self.sent.append(frame)


@pytest.fixture
def env(tmp_path: Path, monkeypatch):
    db = Database(tmp_path / "navide.db")
    change_gate._reset_for_test()
    change_gate._set_audit_for_test(change_gate.ChangeAudit(db))

    async def broadcast(event: dict, *, exclude=None) -> None:
        pass

    monkeypatch.setattr(app_module, "broadcast", broadcast)
    monkeypatch.setattr(app_module, "is_main_window", lambda s: getattr(s, "main", False))
    service = SchedulerService(SchedulerStore(db), clock=lambda: 1_800_000_000.0, bridge=_Bridge())
    monkeypatch.setattr(sched_mod, "_service", service)
    yield SimpleNamespace(service=service, ws=str(tmp_path))
    change_gate._reset_for_test()
    change_gate._set_audit_for_test(None)
    db.close()


def _payload(session: _Session) -> dict[str, Any]:
    return session.sent[-1]["payload"]


async def test_only_a_main_window_decides(env) -> None:
    async def apply(items):
        return [{"id": i["id"], "ok": True} for i in items]

    d = await change_gate.authorize({"kind": "pane", "pane_id": "p", "workspace": env.ws}, "scheduler.remove", "",
                                    [{"id": "a"}, {"id": "b"}], env.ws, apply=apply)
    plugin = _Session(main=False)
    await change_gate_ws.ws_request_decide(plugin, "1", "change_gate.request.decide",
                                           {"request_id": d.request_id, "approve": True})
    assert plugin.sent[-1].get("error") and change_gate.requests.get(d.request_id).status == "pending"
    main = _Session(main=True)
    await change_gate_ws.ws_request_list(main, "2", "change_gate.request.list", {})
    assert [r["request_id"] for r in _payload(main)["requests"]] == [d.request_id]
    await change_gate_ws.ws_request_decide(main, "3", "change_gate.request.decide",
                                           {"request_id": d.request_id, "approve": True, "selected": ["b"]})
    assert _payload(main)["status"] == "completed"
    assert [r["id"] for r in _payload(main)["results"]] == ["b"]


async def test_trash_lists_and_restores_for_a_day(env) -> None:
    made = await env.service.upsert({
        "name": "nightly", "schedule": {"kind": "every", "every_ms": 600_000},
        "action": {"kind": "message", "workspace": env.ws, "pane_name": "x", "text": "go"},
    })
    job_id = made["job"]["id"]
    assert (await env.service.remove(job_id, trash=True))["ok"]
    main = _Session(main=True)
    await change_gate_ws.ws_trash_list(main, "1", "scheduler.trash.list", {})
    (row,) = _payload(main)["trash"]
    assert row["job"]["name"] == "nightly" and row["restore_until"] == row["deleted_at"] + sched_mod.TRASH_KEEP_MS
    await change_gate_ws.ws_trash_restore(main, "2", "scheduler.trash.restore", {"id": job_id})
    assert _payload(main)["ok"] and (await env.service.store.get_job(job_id)) is not None
    await change_gate_ws.ws_trash_restore(main, "3", "scheduler.trash.restore", {"id": job_id})
    assert _payload(main)["ok"] is False


async def test_trash_forgets_after_a_day(env, monkeypatch) -> None:
    made = await env.service.upsert({
        "name": "old", "schedule": {"kind": "every", "every_ms": 600_000},
        "action": {"kind": "message", "workspace": env.ws, "pane_name": "x", "text": "go"},
    })
    await env.service.remove(made["job"]["id"], trash=True)
    monkeypatch.setattr(env.service, "now_ms", lambda: 1_800_000_000_000 + sched_mod.TRASH_KEEP_MS + 1)
    assert await env.service.trashed() == []
    assert (await env.service.restore(made["job"]["id"]))["ok"] is False
