"""rich.history full with tool_id: one call's output read whole.

A step's output is capped (ENTRY_OUTPUT_MAX_CHARS) in every page and live
event; the Formatted view's "show full output" asks for that call's output
uncut, found by its turn and its tool id, from the whole-log fold and from the
span read, even when the turn's step budget left the step out of the page.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent_team_backend import app, login_panes
from agent_team_backend.cli_vendors.claude import ClaudeLogReader
from agent_team_backend.log_readers.base import ENTRY_OUTPUT_MAX_CHARS, FULL_OUTPUT

BIG = "line\n" * (ENTRY_OUTPUT_MAX_CHARS // 5 + 100)


class _WholeLog(ClaudeLogReader):
    activity_spans = False


def _write(path: Path) -> None:
    ts = "2026-12-16T01:00:00Z"
    recs = [
        {"type": "user", "timestamp": ts, "message": {"content": "run the suite"}},
        {"type": "assistant", "timestamp": ts, "message": {"stop_reason": "tool_use", "content": [
            {"type": "tool_use", "id": "big", "name": "Bash", "input": {"command": "pnpm test"}}]}},
        {"type": "user", "timestamp": ts, "message": {"content": [
            {"type": "tool_result", "tool_use_id": "big", "content": BIG}]}},
    ]
    # Enough later output to push the first step past the turn's step budget.
    for n in range(6):
        recs += [
            {"type": "assistant", "timestamp": ts, "message": {"stop_reason": "tool_use", "content": [
                {"type": "tool_use", "id": f"t{n}", "name": "Bash", "input": {"command": f"echo {n}"}}]}},
            {"type": "user", "timestamp": ts, "message": {"content": [
                {"type": "tool_result", "tool_use_id": f"t{n}", "content": "o" * ENTRY_OUTPUT_MAX_CHARS}]}},
        ]
    recs.append({"type": "assistant", "timestamp": ts, "message": {
        "stop_reason": "end_turn", "content": [{"type": "text", "text": "done"}]}})
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in recs), encoding="utf-8")


@pytest.fixture()
def log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "projects" / "-tmp-demo" / "sess-1.jsonl"
    _write(path)
    monkeypatch.setattr(app, "_live_scans", {(str(tmp_path), "sess-1"): {
        "vendor": "claude", "session_id": "sess-1", "session_file": str(path), "panes": {"pane-c"},
    }})
    app._history_cache.clear()
    login_panes._reset_for_test()
    return path


@pytest.mark.parametrize("reader", [ClaudeLogReader(), _WholeLog()], ids=["spans", "whole"])
async def test_a_calls_output_is_read_whole_by_its_tool_id(
    log: Path, monkeypatch: pytest.MonkeyPatch, reader: ClaudeLogReader,
) -> None:
    monkeypatch.setattr(app, "_readers", [reader])
    page = await app.scan_session_history(pane_id="pane-c")
    turn = page["turns"][-1]
    # The page leaves the first step out (budget) and caps every output.
    assert turn.get("steps_dropped")
    assert all(len(s.get("output", "")) <= ENTRY_OUTPUT_MAX_CHARS for s in turn["steps"])

    reply = await app.scan_session_history(
        pane_id="pane-c", full=True, index=turn["index"], started_at=turn["started_at"],
        prompt=turn["prompt"], tool_id="big",
    )
    assert reply["ok"] is True
    assert reply["reply"].strip() == BIG.strip() and len(reply["reply"]) > ENTRY_OUTPUT_MAX_CHARS
    # In segments, with its whole length.
    seg = await app.scan_session_history(
        pane_id="pane-c", full=True, index=turn["index"], prompt=turn["prompt"], tool_id="big", offset=0,
    )
    assert seg["total"] == len(reply["reply"]) and seg["offset"] == 0
    assert await app.scan_session_history(
        pane_id="pane-c", full=True, index=turn["index"], prompt=turn["prompt"], tool_id="nope",
    ) == {"ok": False, "error": "step-missing"}
    # The switch is back off after the read.
    assert FULL_OUTPUT.get() is False
