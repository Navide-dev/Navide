"""cli_handoff.gather with its ACP hook: a pane that is not a running ACP pane
gets exactly the handoff sources the gather before the hook gave it, and so
does any pane when the ACP lookup fails. An ACP pane gets its own record."""

from __future__ import annotations

import asyncio
import dataclasses
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_team_backend import acp_handoff, acp_ws, cli_handoff

FIXTURE = Path(__file__).parent / "data" / "acp_unchanged_main.json"

TURNS = [{"prompt": "fix it", "reply": "done", "steps": [
    {"kind": "tool_call", "input": json.dumps({"file_path": "/w/a.py"})}]}]


def _main_gather():
    """gather as it was before the ACP hook (the fixture's copy of it), run in
    cli_handoff's own namespace."""
    entry = next(e for e in json.loads(FIXTURE.read_text(encoding="utf-8"))
                 if e["file"].endswith("cli_handoff.py") and e["function"] == "gather")
    ns = dict(vars(cli_handoff))
    exec(compile(entry["main"], "main-gather", "exec"), ns)  # noqa: S102 - our own fixture text
    return ns["gather"]


@pytest.fixture
def stubs(monkeypatch: pytest.MonkeyPatch):
    from agent_team_backend import app, spawn_history

    state = {"history": {"ok": True, "turns": TURNS}}

    async def history(**_kw):
        return state["history"]

    class Log:
        def history(self, names, limit):
            return ([
                {"sender": "boss", "recipient": "P", "status": "delivered", "content": "status?", "created_at": 1},
                {"sender": "P", "recipient": "x", "status": "delivered", "content": "hi", "created_at": 2},
            ], None)

    monkeypatch.setattr(app, "scan_session_history", history)
    monkeypatch.setattr(app, "agent_message_log", Log())
    monkeypatch.setattr(spawn_history, "read_pane_transcript", lambda ws, ak, pid, mb: ("screen TAIL", False))
    monkeypatch.setattr(cli_handoff, "_session_path", lambda pane_id: "/logs/session.jsonl")
    return state


def _both(**kw):
    kw = {"name": "P", "workspace": "/w", "agent_key": "claude", "old_label": "Claude Code",
          "new_label": "Codex", "note": "my note", **kw}
    main = asyncio.run(_main_gather()(**kw))
    now = asyncio.run(cli_handoff.gather(**kw))
    return dataclasses.asdict(main), dataclasses.asdict(now)


@pytest.mark.parametrize("history", [{"ok": True, "turns": TURNS}, {"ok": False, "error": "no-session"}],
                         ids=["conversation-log", "terminal-transcript"])
def test_a_terminal_pane_gets_the_same_sources_field_by_field(stubs, monkeypatch, history) -> None:
    monkeypatch.setattr(acp_ws, "_SERVICE", None)
    stubs["history"] = history
    main, now = _both(pane_id="tui-1")
    assert now == main
    assert acp_ws._SERVICE is None


def test_a_failing_acp_lookup_falls_back_to_the_terminal_path(stubs, monkeypatch) -> None:
    def boom(_pane_id: str):
        raise RuntimeError("ACP service broken")

    monkeypatch.setattr(acp_ws, "session_for_pane", boom)
    main, now = _both(pane_id="p1")
    assert now == main


def test_an_acp_pane_hands_over_its_structured_record(stubs, monkeypatch, tmp_path) -> None:
    stubs["history"] = {"ok": False, "error": "no-session"}
    session = SimpleNamespace(turns=[], turn_text=[], transcript_path=tmp_path / "acp.log")
    acp_handoff.begin_turn(session, "add tests")
    acp_handoff.note_update(session, {"sessionUpdate": "tool_call", "toolCallId": "t", "title": "Write",
                                      "locations": [{"path": "/w/t.py"}]})
    session.turn_text = ["Added."]
    acp_handoff.end_turn(session)
    monkeypatch.setattr(acp_ws, "session_for_pane", lambda pane_id: session if pane_id == "acp-1" else None)

    src = asyncio.run(cli_handoff.gather(pane_id="acp-1", name="P", workspace="/w", agent_key="claude",
                                         old_label="Claude Code (ACP)", new_label="Codex"))
    assert [t["prompt"] for t in src.turns] == ["add tests"]
    assert src.transcript_path == str(tmp_path / "acp.log")
    assert [r["content"] for r in src.incoming] == ["status?"]
    text = cli_handoff.render(src, full=True)
    assert "1. Asked: add tests" in text and "Answered: Added." in text and "- /w/t.py" in text
    # The screen is not used when the record has turns.
    assert "screen TAIL" not in text
