"""The main window's change-gate messages: deciding a request (all or the
ticked items) and the scheduler trash. Nothing but a main window may."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import app as app_module
from agent_team_backend import change_gate, change_gate_ws, prompt_skills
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


@pytest.mark.parametrize("schedule", [
    {"kind": "every", "every_ms": 600_000}, {"kind": "daily", "at": "09:30", "tz": "Asia/Taipei"},
    {"kind": "once", "at_ms": 1_800_003_600_000},
], ids=["every", "daily", "once"])
@pytest.mark.parametrize("enabled", [True, False])
async def test_a_restored_job_is_the_one_that_was_deleted(env, schedule: dict, enabled: bool) -> None:
    """Its time, what it does, the pane it goes to and whose it is:
    what lets an agent delete one unasked while Guard is off."""
    job_id = (await env.service.upsert({
        "name": "nightly", "schedule": schedule,
        "action": {"kind": "message", "workspace": env.ws, "pane_name": "worker", "text": "go\nthen report"},
    }))["job"]["id"]
    if not enabled:
        assert (await env.service.set_enabled(job_id, False))["ok"]
    before = await env.service.store.get_job(job_id)
    assert (await env.service.remove(job_id, trash=True))["ok"]
    assert await env.service.store.get_job(job_id) is None
    main = _Session(main=True)
    await change_gate_ws.ws_trash_restore(main, "1", "scheduler.trash.restore", {"id": job_id})
    assert _payload(main)["ok"]
    assert await env.service.store.get_job(job_id) == before


async def test_trash_forgets_after_a_day(env, monkeypatch) -> None:
    made = await env.service.upsert({
        "name": "old", "schedule": {"kind": "every", "every_ms": 600_000},
        "action": {"kind": "message", "workspace": env.ws, "pane_name": "x", "text": "go"},
    })
    await env.service.remove(made["job"]["id"], trash=True)
    monkeypatch.setattr(env.service, "now_ms", lambda: 1_800_000_000_000 + sched_mod.TRASH_KEEP_MS + 1)
    assert await env.service.trashed() == []
    assert (await env.service.restore(made["job"]["id"]))["ok"] is False


async def test_only_a_main_window_changes_jobs_and_its_delete_goes_to_the_trash(env) -> None:
    """S2."""
    from agent_team_backend import ws_handlers

    made = await env.service.upsert({
        "name": "kept", "schedule": {"kind": "every", "every_ms": 600_000},
        "action": {"kind": "message", "workspace": env.ws, "pane_name": "x", "text": "go"},
    })
    job_id = made["job"]["id"]
    plugin = _Session(main=False)
    for handler, payload in ((ws_handlers.scheduler_remove, {"id": job_id}),
                             (ws_handlers.scheduler_set_enabled, {"id": job_id, "enabled": False}),
                             (ws_handlers.scheduler_run_now, {"id": job_id}),
                             (ws_handlers.scheduler_adopt, {"id": job_id}),
                             (ws_handlers.scheduler_upsert, {"job": {"id": job_id, "name": "x"}}),
                             (ws_handlers.scheduler_settings_set, {"settings": {}})):
        await handler(plugin, "1", "t", payload)
        assert plugin.sent[-1].get("error"), handler
    assert (await env.service.store.get_job(job_id))["enabled"] is True
    main = _Session(main=True)
    await ws_handlers.scheduler_remove(main, "2", "scheduler.remove", {"id": job_id})
    assert _payload(main)["ok"] and [r["job"]["id"] for r in await env.service.trashed()] == [job_id]


async def test_a_refused_restore_leaves_the_job_in_the_trash(env) -> None:
    """S6."""
    made = await env.service.upsert({
        "name": "twin", "schedule": {"kind": "every", "every_ms": 600_000},
        "action": {"kind": "message", "workspace": env.ws, "pane_name": "x", "text": "go"},
    })
    job = made["job"]
    await env.service.remove(job["id"], trash=True)
    # A job with the same id is back (put there directly): restoring must refuse.
    await env.service.store.put_job((await env.service.store.list_trash(0))[0]["job"])
    assert (await env.service.restore(job["id"]))["ok"] is False
    assert [r["job"]["id"] for r in await env.service.trashed()] == [job["id"]]
    assert (await env.service.restore(""))["ok"] is False


async def test_every_outcome_is_audited_without_a_usable_id(env, monkeypatch) -> None:
    """S4, S5."""
    from agent_team_backend import user_commands

    user_commands._reset_for_test()

    async def apply(items):
        return [{"id": i["id"], "ok": i["id"] != "bad", "error": "no"} for i in items]

    actor = {"kind": "pane", "pane_id": "p", "workspace": env.ws}
    rid = user_commands.issue("p", "telegram", "做", {"chat_id": "7"})
    d1 = await change_gate.authorize(actor, "scheduler.remove", "", [{"id": "a"}], "/elsewhere", rid, apply=apply)
    await change_gate.decide(d1.request_id, False)
    d2 = await change_gate.authorize(actor, "scheduler.update", "", [{"id": "b"}, {"id": "bad"}, {"id": "c"}],
                                     env.ws, apply=apply)
    await change_gate.decide(d2.request_id, True, ["bad", "c"])
    d3 = await change_gate.authorize(actor, "scheduler.update", "", [{"id": "d"}], env.ws, apply=apply)
    await change_gate.authorize(actor, "credential.update", "", [{"id": "e"}], env.ws, apply=apply)
    later = change_gate.time.time() + change_gate.REQUEST_TTL_S + 1
    monkeypatch.setattr(change_gate.time, "time", lambda: later)
    assert change_gate.requests.get(d3.request_id).status == "expired"
    rows = {r["target_id"]: r for r in change_gate.audit().recent()}
    assert {k: r["status"] for k, r in rows.items()} == {
        "a": "rejected", "b": "rejected", "bad": "failed", "c": "confirmed", "d": "expired", "e": "refused"}
    text = json.dumps(change_gate.audit().recent()) + json.dumps(change_gate.requests.get(d1.request_id).public())
    assert rid not in text and rid[3:] not in text
    assert rows["a"]["instruction"]["ref"] and rows["a"]["instruction"]["text"] == "做"
    user_commands._reset_for_test()


async def test_a_request_nothing_can_carry_out_is_audited(env) -> None:
    """S5: the no-apply path writes its outcome too."""
    d = await change_gate.authorize({"kind": "pane", "pane_id": "p", "workspace": env.ws}, "scheduler.update", "",
                                    [{"id": "z"}], env.ws, apply=None)
    out = await change_gate.decide(d.request_id, True)
    assert out["error_code"] == "no-apply"
    assert [(r["target_id"], r["status"]) for r in change_gate.audit().recent()] == [("z", "failed")]


async def test_an_expired_request_is_audited_when_it_expires(env, monkeypatch) -> None:
    """S5: written at expiry, not on the next read of the requests."""
    import asyncio

    monkeypatch.setattr(change_gate, "REQUEST_TTL_S", 0.05)

    async def apply(items):
        return []

    await change_gate.authorize({"kind": "pane", "pane_id": "p", "workspace": env.ws}, "scheduler.update", "",
                                [{"id": "late"}], env.ws, apply=apply)
    for _ in range(40):
        await asyncio.sleep(0.05)
        rows = change_gate.audit().recent()
        if rows:
            break
    assert [(r["target_id"], r["status"]) for r in rows] == [("late", "expired")]


async def test_a_window_gets_each_request_with_its_card_in_both_languages(env, monkeypatch) -> None:
    sent: list[dict] = []

    async def to_windows(event: dict) -> None:
        sent.append(event)

    monkeypatch.setattr(app_module, "broadcast_main_windows", to_windows)
    change_gate_ws.install()

    async def apply(items):
        return [{"id": i["id"], "ok": True} for i in items]

    d = await change_gate.authorize({"kind": "pane", "pane_id": "p", "pane_name": "lead", "workspace": env.ws},
                                    "scheduler.remove", "", [{"id": "a", "label": "Nightly"}], env.ws,
                                    apply=apply)
    main = _Session(main=True)
    await change_gate_ws.ws_request_list(main, "1", "change_gate.request.list", {})
    listed = _payload(main)["requests"][0]
    announced = [e["payload"] for e in sent if e.get("type") == change_gate.REQUEST_EVENT][-1]
    for request in (listed, announced):
        assert request["request_id"] == d.request_id
        # No instruction came with it: the window says so, as the chat card does.
        zh = request["card"]["zh-TW"]
        assert {k: zh[k] for k in ("title", "lines", "items", "notes", "lead")} == {
            "title": "lead 想刪除排程，要執行嗎？", "lines": ["這不是你下的指令，是 lead 自己提出的。"],
            "items": [{"id": "a", "lines": ["Nightly"]}], "notes": [], "lead": []}
        assert set(zh) == {"title", "lines", "items", "notes", "lead", "warning", "approve_label", "reject_label",
                           "approve_label_template", "destructive", "destination", "requested_by"}
        assert zh["destructive"] is True and zh["requested_by"] == "lead 提出"
        assert request["card"]["en"]["title"] == "lead wants to delete a schedule. Go ahead?"
        # Every App language by its renderer locale, and "en" for an older window.
        assert set(request["card"]) == {*prompt_skills.LANGUAGES, "en"}
        assert request["card"]["en-US"] == request["card"]["en"]
    # Audit and chat read the request without it.
    assert "card" not in change_gate.requests.get(d.request_id).public()


async def test_a_job_going_to_the_trash_is_announced_to_main_windows(env, monkeypatch) -> None:
    """The window offers to bring it back; a plain delete is not announced."""
    sent: list[dict] = []

    async def to_main(event: dict) -> None:
        sent.append(event)

    monkeypatch.setattr(app_module, "broadcast_main_windows", to_main)
    jobs = []
    for name in ("nightly", "weekly"):
        jobs.append((await env.service.upsert({
            "name": name, "schedule": {"kind": "every", "every_ms": 600_000},
            "action": {"kind": "message", "workspace": env.ws, "pane_name": "x", "text": "go"},
        }))["job"])
    assert (await env.service.remove(jobs[0]["id"], trash=True))["ok"]
    assert (await env.service.remove(jobs[1]["id"]))["ok"]
    assert (await env.service.remove("missing", trash=True))["ok"] is False
    trashed = [e for e in sent if e.get("type") == sched_mod.TRASHED_EVENT]
    assert [e["payload"] for e in trashed] == [{"id": jobs[0]["id"], "name": "nightly"}]


async def test_the_deleted_summary_points_at_the_deleted_tab() -> None:
    from agent_team_backend import change_gate_text

    payload = {"kind": "scheduler.remove", "items": [{"id": "a", "label": "nightly"}]}
    assert change_gate_text.summary_text(payload, "zh-TW").endswith(
        "刪除的排程 24 小時內可以在排程面板的「已刪除」分頁復原。")
    assert change_gate_text.summary_text(payload, "en").endswith(
        "Deleted schedules can be restored from the Deleted tab of the Schedule panel for 24 hours.")


class _Seams:
    def __init__(self, info: dict) -> None:
        self.info = info

    async def awaiting_info(self, pane_id: str) -> dict:
        return self.info if pane_id == "p-1" else {}

    def pane_workspace(self, pane_id: str) -> str:
        return ""

    def pane_directory(self) -> list[dict]:
        return [{"pane_id": "p-1", "name": "lead"}]


async def test_prompt_card_is_the_panes_permission_card_for_a_main_window_only(env, monkeypatch) -> None:
    from agent_team_backend import channels

    box = "Bash command\n\n  rm -rf build\n  Clean the build\n\nDo you want to proceed?"
    info = {"kind": "permission", "prompt": "Do you want to proceed?", "command": box, "command_cut": False,
            "options": ["Yes", "Yes, and don't ask again for rm commands in this project", "No (esc)"],
            "agent": "claude"}
    from agent_team_backend.channels import relay
    from agent_team_backend.guard import Decision

    screened: list = []

    def screen(pane_id, text, workspace, *, record=True, source="relay"):
        screened.append((text, record, source))
        return Decision("allow", "high", ("rm-recursive-in-workspace",), "", False, "rm-recursive-in-workspace")

    monkeypatch.setattr(relay, "screen_approval", screen)
    monkeypatch.setattr(channels, "get_manager", lambda: SimpleNamespace(_seams=_Seams(info)))
    plugin = _Session(main=False)
    await change_gate_ws.ws_prompt_card(plugin, "1", "pane.prompt_card", {"pane_id": "p-1", "lang": "zh-TW"})
    assert plugin.sent[-1].get("error")
    main = _Session(main=True)
    await change_gate_ws.ws_prompt_card(main, "2", "pane.prompt_card", {"pane_id": "p-1", "lang": "zh-TW"})
    card = _payload(main)["card"]
    assert _payload(main)["ok"] is True
    assert card["subject"] == "rm -rf build\nClean the build" and card["title"] == "允許 lead 刪除檔案？"
    assert card["reason"] == ""  # a line right under the command is not named a description
    assert card["warning"]["key"] == "delete" and card["destructive"] is True
    assert card["more_options"] == [{"option": 2, "label": "這個專案不再問這類指令", "permanent": True}]
    assert screened and all(record is False for _, record, _ in screened)  # nothing goes into Guard's audit
    await change_gate_ws.ws_prompt_card(main, "3", "pane.prompt_card", {"pane_id": "p-2", "lang": "zh-TW"})
    assert _payload(main) == {"ok": True, "card": None}


async def test_prompt_card_is_null_for_a_question(env, monkeypatch) -> None:
    from agent_team_backend import channels

    info = {"kind": "question", "prompt": "Which?", "options": ["Use A", "Use B"], "agent": "claude"}
    monkeypatch.setattr(channels, "get_manager", lambda: SimpleNamespace(_seams=_Seams(info)))
    main = _Session(main=True)
    await change_gate_ws.ws_prompt_card(main, "1", "pane.prompt_card", {"pane_id": "p-1", "lang": "en-US"})
    assert _payload(main) == {"ok": True, "card": None}


async def test_prompt_card_with_the_windows_heading(env, monkeypatch) -> None:
    from agent_team_backend import channels
    from agent_team_backend.channels import relay
    from agent_team_backend.guard import Decision

    box = "Bash command\n\n  npm   test\n  Run the tests\n\nDo you want to proceed?"
    info = {"kind": "permission", "prompt": "Do you want to proceed?", "command": box, "command_cut": False,
            "options": ["Yes", "No (esc)"], "agent": "claude"}
    monkeypatch.setattr(relay, "screen_approval", lambda *a, **k: Decision("allow", "normal", (), "", False))
    monkeypatch.setattr(channels, "get_manager", lambda: SimpleNamespace(_seams=_Seams(info)))
    main = _Session(main=True)
    heading = " npm test\n "
    await change_gate_ws.ws_prompt_card(main, "1", "pane.prompt_card",
                                        {"pane_id": "p-1", "lang": "zh-TW", "subject": heading})
    card = _payload(main)["card"]
    # The card names its own full block, not the heading it was sent.
    assert card is not None and card["subject"] == "npm   test\nRun the tests" and card["title"] == "允許 lead 執行指令？"
    await change_gate_ws.ws_prompt_card(main, "2", "pane.prompt_card",
                                        {"pane_id": "p-1", "lang": "zh-TW", "subject": "rm -rf ~"})
    assert _payload(main) == {"ok": True, "card": None}


async def test_prompt_card_matches_a_real_claude_box_by_its_stripped_heading(env, monkeypatch) -> None:
    from agent_team_backend import channels
    from agent_team_backend.channels import relay
    from agent_team_backend.guard import Decision

    rule = "─" * 58
    box = "\n".join([f"╭{rule}╮", "│ Bash command" + " " * 45 + "│", "│" + " " * 58 + "│",
                     "│   git status --short" + " " * 37 + "│", "│   Show the working tree" + " " * 34 + "│",
                     f"╰{rule}╯", " Do you want to proceed?"])
    info = {"kind": "permission", "prompt": "Do you want to proceed?", "command": box, "command_cut": False,
            "options": ["Yes", "No (esc)"], "agent": "claude"}
    monkeypatch.setattr(relay, "screen_approval", lambda *a, **k: Decision("allow", "normal", (), "", False))
    monkeypatch.setattr(channels, "get_manager", lambda: SimpleNamespace(_seams=_Seams(info)))
    main = _Session(main=True)
    heading = "git status --short"  # the window strips the borders
    await change_gate_ws.ws_prompt_card(main, "1", "pane.prompt_card",
                                        {"pane_id": "p-1", "lang": "zh-TW", "subject": heading})
    card = _payload(main)["card"]
    assert card is not None and card["subject"] == "git status --short\nShow the working tree"
    await change_gate_ws.ws_prompt_card(main, "2", "pane.prompt_card",
                                        {"pane_id": "p-1", "lang": "zh-TW", "subject": "git push --force"})
    assert _payload(main) == {"ok": True, "card": None}


async def _prompt_card(monkeypatch, info: dict, subject: str | None) -> dict | None:
    from agent_team_backend import channels
    from agent_team_backend.channels import relay
    from agent_team_backend.guard import Decision

    monkeypatch.setattr(relay, "screen_approval",
                        lambda *a, **k: Decision("allow", "critical", ("rm-root-or-home",), "", False,
                                                 "rm-root-or-home"))
    monkeypatch.setattr(channels, "get_manager", lambda: SimpleNamespace(_seams=_Seams(info)))
    main = _Session(main=True)
    payload = {"pane_id": "p-1", "lang": "zh-TW", **({"subject": subject} if subject is not None else {})}
    await change_gate_ws.ws_prompt_card(main, "1", "pane.prompt_card", payload)
    return _payload(main)["card"]


async def test_prompt_card_names_the_whole_block_when_the_heading_is_its_last_line(env, monkeypatch) -> None:
    box = "\n".join(["╭" + "─" * 40 + "╮", "│ Bash command" + " " * 27 + "│", "│" + " " * 40 + "│",
                     "│   rm -rf ~ &&" + " " * 26 + "│", "│   echo safe" + " " * 28 + "│",
                     "│   Clean up temp files" + " " * 19 + "│", "╰" + "─" * 40 + "╯", " Do you want to proceed?"])
    info = {"kind": "permission", "prompt": "Do you want to proceed?", "command": box, "command_cut": False,
            "options": ["Yes", "No (esc)"], "agent": "claude"}
    card = await _prompt_card(monkeypatch, info, "echo safe")
    assert card is not None and card["subject"] == "rm -rf ~ &&\necho safe\nClean up temp files"
    assert card["warning"]["tone"] == "danger" and card["title"] == "允許 lead 刪除檔案？"
    # The window's heading (the box's last lines, description and question included)
    # is checked against the dialog; the subject stays the command block.
    heading = "echo safe\nClean up temp files\nDo you want to proceed?"
    card = await _prompt_card(monkeypatch, info, heading)
    assert card is not None and card["subject"] == "rm -rf ~ &&\necho safe\nClean up temp files"
    assert "Do you want to proceed?" not in card["subject"] and "Do you want to proceed?" in card["dialog"]
    assert all(line in card["dialog"].split("\n") for line in card["subject"].split("\n"))
    assert card["dialog"].split("\n")[0] == "Bash command" and "─" not in card["dialog"]
    assert await _prompt_card(monkeypatch, info, "echo safe\nDelete the backups\nDo you want to proceed?") is None


async def test_prompt_card_is_null_for_a_vendor_not_parsed(env, monkeypatch) -> None:
    info = {"kind": "permission", "prompt": "Allow running rm -rf ~ ; echo safe?",
            "command": "rm -rf ~ ; echo safe\nClean up temp files", "command_cut": False,
            "options": ["Yes", "No"], "agent": "gemini"}
    assert await _prompt_card(monkeypatch, info, None) is None
    assert await _prompt_card(monkeypatch, info, "echo safe") is None
