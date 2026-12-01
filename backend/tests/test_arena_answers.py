"""Model arena answer mode: one question, 2-4 panes, replies off turn ends (plan c2c210)."""

from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from agent_team_backend import app, arena, arena_answers


class FakeLedger:
    enabled = True

    def __init__(self) -> None:
        self.tokens: dict[str, int] = {}

    def report(self, by: str, **filters: Any) -> dict[str, Any]:
        assert by == "pane"
        n = self.tokens.get(filters.get("pane", ""), 0)
        return {"groups": [{"input": n, "output": 0}]}


@pytest.fixture(autouse=True)
def _clean(monkeypatch: pytest.MonkeyPatch) -> Any:
    arena_answers._reset_for_test()
    monkeypatch.setattr(app, "pane_activity_listeners", [])
    monkeypatch.setattr(app, "hook_reply_listeners", [])
    ledger = FakeLedger()
    monkeypatch.setattr(app, "cost_ledger", ledger, raising=False)
    yield ledger
    arena_answers._reset_for_test()


@pytest.fixture()
def ws(tmp_path: Path) -> Path:
    folder = tmp_path / "proj"
    folder.mkdir()
    return folder


THREE = [
    {"agent": "claude", "model": "claude-opus-5-5"},
    {"agent": "codex", "model": ""},
    {"agent": "claude", "pane_id": "pane-mine"},
]


def _log_end(text: str, wall: float | None = None) -> dict[str, Any]:
    return {"event_type": "turn_complete", "source": "log", "text": text,
            "event_wall": time.time() if wall is None else wall}


def test_start_records_answer_run_without_git(ws: Path) -> None:
    run = arena.start_answer_run(str(ws), "How should passkeys be stored?", THREE)
    assert run["mode"] == "answer" and run["state"] == "running"
    assert [c["id"] for c in run["candidates"]] == ["A", "B", "C"]
    assert [c["owned"] for c in run["candidates"]] == [True, True, False]
    assert run["candidates"][2]["pane_id"] == "pane-mine"
    assert all(c["status"] == "queued" for c in run["candidates"])
    assert "base_sha" not in run and "worktree" not in run["candidates"][0]
    assert not (ws / ".git").exists() and not (ws / ".agent-team" / "worktrees").exists()
    assert arena.load_run(str(ws), run["id"])["task"] == "How should passkeys be stored?"
    assert [r["id"] for r in arena.list_runs(str(ws))] == [run["id"]]


def test_start_refuses_bad_lineups(ws: Path) -> None:
    with pytest.raises(arena.ArenaError):
        arena.start_answer_run(str(ws), "q", THREE[:1])
    with pytest.raises(arena.ArenaError):
        arena.start_answer_run(str(ws), "", THREE)
    with pytest.raises(arena.ArenaError):
        arena.start_answer_run(str(ws), "q", [{"agent": "claude", "pane_id": "p"}, {"agent": "codex", "pane_id": "p"}])
    with pytest.raises(arena.ArenaError):
        arena.start_answer_run(str(ws), "q", [{"agent": "terminal"}, {"agent": "codex"}])


def test_answers_arrive_from_hook_and_log_and_settle_run(ws: Path, _clean: FakeLedger) -> None:
    run = arena.start_answer_run(str(ws), "q", THREE)
    _clean.tokens = {"p-a": 1000, "p-b": 50, "pane-mine": 7}
    for cid, pane in (("A", "p-a"), ("B", "p-b"), ("C", "pane-mine")):
        arena_answers.arm(str(ws), run["id"], cid, pane, _clean)
    assert app.hook_reply_listeners == [arena_answers.on_hook_reply]
    _clean.tokens["p-a"] = 1600
    arena_answers.on_hook_reply("p-a", "Use a credentials table.", False)
    arena_answers.on_pane_activity("p-b", _log_end("One row per authenticator."))
    arena_answers.on_pane_activity("pane-mine", None)  # closed before answering
    saved = arena.load_run(str(ws), run["id"])
    a, b, c = saved["candidates"]
    assert (a["status"], a["answer"], a["tokens"]) == ("done", "Use a credentials table.", 600)
    assert (b["status"], b["answer"]) == ("done", "One row per authenticator.")
    assert c["status"] == "failed" and "closed" in c["error"]
    assert a["finished_at"] >= a["started_at"] > 0
    assert saved["state"] == "answered"
    assert arena_answers.armed_panes() == {}


def test_log_turn_end_from_before_the_arm_is_not_the_answer(ws: Path, _clean: FakeLedger) -> None:
    run = arena.start_answer_run(str(ws), "q", THREE[:2])
    arena_answers.arm(str(ws), run["id"], "A", "p-a", _clean)
    arena_answers.on_pane_activity("p-a", _log_end("an earlier turn", wall=time.time() - 60))
    arena_answers.on_pane_activity("p-a", {"event_type": "agent_active", "source": "log", "text": ""})
    arena_answers.on_pane_activity("p-a", _log_end("   "))
    assert arena.load_run(str(ws), run["id"])["candidates"][0]["status"] == "answering"
    arena_answers.on_pane_activity("p-a", _log_end("the answer"))
    assert arena.load_run(str(ws), run["id"])["candidates"][0]["answer"] == "the answer"


def test_a_second_turn_end_does_not_overwrite_the_answer(ws: Path, _clean: FakeLedger) -> None:
    run = arena.start_answer_run(str(ws), "q", THREE[:2])
    arena_answers.arm(str(ws), run["id"], "A", "p-a", _clean)
    arena_answers.on_hook_reply("p-a", "first", False)
    arena_answers.on_pane_activity("p-a", _log_end("first"))
    arena_answers.on_hook_reply("p-a", "a later turn", False)
    assert arena.load_run(str(ws), run["id"])["candidates"][0]["answer"] == "first"


def test_borrowed_pane_cannot_be_swapped_and_failed_candidate_cannot_rearm(ws: Path, _clean: FakeLedger) -> None:
    run = arena.start_answer_run(str(ws), "q", THREE)
    with pytest.raises(arena.ArenaError):
        arena_answers.arm(str(ws), run["id"], "C", "someone-else", _clean)
    arena_answers.fail(str(ws), run["id"], "A", "pane did not open")
    with pytest.raises(arena.ArenaError):
        arena_answers.arm(str(ws), run["id"], "A", "p-a", _clean)


def test_stop_fails_candidate_with_reason(ws: Path, _clean: FakeLedger) -> None:
    run = arena.start_answer_run(str(ws), "q", THREE[:2])
    arena_answers.arm(str(ws), run["id"], "A", "p-a", _clean)
    saved = arena_answers.fail(str(ws), run["id"], "A", "stopped", stopped="time")
    cand = saved["candidates"][0]
    assert (cand["status"], cand["stopped"]) == ("failed", "time")
    arena_answers.on_hook_reply("p-a", "too late", False)
    assert arena.load_run(str(ws), run["id"])["candidates"][0]["answer"] == ""


@pytest.mark.asyncio
async def test_status_reports_tokens_and_time_and_git_calls_are_refused(ws: Path, _clean: FakeLedger) -> None:
    run = arena.start_answer_run(str(ws), "q", THREE[:2], time_limit_min=0)
    _clean.tokens = {"p-a": 10}
    arena_answers.arm(str(ws), run["id"], "A", "p-a", _clean)
    _clean.tokens["p-a"] = 42
    status = await arena.run_status(str(ws), run["id"], _clean)
    rows = {r["id"]: r for r in status["candidates"]}
    assert rows["A"]["status"] == "answering" and rows["A"]["tokens"] == 32
    assert rows["B"]["status"] == "queued" and rows["B"]["tokens"] == 0
    for call in (arena.compare(str(ws), run["id"]), arena.merge_preview(str(ws), run["id"])):
        with pytest.raises(arena.ArenaError):
            await call
    cleaned = await arena.cleanup(str(ws), run["id"])
    assert cleaned["ok"] and cleaned["run"]["state"] == "closed"


def test_answer_record_rewritten_with_a_path_is_rejected(ws: Path) -> None:
    run = arena.start_answer_run(str(ws), "q", THREE[:2])
    path = ws / ".agent-team" / "arena" / f"{run['id']}.json"
    data = json.loads(path.read_text("utf-8"))
    data["candidates"][0]["status"] = "rm -rf"
    path.write_text(json.dumps(data), "utf-8")
    with pytest.raises(arena.ArenaError):
        arena.load_run(str(ws), run["id"])
    data["candidates"][0]["status"] = "queued"
    data["mode"] = "other"
    path.write_text(json.dumps(data), "utf-8")
    with pytest.raises(arena.ArenaError):
        arena.load_run(str(ws), run["id"])


def test_code_mode_unchanged_does_not_touch_git_in_answer_mode(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    before = subprocess.run(["git", "worktree", "list"], cwd=repo, check=True, capture_output=True, text=True).stdout
    arena.start_answer_run(str(repo), "q", THREE)
    after = subprocess.run(["git", "worktree", "list"], cwd=repo, check=True, capture_output=True, text=True).stdout
    assert before == after
