"""plan_update_stage("approved") goes through the shared change gate
(plan mcp-agent_fb0090, v2-p1-plan-approve)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from agent_team_backend import agent_messaging, change_gate, user_commands
from agent_team_backend.db import Database
from agent_team_backend.guard import runtime as guard
from agent_team_backend.mcp_server import server as mcp
from agent_team_backend.plugins.builtin.navide_plans import plan_tools
from agent_team_backend.plugins.builtin.navide_plans.plan_meta import parse_plan_meta
from tests.gate_hooks_support import other_words_at_the_turn_end

TG = {"channel": "telegram", "chat_id": "7", "lang": "zh-TW"}


def _plan(stage: str) -> str:
    meta = {"name": "Beta", "stage": stage, "overview": "x", "todos": []}
    return (f'<h1>Plan<span class="pill {stage}">{stage}</span></h1>\n'
            f'<script type="application/json" id="plan-meta">\n{json.dumps(meta)}\n</script>\n')


@pytest.fixture
def env(tmp_path: Path, monkeypatch):
    plans = tmp_path / ".agent-team" / "plans"
    plans.mkdir(parents=True)
    (plans / "beta.html").write_text(_plan("in-review"), encoding="utf-8")

    async def route(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return {"ok": False, "error": {"code": "BACKEND_UNAVAILABLE", "message": "no host"},
                "recoveryDisposition": "legacy-safe-before-dispatch"}

    monkeypatch.setattr(mcp, "request_host_agent_workspace_backend", route)
    caller = {"now": mcp._Caller(kind="pane", pane_id="p-lead")}
    monkeypatch.setattr(plan_tools, "resolve_caller", lambda ctx: caller["now"])
    monkeypatch.setattr(mcp, "_caller_workspace", lambda c: str(tmp_path))
    agent_messaging._reset_for_test()
    for pane in ("p-lead", "p-a", "p-b", "p-c", "p-d"):
        agent_messaging.register(pane, pane, str(tmp_path), agent_key="claude")
    user_commands._reset_for_test()
    change_gate._reset_for_test()
    change_gate._set_audit_for_test(change_gate.ChangeAudit(Database(tmp_path / "navide.db")))
    yield {"ws": tmp_path, "caller": caller}
    change_gate._reset_for_test()
    change_gate._set_audit_for_test(None)
    user_commands._reset_for_test()
    agent_messaging._reset_for_test()


def _meta(env) -> dict:
    return parse_plan_meta((env["ws"] / ".agent-team/plans/beta.html").read_text(encoding="utf-8"))


async def _approve(env, receipt: str = "") -> Any:
    return await plan_tools.plan_update_stage("beta.html", "approved", ctx=None, workspace_path=str(env["ws"]),
                                              user_instruction=receipt)


async def test_with_a_receipt_the_plan_is_approved_at_once_and_audited(env) -> None:
    rid = user_commands.issue("p-lead", "telegram", "開始", TG)
    out = await _approve(env, rid)
    assert out["stage"] == "approved" and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", out["approvedAt"])
    assert _meta(env)["stage"] == "approved"
    (row,) = change_gate.audit().recent()
    assert row["kind"] == "plan.approve" and row["instruction"]["text"] == "開始"
    assert row["before"]["stage"] == "in-review" and row["after"]["stage"] == "approved"


async def test_the_record_holds_the_stage_and_when_not_the_whole_answer(env, monkeypatch) -> None:
    answer = {"stage": "approved", "approvedAt": "2026-12-25T00:00:00Z", "html": "the whole plan"}

    async def routed(*_args: Any) -> dict[str, Any]:
        return dict(answer)

    monkeypatch.setattr(plan_tools, "_host_agent_plan_call", routed)
    assert await _approve(env, user_commands.issue("p-lead", "telegram", "開始", TG)) == answer
    (row,) = change_gate.audit().recent()
    assert row["after"] == {"stage": "approved", "approvedAt": "2026-12-25T00:00:00Z"}


async def test_without_a_receipt_it_waits_for_the_user(env) -> None:
    out = await _approve(env)
    assert out["status"] == "pending_confirmation" and _meta(env)["stage"] == "in-review"
    done = await change_gate.decide(out["request_id"], True)
    assert done["status"] == "completed" and _meta(env)["stage"] == "approved"
    assert _meta(env)["approvedAt"]


@pytest.mark.parametrize("other_words", [True, False])
async def test_a_go_ahead_typed_before_other_words_came_waits_for_the_user(env, monkeypatch, other_words) -> None:
    monkeypatch.setattr(guard, "master_cached", lambda: True)
    user_commands.note_typed("p-lead", "go ahead\r")
    if other_words:
        await other_words_at_the_turn_end("p-lead")
    out = await _approve(env, "local")
    if other_words:
        assert out["status"] == "pending_confirmation" and _meta(env)["stage"] == "in-review"
        assert (await change_gate.decide(out["request_id"], True))["status"] == "completed"
    assert _meta(env)["stage"] == "approved"


async def test_turned_down_keeps_the_stage(env) -> None:
    out = await _approve(env)
    await change_gate.decide(out["request_id"], False)
    assert _meta(env)["stage"] == "in-review"


@pytest.mark.parametrize("case", ["other-pane", "expired"])
async def test_another_panes_or_an_expired_receipt_asks(env, monkeypatch, case) -> None:
    if case == "other-pane":
        rid = user_commands.issue("p-a", "telegram", "開始", TG)
    else:
        now = [1000.0]
        monkeypatch.setattr(user_commands, "_now", lambda: now[0])
        rid = user_commands.issue("p-lead", "telegram", "開始", TG)
        now[0] += user_commands.RECEIPT_TTL_S + 1
    out = await _approve(env, rid)
    assert out["status"] == "pending_confirmation" and _meta(env)["stage"] == "in-review"


async def test_a_relayed_receipt_holds_for_three_hops_not_four(env) -> None:
    rid = user_commands.issue("p-a", "telegram", "核准", TG)
    h1 = user_commands.relay(rid, "p-a", "p-b")
    h2 = user_commands.relay(h1.receipt_id, "p-b", "p-c")
    h3 = user_commands.relay(h2.receipt_id, "p-c", "p-lead")
    out = await _approve(env, h3.receipt_id)
    assert out["stage"] == "approved"
    assert isinstance(user_commands.relay(h3.receipt_id, "p-lead", "p-d"), user_commands.Refusal)


async def test_stages_before_approval_need_nothing(env) -> None:
    for stage in ("draft", "abandoned"):
        out = await plan_tools.plan_update_stage("beta.html", stage, ctx=None, workspace_path=str(env["ws"]))
        assert out["stage"] == stage and change_gate.requests.pending() == []


async def test_skipping_ahead_to_in_progress_or_done_is_approving_too(env) -> None:
    """M3: in-review → in-progress/done crosses the approval gate as well."""
    for stage in ("in-progress", "done"):
        out = await plan_tools.plan_update_stage("beta.html", stage, ctx=None, workspace_path=str(env["ws"]))
        assert out["status"] == "pending_confirmation" and _meta(env)["stage"] == "in-review"


async def test_moving_on_after_approval_needs_nothing(env) -> None:
    await change_gate.decide((await _approve(env))["request_id"], True)
    out = await plan_tools.plan_update_stage("beta.html", "in-progress", ctx=None, workspace_path=str(env["ws"]))
    assert out["stage"] == "in-progress"


async def test_creating_a_plan_already_approved_waits_for_the_user(env) -> None:
    out = await plan_tools.plan_create("Gamma", "o", [], ctx=None, workspace_path=str(env["ws"]), stage="approved")
    assert out["status"] == "pending_confirmation"
    assert not list((env["ws"] / ".agent-team/plans").glob("gamma*"))
    out = await plan_tools.plan_create("Eta", "o", [], ctx=None, workspace_path=str(env["ws"]), stage="in-progress")
    assert out["status"] == "pending_confirmation"
    draft = await plan_tools.plan_create("Delta", "o", [], ctx=None, workspace_path=str(env["ws"]))
    assert draft["stage"] == "draft"
    # A report of finished work starts at "done": there is nothing to approve.
    report = await plan_tools.plan_create("Report", "o", [], ctx=None, workspace_path=str(env["ws"]), stage="done")
    assert report["stage"] == "done"


async def test_a_host_token_caller_is_gated_like_any_agent(env) -> None:
    """M3: a CLI config without a pane id calls with the host token."""
    env["caller"]["now"] = mcp._Caller(kind="host")
    out = await _approve(env)
    assert out["status"] == "pending_confirmation" and _meta(env)["stage"] == "in-review"


async def test_a_report_created_done_cannot_be_reopened_as_approved(env) -> None:
    """A plan at "done" may never have been approved: back to approved or
    in-progress is approving it."""
    report = await plan_tools.plan_create("Report", "o", [], ctx=None, workspace_path=str(env["ws"]), stage="done")
    for stage in ("approved", "in-progress"):
        out = await plan_tools.plan_update_stage(report["rel_path"].rsplit("/", 1)[-1], stage, ctx=None,
                                                 workspace_path=str(env["ws"]))
        assert out["status"] == "pending_confirmation"


async def test_an_agent_putting_a_plan_up_for_review_tells_the_user(env, monkeypatch) -> None:
    import asyncio

    import agent_team_backend.channels as channels_pkg

    (env["ws"] / ".agent-team/plans/beta.html").write_text(_plan("draft"), encoding="utf-8")
    told: list[tuple[str, str, str]] = []

    class Manager:
        async def notify_plan_in_review(self, pane_id, *, title, summary, html, stem):
            told.append((pane_id, title, stem))
            return 1

    monkeypatch.setattr(channels_pkg, "get_manager", lambda: Manager())
    await plan_tools.plan_update_stage("beta.html", "in-review", ctx=None, workspace_path=str(env["ws"]))
    for _ in range(50):
        if told:
            break
        await asyncio.sleep(0.02)
    assert told == [("p-lead", "Beta", "beta")] and _meta(env)["stage"] == "in-review"
    # Any other stage says nothing.
    await plan_tools.plan_update_stage("beta.html", "draft", ctx=None, workspace_path=str(env["ws"]))
    await asyncio.sleep(0.1)
    assert len(told) == 1


async def test_the_same_entry_into_review_is_told_once(env, monkeypatch) -> None:
    import asyncio

    import agent_team_backend.channels as channels_pkg

    (env["ws"] / ".agent-team/plans/beta.html").write_text(_plan("draft"), encoding="utf-8")
    told: list[str] = []

    class Manager:
        async def notify_plan_in_review(self, pane_id, *, title, summary, html, stem):
            told.append(stem)
            return 1

    async def settle() -> None:
        for _ in range(20):
            await asyncio.sleep(0.02)

    monkeypatch.setattr(channels_pkg, "get_manager", lambda: Manager())
    for _ in range(3):  # an agent repeating itself: still the one entry into review
        await plan_tools.plan_update_stage("beta.html", "in-review", ctx=None, workspace_path=str(env["ws"]))
    await settle()
    assert told == ["beta"]
    # Back to draft and up for review again is a new entry.
    await plan_tools.plan_update_stage("beta.html", "draft", ctx=None, workspace_path=str(env["ws"]))
    await plan_tools.plan_update_stage("beta.html", "in-review", ctx=None, workspace_path=str(env["ws"]))
    await settle()
    assert told == ["beta", "beta"]
