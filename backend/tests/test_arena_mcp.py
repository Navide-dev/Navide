"""cli_multi_ask (Ask several, plan c2c210 P5): a pane asks 2-4 panes one
question as itself, through its own window, and reads back its own runs."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging, app, arena, arena_answers
from agent_team_backend.mcp_server import arena_tools
from agent_team_backend.mcp_server import server as core
from agent_team_backend.mcp_server import wiring as plan_mcp_wiring

pytestmark = pytest.mark.asyncio


class Ledger:
    enabled = True

    def report(self, by: str, **_: Any) -> dict[str, Any]:
        return {"groups": []}


@pytest.fixture
def ws(tmp_path: Path) -> str:
    return str(tmp_path / "proj")


@pytest.fixture(autouse=True)
def panes(ws: str, monkeypatch: pytest.MonkeyPatch) -> Any:
    Path(ws).mkdir()
    window = SimpleNamespace(navide_window=True, ui_bus_ready=True, window_id="w1", dead=False)
    agent_messaging._reset_for_test()
    arena_answers._reset_for_test()
    for pane_id, name, agent in (("me", "asker", "claude"), ("p2", "helper", "codex"), ("t1", "shell", "terminal")):
        agent_messaging.register(pane_id, name, ws, agent_key=agent, owner=window)
    agent_messaging.register("far", "faraway", ws + "-other", agent_key="claude", owner=window)
    monkeypatch.setattr(app, "cost_ledger", Ledger(), raising=False)
    monkeypatch.setattr(app, "pane_activity_listeners", [])
    monkeypatch.setattr(app, "hook_reply_listeners", [])
    monkeypatch.setattr(app.cli_profiles_store, "list", lambda: {"profiles": [], "defaults": {}, "defaultNames": {}})
    asked: list[tuple[str, dict[str, Any]]] = []

    async def window_request(session: Any, action: str, args: Any, caller: Any, **_: Any) -> dict[str, Any]:
        assert session is window and caller.pane_id == "me"
        asked.append((action, args))
        return {"ok": True, "result": {"dispatched": True}}

    monkeypatch.setattr(core, "_window_request", window_request)
    yield asked
    agent_messaging._reset_for_test()
    arena_answers._reset_for_test()


def _ctx(pane_id: str) -> Any:
    params = {"pane": pane_id, "t": plan_mcp_wiring.caller_token(pane_id)}
    return SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(query_params=params)))


async def test_asks_as_the_calling_pane_through_its_own_window(ws: str, panes: list[Any]) -> None:
    out = await arena_tools.cli_multi_ask(
        _ctx("me"), question="Which DB?", answerers=[{"pane": "helper"}, {"agent": "claude", "model": "m"}],
    )
    assert out["ok"] is True and out["state"] == "running" and "estimate" in out
    run = arena.load_run(ws, out["run_id"])
    assert run["source_pane_id"] == "me"
    assert [(c["pane_id"], c["owned"]) for c in run["candidates"]] == [("p2", False), ("", True)]
    assert panes == [("ui.arena.dispatchAnswerRun", {"workspace_path": ws, "run_id": out["run_id"], "sender": "asker"})]


async def test_reads_back_its_own_runs_only_and_waits_for_the_answers(ws: str) -> None:
    out = await arena_tools.cli_multi_ask(_ctx("me"), question="q", answerers=[{"pane": "helper"}, {"agent": "claude"}])
    rid = out["run_id"]
    other = await arena_tools.cli_multi_ask(_ctx("p2"), run_id=rid)
    assert other["ok"] is False and other["error_code"] == "not-your-run"
    arena_answers.arm(ws, rid, "A", "p2", Ledger())
    arena_answers.arm(ws, rid, "B", "new-pane", Ledger())
    arena_answers.on_hook_reply("p2", "Postgres", False)
    arena_answers.on_hook_reply("new-pane", "SQLite", False)
    mine = await arena_tools.cli_multi_ask(_ctx("me"), run_id=rid, wait_s=5)
    assert mine["state"] == "answered"
    assert [(a["id"], a["answer"], a["borrowed"]) for a in mine["answers"]] == [("A", "Postgres", True), ("B", "SQLite", False)]


async def test_refuses_itself_other_workspaces_terminals_and_a_bad_lineup(ws: str, panes: list[Any]) -> None:
    ask = arena_tools.cli_multi_ask
    assert (await ask(_ctx("me"), question="q", answerers=[{"pane": "asker"}, {"agent": "codex"}]))["error_code"] == "self-answer"
    assert (await ask(_ctx("me"), question="q", answerers=[{"pane": "shell"}, {"agent": "codex"}]))["error_code"] == "terminal-pane"
    far = await ask(_ctx("me"), question="q", answerers=[{"pane": "proj-other/faraway"}, {"agent": "codex"}])
    assert far["ok"] is False
    assert (await ask(_ctx("me"), question="q", answerers=[{"agent": "codex"}]))["error_code"] == "bad-answerers"
    assert (await ask(_ctx("me"), question="  ", answerers=[{"agent": "codex"}, {"agent": "claude"}]))["error_code"] == "bad-question"
    assert panes == []
    assert arena.list_runs(ws) == []


async def test_a_budget_the_caller_set_refuses_an_estimate_above_it(ws: str, panes: list[Any]) -> None:
    out = await arena_tools.cli_multi_ask(
        _ctx("me"), question="q" * 2000, answerers=[{"agent": "claude", "model": "claude-opus-5-5"}] * 2,
        budget_usd=0.0001,
    )
    assert out["ok"] is False and out["error_code"] == "over-budget" and out["estimate"]["total_usd"] > 0.0001
    assert panes == [] and arena.list_runs(ws) == []


async def test_a_window_that_does_not_take_the_run_fails_its_answerers(ws: str, monkeypatch: pytest.MonkeyPatch) -> None:
    async def refusing(*_: Any, **__: Any) -> dict[str, Any]:
        return {"ok": False, "error": "Ask several is switched off in Settings"}

    monkeypatch.setattr(core, "_window_request", refusing)
    out = await arena_tools.cli_multi_ask(_ctx("me"), question="q", answerers=[{"agent": "claude"}, {"agent": "codex"}])
    assert out["ok"] is False and out["error_code"] == "dispatch-failed" and "switched off" in out["error"]
    run = arena.load_run(ws, out["run_id"])
    assert [c["status"] for c in run["candidates"]] == ["failed", "failed"] and run["state"] == "answered"


async def test_the_dispatch_action_is_refused_through_ui_invoke() -> None:
    assert core._DEDICATED_CLOSE_ACTIONS["ui.arena.dispatchAnswerRun"] == "cli_multi_ask"
