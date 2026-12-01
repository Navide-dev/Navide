"""Ask several, P3: judge votes, merged answers, compare rows, user votes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from agent_team_backend import app, arena, arena_answers, arena_review


class Ledger:
    enabled = True

    def report(self, by: str, **_: Any) -> dict[str, Any]:
        return {"groups": []}


@pytest.fixture(autouse=True)
def _clean(monkeypatch: pytest.MonkeyPatch) -> Any:
    arena_answers._reset_for_test()
    monkeypatch.setattr(app, "pane_activity_listeners", [])
    monkeypatch.setattr(app, "hook_reply_listeners", [])
    monkeypatch.setattr(app, "cost_ledger", Ledger(), raising=False)
    yield
    arena_answers._reset_for_test()


def _answered(ws: Path, texts: dict[str, str]) -> dict[str, Any]:
    run = arena.start_answer_run(str(ws), "Which DB?", [{"agent": "claude"} for _ in texts])
    for cid, text in texts.items():
        arena_answers.arm(str(ws), run["id"], cid, f"p-{cid}", Ledger())
        arena_answers.on_hook_reply(f"p-{cid}", text, False)
    return arena.load_run(str(ws), run["id"])


def test_judge_sees_shuffled_anonymous_answers_and_its_vote_maps_back(tmp_path: Path) -> None:
    run = _answered(tmp_path, {"A": "Use Postgres.", "B": "Use SQLite.", "C": "Use Mongo."})
    started = arena_review.start_judge(str(tmp_path), run["id"], {"agent": "claude", "model": "m"})
    judge = arena.answer_slot(started["run"], started["slot"])
    assert started["slot"] == "J1" and sorted(judge["order"]) == ["A", "B", "C"]
    prompt = started["prompt"]
    assert "VOTE: <number>" in prompt and "Answer 3:" in prompt
    for cid in ("A", "B", "C"):
        assert f"[{cid}]" not in prompt  # no source labels for a judge
    position = judge["order"].index("B") + 1
    arena_answers.arm(str(tmp_path), run["id"], "J1", "p-judge", Ledger())
    arena_answers.on_hook_reply("p-judge", f"Some preamble\nVOTE: {position}\nSmall and simple.", False)
    judge = arena.answer_slot(arena.load_run(str(tmp_path), run["id"]), "J1")
    assert judge["status"] == "done" and judge["vote"] == "B"
    assert judge["reason"] == "Some preamble\nSmall and simple."


def test_judge_needs_two_finished_answers_and_a_vote_out_of_range_is_no_vote(tmp_path: Path) -> None:
    run = arena.start_answer_run(str(tmp_path), "q", [{"agent": "claude"}, {"agent": "codex"}])
    with pytest.raises(arena.ArenaError):
        arena_review.start_judge(str(tmp_path), run["id"], {"agent": "claude"})
    assert arena_review.parse_vote("**VOTE: 9** nope", ["A", "B"])[0] == ""
    assert arena_review.parse_vote("vote：2", ["A", "B"]) == ("B", "")
    assert arena_review.parse_vote("I like the first", ["A", "B"]) == ("", "I like the first")


def test_merges_keep_earlier_versions_and_label_sources(tmp_path: Path) -> None:
    run = _answered(tmp_path, {"A": "Plan A", "B": "Plan B"})
    first = arena_review.start_merge(str(tmp_path), run["id"], {"agent": "codex"}, "Take A, add B's rollback")
    assert first["slot"] == "M1" and "[A]:" in first["prompt"] and "Take A, add B's rollback" in first["prompt"]
    arena_answers.arm(str(tmp_path), run["id"], "M1", "p-m", Ledger())
    arena_answers.on_hook_reply("p-m", "[A] plan, [B] rollback", False)
    second = arena_review.start_merge(str(tmp_path), run["id"], {"agent": "codex", "pane_id": "p-m"}, "Shorter")
    saved = arena.load_run(str(tmp_path), run["id"])
    assert [m["id"] for m in saved["merges"]] == ["M1", "M2"]
    assert saved["merges"][0]["answer"] == "[A] plan, [B] rollback"
    assert saved["merges"][1]["owned"] is False and second["slot"] == "M2"


def test_compare_rows_and_votes_persist_and_records_stay_valid(tmp_path: Path) -> None:
    run = _answered(tmp_path, {"A": "x", "B": "y"})
    arena.save_compare_rows(str(tmp_path), run["id"], [
        {"label": "Rollback", "cells": {"A": "none", "B": "script", "Z": "ignored"}},
    ])
    arena.update_candidate(str(tmp_path), run["id"], "B", {"vote": True})
    saved = arena.load_run(str(tmp_path), run["id"])
    assert saved["compare_rows"] == [{"label": "Rollback", "cells": {"A": "none", "B": "script"}}]
    assert [c["vote"] for c in saved["candidates"]] == [False, True]
    with pytest.raises(arena.ArenaError):
        arena.save_compare_rows(str(tmp_path), run["id"], [{}] * (arena.MAX_COMPARE_ROWS + 1))


def test_a_judge_vote_rewritten_to_a_missing_answer_invalidates_the_record(tmp_path: Path) -> None:
    import json

    run = _answered(tmp_path, {"A": "x", "B": "y"})
    arena_review.start_judge(str(tmp_path), run["id"], {"agent": "claude"})
    path = tmp_path / ".agent-team" / "arena" / f"{run['id']}.json"
    data = json.loads(path.read_text("utf-8"))
    data["judges"][0]["vote"] = "D"
    path.write_text(json.dumps(data), "utf-8")
    with pytest.raises(arena.ArenaError):
        arena.load_run(str(tmp_path), run["id"])
