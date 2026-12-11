"""acp_handoff: an ACP pane's turns, kept from its structured messages, for the
handoff of a CLI switch."""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_team_backend import acp_handoff, acp_ws, cli_handoff, pty_registry
from agent_team_backend.acp_sessions import AcpSessionService

FAKE_AGENT = Path(__file__).with_name("fake_acp_agent.py")


def _session() -> SimpleNamespace:
    return SimpleNamespace(turns=[], turn_text=[], transcript_path=None)


def test_a_turn_keeps_its_prompt_reply_and_tool_calls_but_no_output() -> None:
    s = _session()
    acp_handoff.begin_turn(s, "fix the login bug")
    acp_handoff.note_update(s, {"sessionUpdate": "tool_call", "toolCallId": "t1", "title": "Edit auth.py",
                                "rawInput": {"file_path": "src/auth.py"}, "locations": [{"path": "src/auth.py"}]})
    acp_handoff.note_update(s, {"sessionUpdate": "tool_call_update", "toolCallId": "t1",
                                "locations": [{"path": "src/session.py", "line": 3}],
                                "content": [{"type": "content", "content": {"type": "text", "text": "SECRET OUTPUT"}}]})
    acp_handoff.note_update(s, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "x"}})
    s.turn_text = ["Fixed ", "it."]
    acp_handoff.end_turn(s)

    assert len(s.turns) == 1
    turn = s.turns[0]
    assert (turn["prompt"], turn["reply"]) == ("fix the login bug", "Fixed it.")
    assert turn["steps"] == [{"kind": "tool_call", "tool_call_id": "t1", "title": "Edit auth.py",
                              "input": json.dumps({"file_path": "src/auth.py"}),
                              "paths": ["src/auth.py", "src/session.py"]}]
    assert "SECRET OUTPUT" not in json.dumps(s.turns)


def test_only_the_last_turns_are_kept() -> None:
    s = _session()
    for i in range(acp_handoff.TURNS_KEPT + 5):
        acp_handoff.begin_turn(s, f"p{i}")
    assert len(s.turns) == acp_handoff.TURNS_KEPT
    assert s.turns[0]["prompt"] == "p5"


def test_an_update_before_any_turn_or_without_an_id_is_ignored() -> None:
    s = _session()
    acp_handoff.note_update(s, {"sessionUpdate": "tool_call", "toolCallId": "t1", "title": "x"})
    assert s.turns == []
    acp_handoff.begin_turn(s, "p")
    acp_handoff.note_update(s, {"sessionUpdate": "tool_call_update", "locations": [{"path": "a"}]})
    assert s.turns[0]["steps"] == []


def test_sources_feed_cli_handoff_files_and_turns(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    s = _session()
    s.transcript_path = tmp_path / "acp.log"
    acp_handoff.begin_turn(s, "refactor")
    acp_handoff.note_update(s, {"sessionUpdate": "tool_call", "toolCallId": "t1", "title": "Write",
                                "locations": [{"path": "/w/a.py"}, {"path": "/w/b.py"}]})
    s.turn_text = ["Done."]
    acp_handoff.end_turn(s)
    monkeypatch.setattr(acp_ws, "session_for_pane", lambda pane_id: s if pane_id == "acp-1" else None)

    found = acp_handoff.sources("acp-1")
    assert found is not None
    turns, path = found
    assert path == str(tmp_path / "acp.log")
    assert cli_handoff.files_touched(turns) == ["/w/b.py", "/w/a.py"]
    text = cli_handoff.render(cli_handoff.HandoffSources(name="p", old_label="A", new_label="B", turns=turns),
                              full=True)
    assert "1. Asked: refactor" in text and "Answered: Done." in text
    assert acp_handoff.sources("tui-1") is None


def test_sources_never_raise(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(_pane_id: str) -> None:
        raise RuntimeError("service broken")

    monkeypatch.setattr(acp_ws, "session_for_pane", boom)
    assert acp_handoff.sources("p") is None


def test_sources_never_start_the_service(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(acp_ws, "_SERVICE", None)
    assert acp_handoff.sources("tui") is None
    assert acp_ws._SERVICE is None


async def test_a_real_turn_is_recorded(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(pty_registry, "register", lambda pid, argv: None)
    monkeypatch.setattr(pty_registry, "unregister", lambda pid: None)

    async def emit(_event: dict) -> None:
        return None

    svc = AcpSessionService(emit=emit)
    try:
        session = await svc.create(pane_id="p1", agent_key="fake",
                                   argv=[sys.executable, str(FAKE_AGENT), "reply"], cwd=str(tmp_path))
        await svc.prompt(session.id, "hi")
        deadline = time.monotonic() + 10
        while not (session.turns and session.turns[-1]["reply"]) or session.state != "idle":
            assert time.monotonic() < deadline, "turn not recorded in time"
            await asyncio.sleep(0.01)
        assert session.turns == [{"prompt": "hi", "prompt_full": "hi", "reply": "Hello, world", "steps": []}]
    finally:
        await svc.kill_all()


async def test_a_load_replay_records_no_turn(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # session/load replays the earlier history as session/update: none of it
    # is a turn of this pane, so the handoff record holds only the new turn.
    monkeypatch.setattr(pty_registry, "register", lambda pid, argv: None)
    monkeypatch.setattr(pty_registry, "unregister", lambda pid: None)

    async def emit(_event: dict) -> None:
        return None

    svc = AcpSessionService(emit=emit)
    try:
        session = await svc.create(pane_id="p1", agent_key="fake",
                                   argv=[sys.executable, str(FAKE_AGENT), "reply"], cwd=str(tmp_path),
                                   load_session_id="s-1")
        assert session.resumed == "load"
        assert session.turns == []
        await svc.prompt(session.id, "hi")
        deadline = time.monotonic() + 10
        while not (session.turns and session.turns[-1]["reply"]) or session.state != "idle":
            assert time.monotonic() < deadline, "turn not recorded in time"
            await asyncio.sleep(0.01)
        assert session.turns == [{"prompt": "hi", "prompt_full": "hi", "reply": "Hello, world", "steps": []}]
    finally:
        await svc.kill_all()
