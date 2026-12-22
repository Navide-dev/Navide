"""What made a CLI take a turn: the category of each prompt, and the readers carrying it."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent_team_backend import turn_origin
from agent_team_backend.cli_vendors.claude import ClaudeLogReader
from agent_team_backend.cli_vendors.grok import GrokLogReader

KEY = "0f0e0d0c-aaaa-bbbb-cccc-000000000001:3068"
PASTED = '<pasted_content id="a1">\n{}\n</pasted_content>'


@pytest.fixture(autouse=True)
def _clean():
    turn_origin.reset_for_tests()
    yield
    turn_origin.reset_for_tests()


def _envelope(key: str = KEY, body: str = "please do it", sender: str = "W/boss") -> str:
    return (
        f"[Navide MSG] from: {sender}\n{body}\n"
        f"（回覆方式：第一行完整寫成 ---MSG-START--- to: {sender} re: {key}，下一行起為訊息內容）"
    )


def _stop_hook(inner: str) -> str:
    return f"<task-notification>\n<summary>Stop hook feedback</summary>\n<result>\n{inner}\n</result>\n</task-notification>"


def test_a_message_handed_over_by_the_stop_hook_is_not_background_work() -> None:
    """Both arrive as a task notification; the shell says nothing about which."""
    assert turn_origin.classify(_stop_hook(_envelope()), notification=True) == "pane"
    finished = "<task-notification>\n<task-id>b1</task-id>\n<status>completed</status>\n</task-notification>"
    assert turn_origin.classify(finished, notification=True) == "background"
    assert turn_origin.classify(finished) == "background"


@pytest.mark.parametrize("wrap", [str, PASTED.format, _stop_hook])
@pytest.mark.parametrize("origin", ["chat", "schedule", "group", "pane"])
def test_a_noted_message_takes_the_senders_category(origin: str, wrap) -> None:
    turn_origin.note_message("host:mcp:ab12", origin)
    assert turn_origin.classify(wrap(_envelope("host:mcp:ab12"))) == origin


def test_an_envelope_quoted_in_the_body_does_not_decide() -> None:
    turn_origin.note_message("host:mcp:sched", "schedule")
    turn_origin.note_message("host:mcp:quoted", "chat")
    text = _envelope("host:mcp:sched", body=_envelope("host:mcp:quoted"))
    assert turn_origin.classify(text) == "schedule"


def test_the_short_id_of_a_message_with_no_reply_route_is_enough() -> None:
    turn_origin.note_message("host:mcp:0011223344556677", "schedule")
    text = "[Navide MSG] from: Navide\nwake up\n（呼叫方沒有回信管道；訊息 44556677）"
    assert turn_origin.classify(text) == "schedule"


def test_unnoted_messages_are_told_by_their_key_or_left_unclassified() -> None:
    assert turn_origin.classify(_envelope()) == "pane"
    assert turn_origin.classify(_envelope("host:mcp:ff")) == ""
    assert turn_origin.classify("[Navide MSG] from: W/boss\nno hint") == ""
    assert turn_origin.classify("[Navide MSG] delivery failed") == "other"


def test_text_navide_typed_is_not_the_users() -> None:
    task = "Review the branch and\nreport every finding with its file and line, then stop. " * 3
    turn_origin.note_injected(task, "pane")
    turn_origin.note_injected("\x1b[200~" + task[:200])  # the window typing it
    assert turn_origin.classify(PASTED.format(task)) == "pane"
    assert turn_origin.classify(task) == "pane"  # a second reader of the same log
    turn_origin.note_injected("continue")
    assert turn_origin.classify("continue") == "other"
    assert turn_origin.classify("continue with the tests") == "typed"


def test_an_injected_text_typed_again_later_is_the_users(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [1000.0]
    monkeypatch.setattr(turn_origin.time, "monotonic", lambda: now[0])
    turn_origin.note_injected("continue")
    assert turn_origin.classify("continue") == "other"
    now[0] += 61
    assert turn_origin.classify("continue") == "typed"


def test_notes_are_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(turn_origin, "_NOTES_MAX", 3)
    for i in range(9):
        turn_origin.note_message(f"k{i}", "chat")
        turn_origin.note_injected(f"text {i}")
    assert len(turn_origin._messages) == len(turn_origin._injected) == 3


# ── readers ────────────────────────────────────────────────────────────────


def _user(content, **extra) -> dict:
    return {"type": "user", "message": {"role": "user", "content": content}, **extra}


def _reply(n: int) -> dict:
    return {
        "type": "assistant", "requestId": f"r{n}", "timestamp": "2026-12-01T00:00:00Z",
        "message": {"id": f"m{n}", "model": "claude-opus-5-5", "role": "assistant",
                    "content": [{"type": "text", "text": "ok"}],
                    "usage": {"input_tokens": 1, "output_tokens": 1}},
    }


def _write(path: Path, records: list[dict], mode: str = "w") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open(mode) as fh:
        fh.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in records)


def _queued(prompt: str, kind: str) -> dict:
    return {"type": "attachment", "attachment": {
        "type": "queued_command", "prompt": prompt, "origin": {"kind": kind}}}


def test_claude_calls_carry_the_prompt_they_answer(tmp_path: Path) -> None:
    log = tmp_path / "-w" / "s.jsonl"
    _write(log, [
        _user("hello", origin={"kind": "human"}), _reply(1),
        _user([{"type": "tool_result", "content": "x"}], toolUseResult={}), _reply(2),
        _user("reminder", isMeta=True), _reply(3),
        _queued(_envelope(), "human"), _reply(4),
        _queued("<task-notification>\n<task-id>b</task-id>", "task-notification"), _reply(5),
        {"type": "attachment", "attachment": {"type": "hook_additional_context", "hookEvent": "PostToolUse",
                                              "content": ["note"]}}, _reply(6),
        {"type": "attachment", "attachment": {"type": "hook_additional_context", "hookEvent": "Stop",
                                              "content": [_envelope()]}}, _reply(7),
        _user("This session is being continued from a previous conversation", isCompactSummary=True), _reply(8),
    ])
    events = ClaudeLogReader().parse_incremental(log, {}).events
    assert [e.origin for e in events] == [
        "typed", "typed", "typed", "pane", "background", "background", "pane", "pane"]


def test_claude_origin_survives_between_reads(tmp_path: Path) -> None:
    log = tmp_path / "-w" / "s.jsonl"
    _write(log, [_user(_envelope())])
    reader = ClaudeLogReader()
    checkpoint = json.loads(json.dumps(reader.parse_incremental(log, {}).checkpoint))
    _write(log, [_reply(1), _reply(2)], "a")
    events = reader.parse_incremental(log, checkpoint).events
    assert [e.origin for e in events] == ["pane", "pane"]
    # A call read again from the first one's checkpoint keeps it too.
    again = reader.parse_incremental(log, events[0].checkpoint).events
    assert again and {e.origin for e in again} == {"pane"}


def test_claude_without_a_known_prompt_is_unclassified(tmp_path: Path) -> None:
    """A checkpoint from before origins were tracked, in the middle of a turn."""
    log = tmp_path / "-w" / "s.jsonl"
    _write(log, [_user("hello")])
    reader = ClaudeLogReader()
    checkpoint = dict(reader.parse_incremental(log, {}).checkpoint)
    del checkpoint["origin"]
    _write(log, [_reply(1), _user("next"), _reply(2)], "a")
    assert [e.origin for e in reader.parse_incremental(log, checkpoint).events] == ["", "typed"]


def test_claude_subagent_calls_are_the_subagents(tmp_path: Path) -> None:
    log = tmp_path / "-w" / "parent" / "subagents" / "agent-1.jsonl"
    _write(log, [_user("look this up"), _reply(1)])
    assert [e.origin for e in ClaudeLogReader().parse_incremental(log, {}).events] == ["subagent"]


def test_no_prompt_text_reaches_the_event_or_its_checkpoint(tmp_path: Path) -> None:
    log = tmp_path / "-w" / "s.jsonl"
    _write(log, [_user("zebra crossing words"), _reply(1)])
    parsed = ClaudeLogReader().parse_incremental(log, {})
    assert "zebra" not in repr(parsed)


def _grok(kind: str, **update) -> dict:
    return {"timestamp": 1790000000, "method": "session/update",
            "params": {"sessionId": "g", "update": {"sessionUpdate": kind, **update}}}


def _grok_turn() -> dict:
    return _grok("turn_completed", stop_reason="end_turn",
                 usage={"inputTokens": 10, "outputTokens": 1, "totalTokens": 11, "modelCalls": 1})


def test_grok_turns_carry_the_prompt_they_answer(tmp_path: Path) -> None:
    log = tmp_path / "sessions" / "%2Fw" / "g" / "updates.jsonl"
    half = len(_envelope()) // 2
    _write(log, [
        _grok("user_message_chunk", content={"type": "text", "text": "hello"}), _grok_turn(),
        _grok("user_message_chunk", content={"type": "text", "text": _envelope()[:half]}),
        _grok("user_message_chunk", content={"type": "text", "text": _envelope()[half:]}),
        _grok("agent_message_chunk", content={"type": "text", "text": "ok"}),
    ])
    reader = GrokLogReader()
    first = reader.parse_incremental(log, {})
    _write(log, [_grok_turn(), _grok_turn()], "a")
    second = reader.parse_incremental(log, first.checkpoint)
    assert [e.origin for e in first.events + second.events] == ["typed", "pane", ""]
