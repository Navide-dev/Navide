"""The text a Claude Stop hook carries (``last_assistant_message``) is the turn's
final assistant message — and so is the text the log reader's turn_complete
carries: `_assistant_text` of the end_turn line alone. Checked against Claude
Code 2.1.318 on 2026-11-04: a turn whose lines were text ALPHA-FIRST (tool_use)
/ tool_use Bash / end_turn BETA-LAST gave the Stop payload 'BETA-LAST'. So a
chat answered from the hook's text gets exactly the reply the log would have
brought, MSG blocks included — and neither carries a block written before the
turn's last tool call.
"""

from __future__ import annotations

import json
from pathlib import Path

from agent_team_backend.cli_vendors.claude import ClaudeLogReader


def _line(stop_reason: str, *blocks: dict) -> str:
    return json.dumps({
        "type": "assistant", "timestamp": "2026-11-04T08:49:00Z", "cwd": "/ws", "sessionId": "s",
        "message": {"role": "assistant", "stop_reason": stop_reason, "content": list(blocks)},
    }) + "\n"


def test_the_logs_turn_text_is_the_final_message_as_the_stop_hook_carries_it(tmp_path: Path) -> None:
    path = tmp_path / "s.jsonl"
    path.write_text(
        _line("tool_use", {"type": "text", "text": "---MSG-START--- to: telegram:alice\nALPHA-FIRST\n---MSG-END---"})
        + _line("tool_use", {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "echo probe-mid"}})
        + _line("end_turn", {"type": "text", "text": "BETA-LAST"}),
        encoding="utf-8",
    )
    ends = [e for e in ClaudeLogReader().parse_activity(path, set()) if e.event_type == "turn_complete"]
    assert [e.text for e in ends] == ["BETA-LAST"]


# --- an MSG block written before the turn's last words (2026-12-09) ------------------
#
# A pane wrote "---MSG-START--- to: telegram:… 已接回 ---MSG-END---", then went on and
# ended the turn with "目前待命中…". Both the Stop hook and the log's turn end carry
# only that last message, so the reply to the chat was dropped. ``text`` stays the
# final message (everything else judges it); the earlier MSG blocks ride beside it.

_EARLY_MSG = "---MSG-START--- to: telegram:alice re: k1\nback online\n---MSG-END---"


def _prompt(text: str) -> str:
    return json.dumps({
        "type": "user", "timestamp": "2026-12-09T02:38:00Z", "cwd": "/ws", "sessionId": "s",
        "message": {"role": "user", "content": text},
    }) + "\n"


def _mid_turn_msg_transcript(path: Path) -> None:
    path.write_text(
        _prompt("an earlier question")
        + _line("tool_use", {"type": "text", "text": "---MSG-START--- to: telegram:alice\nOLD-TURN\n---MSG-END---"})
        + _line("end_turn", {"type": "text", "text": "old turn done"})
        + _prompt("are you back?")
        + _line("tool_use", {"type": "text", "text": _EARLY_MSG})
        + _line("tool_use", {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "true"}})
        + _line("end_turn", {"type": "text", "text": "standing by"}),
        encoding="utf-8",
    )


def test_the_logs_turn_end_carries_the_turns_earlier_msg_blocks(tmp_path: Path) -> None:
    path = tmp_path / "s.jsonl"
    _mid_turn_msg_transcript(path)
    ends = [e for e in ClaudeLogReader().parse_activity(path, set()) if e.event_type == "turn_complete"]
    assert [e.text for e in ends] == ["old turn done", "standing by"]
    # Each turn carries its own earlier blocks, never the turn before's.
    assert "OLD-TURN" in ends[0].turn_msgs and "back online" not in ends[0].turn_msgs
    assert ends[1].turn_msgs == _EARLY_MSG


def _stamped(second: int, line: str) -> str:
    return json.dumps({**json.loads(line), "timestamp": f"2026-12-25T05:00:{second:02d}Z"}) + "\n"


def _ends(path: Path) -> list:
    return [e for e in ClaudeLogReader().parse_activity(path, set()) if e.event_type == "turn_complete"]


def test_the_earlier_messages_are_also_told_apart_with_their_own_times(tmp_path: Path) -> None:
    """Both halves of a turn end carry them; the joined text stays what it was."""
    path = tmp_path / "s.jsonl"
    second = _EARLY_MSG.replace("back online", "second")
    path.write_text(
        _stamped(1, _prompt("go"))
        + _stamped(2, _line("tool_use", {"type": "text", "text": _EARLY_MSG}))
        + _stamped(3, _line("tool_use", {"type": "text", "text": second}))
        + _stamped(4, _line("end_turn", {"type": "thinking", "thinking": ""}))
        + _stamped(5, _line("end_turn", {"type": "text", "text": "standing by"})),
        encoding="utf-8",
    )
    items = [{"text": _EARLY_MSG, "timestamp": "2026-12-25T05:00:02Z"},
             {"text": second, "timestamp": "2026-12-25T05:00:03Z"}]
    ends = _ends(path)
    assert [e.text for e in ends] == ["", "standing by"]
    assert [e.turn_msg_items for e in ends] == [items, items]
    assert [e.turn_msgs for e in ends] == [f"{_EARLY_MSG}\n\n{second}"] * 2


def test_an_interrupted_turn_s_messages_go_nowhere(tmp_path: Path) -> None:
    path = tmp_path / "s.jsonl"
    path.write_text(
        _prompt("go") + _line("tool_use", {"type": "text", "text": _EARLY_MSG})
        + _prompt("[Request interrupted by user]") + _prompt("something else")
        + _line("end_turn", {"type": "text", "text": "done"}),
        encoding="utf-8",
    )
    assert [e.turn_msg_items for e in _ends(path)] == [[]]


def test_a_message_handed_over_by_the_stop_hook_does_not_repeat_them(tmp_path: Path) -> None:
    path = tmp_path / "s.jsonl"
    path.write_text(
        _prompt("go") + _line("tool_use", {"type": "text", "text": _EARLY_MSG})
        + _line("end_turn", {"type": "text", "text": "one"})
        + _prompt("<task-notification>\n<summary>Stop hook feedback</summary>\n</task-notification>\nmore")
        + _line("end_turn", {"type": "text", "text": "two"}),
        encoding="utf-8",
    )
    assert [[m["text"] for m in e.turn_msg_items] for e in _ends(path)] == [[_EARLY_MSG], []]


def test_the_turns_earlier_msg_blocks_survive_a_read_between_polls(tmp_path: Path) -> None:
    path = tmp_path / "s.jsonl"
    _mid_turn_msg_transcript(path)
    whole = path.read_text(encoding="utf-8").splitlines(keepends=True)
    path.write_text("".join(whole[:-1]), encoding="utf-8")  # the final line not written yet
    reader, seen = ClaudeLogReader(), set()
    reader.parse_activity(path, seen)
    path.write_text("".join(whole), encoding="utf-8")
    ends = [e for e in reader.parse_activity(path, seen) if e.event_type == "turn_complete"]
    assert [e.turn_msgs for e in ends] == [_EARLY_MSG]


def test_a_stop_hook_reads_the_turns_earlier_msg_blocks_from_the_transcript(tmp_path: Path) -> None:
    from agent_team_backend.cli_vendors.claude import earlier_turn_msgs

    path = tmp_path / "s.jsonl"
    _mid_turn_msg_transcript(path)
    assert earlier_turn_msgs(path, "standing by") == _EARLY_MSG
    # The final message not written yet when the hook fires: the same answer.
    whole = path.read_text(encoding="utf-8").splitlines(keepends=True)
    path.write_text("".join(whole[:-1]), encoding="utf-8")
    assert earlier_turn_msgs(path, "standing by") == _EARLY_MSG
    assert earlier_turn_msgs(tmp_path / "missing.jsonl", "x") == ""


def test_the_walk_back_crosses_a_turn_end_written_in_two_lines(tmp_path: Path) -> None:
    """2026-12-09 11:01: a turn ended with a textless end_turn line, then the end_turn
    line with the words. The textless one is not the previous turn's end."""
    from agent_team_backend.cli_vendors.claude import earlier_turn_msgs

    path = tmp_path / "s.jsonl"
    summary = json.dumps({"type": "system", "subtype": "stop_hook_summary"}) + "\n"
    path.write_text(
        _line("tool_use", {"type": "text", "text": "---MSG-START--- to: telegram:alice\nOLD-TURN\n---MSG-END---"})
        + _line("end_turn", {"type": "text", "text": "old turn done"})
        + summary
        + _prompt("are you back?")
        + _line("tool_use", {"type": "text", "text": _EARLY_MSG})
        + _line("end_turn", {"type": "thinking", "thinking": "..."})
        + _line("end_turn", {"type": "text", "text": "standing by"}),
        encoding="utf-8",
    )
    assert earlier_turn_msgs(path, "standing by") == _EARLY_MSG
    # A previous turn that ended with no words stops the walk at its summary record.
    path.write_text(
        _line("tool_use", {"type": "text", "text": "---MSG-START--- to: telegram:alice\nOLD-TURN\n---MSG-END---"})
        + _line("end_turn", {"type": "thinking", "thinking": "..."})
        + summary
        + _prompt("next")
        + _line("end_turn", {"type": "text", "text": "standing by"}),
        encoding="utf-8",
    )
    assert earlier_turn_msgs(path, "standing by") == ""


def test_the_logs_two_line_turn_end_gives_the_held_blocks_to_the_half_with_words(tmp_path: Path) -> None:
    """Review 2026-12-09: the textless end_turn took the held MSG and the end_turn
    with the words came without it: [('', True), ('standing by', False)]."""
    path = tmp_path / "s.jsonl"
    path.write_text(
        _prompt("are you back?")
        + _line("tool_use", {"type": "text", "text": _EARLY_MSG})
        + _line("end_turn", {"type": "thinking", "thinking": "..."})
        + _line("end_turn", {"type": "text", "text": "standing by"}),
        encoding="utf-8",
    )
    ends = [e for e in ClaudeLogReader().parse_activity(path, set()) if e.event_type == "turn_complete"]
    # Carried by both halves, kept for the one with the words; the channel posts them once.
    assert [(e.text, e.turn_msgs) for e in ends] == [("", _EARLY_MSG), ("standing by", _EARLY_MSG)]


def test_a_turn_that_ends_with_no_words_still_carries_its_msg_blocks(tmp_path: Path) -> None:
    """Review 2026-12-09: MSG, tool call, a thinking-only end_turn, then the next prompt.
    The held block was dropped at that prompt: [('', ''), ('ok', '')]."""
    path = tmp_path / "s.jsonl"
    path.write_text(
        _prompt("are you back?")
        + _line("tool_use", {"type": "text", "text": _EARLY_MSG})
        + _line("tool_use", {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "true"}})
        + _line("end_turn", {"type": "thinking", "thinking": "..."})
        + _prompt("next question")
        + _line("end_turn", {"type": "text", "text": "ok"}),
        encoding="utf-8",
    )
    ends = [e for e in ClaudeLogReader().parse_activity(path, set()) if e.event_type == "turn_complete"]
    assert [(e.text, e.turn_msgs) for e in ends] == [("", _EARLY_MSG), ("ok", "")]


def test_a_stop_hook_never_brings_back_an_interrupted_turns_blocks(tmp_path: Path) -> None:
    """Review 2026-12-09: the walk back went past the prompt the turn started from,
    to an interrupted turn's MSG block; parse_activity drops it at that prompt."""
    from agent_team_backend.cli_vendors.claude import earlier_turn_msgs

    interrupt = json.dumps({
        "type": "user", "timestamp": "2026-12-09T02:37:00Z", "cwd": "/ws", "sessionId": "s",
        "message": {"role": "user", "content": [{"type": "text", "text": "[Request interrupted by user]"}]},
    }) + "\n"
    for between in (interrupt + _prompt("never mind, are you back?"), _prompt("never mind, are you back?")):
        path = tmp_path / "s.jsonl"
        path.write_text(
            _prompt("an earlier question")
            + _line("tool_use", {"type": "text", "text": "---MSG-START--- to: telegram:alice\nSTALE\n---MSG-END---"})
            + between
            + _line("end_turn", {"type": "text", "text": "standing by"}),
            encoding="utf-8",
        )
        assert earlier_turn_msgs(path, "standing by") == ""
        reader_ends = [e for e in ClaudeLogReader().parse_activity(path, set()) if e.event_type == "turn_complete"]
        assert [e.turn_msgs for e in reader_ends] == [""]


def _turn_end_records() -> str:
    return "".join(json.dumps({"type": "system", "subtype": st}) + "\n" for st in ("stop_hook_summary", "turn_duration"))


def _hook_delivery(text: str) -> str:
    """How Claude Code writes a message a Stop hook handed over (2026-12-09 transcripts)."""
    return json.dumps({
        "type": "user", "timestamp": "2026-12-09T04:19:05Z", "cwd": "/ws", "sessionId": "s",
        "message": {"role": "user", "content": f"<task-notification>\n<summary>Stop hook feedback</summary>\n</task-notification>\n{text}"},
    }) + "\n"


def test_a_message_a_stop_hook_hands_over_starts_a_new_turn_for_the_held_blocks(tmp_path: Path) -> None:
    """Review 2026-12-09: no typed prompt follows a Stop hook's delivery, so a wordless
    turn's held block rode on the next turn's end too and reached the chat twice."""
    path = tmp_path / "s.jsonl"
    path.write_text(
        _prompt("are you back?")
        + _line("tool_use", {"type": "text", "text": _EARLY_MSG})
        + _line("end_turn", {"type": "thinking", "thinking": "..."})
        + _turn_end_records()
        + _hook_delivery("[Navide MSG] the next message")
        + _line("end_turn", {"type": "text", "text": "next answer"}),
        encoding="utf-8",
    )
    ends = [e for e in ClaudeLogReader().parse_activity(path, set()) if e.event_type == "turn_complete"]
    assert [(e.text, e.turn_msgs) for e in ends] == [("", _EARLY_MSG), ("next answer", "")]


def test_a_stop_hook_never_reads_back_past_the_previous_turns_end(tmp_path: Path) -> None:
    """The next turn's Stop hook, its final message not written yet: the walk back stops
    at the previous turn's end records, not at its MSG block."""
    from agent_team_backend.cli_vendors.claude import earlier_turn_msgs

    path = tmp_path / "s.jsonl"
    path.write_text(
        _prompt("are you back?")
        + _line("tool_use", {"type": "text", "text": _EARLY_MSG})
        + _line("end_turn", {"type": "thinking", "thinking": "..."})
        + _turn_end_records()
        + _hook_delivery("[Navide MSG] the next message")
        + _line("tool_use", {"type": "tool_use", "id": "t2", "name": "Bash", "input": {"command": "true"}}),
        encoding="utf-8",
    )
    assert earlier_turn_msgs(path, "next answer") == ""


def _held_across_a_delivery(path: Path, last: str = "") -> None:
    """An MSG block, then a message a Stop hook handed over before the turn's end."""
    path.write_text(
        _prompt("are you back?")
        + _line("tool_use", {"type": "text", "text": _EARLY_MSG})
        + _hook_delivery("[Navide MSG] another pane's message")
        + (last or _line("end_turn", {"type": "text", "text": "both handled"})),
        encoding="utf-8",
    )


def test_a_block_held_when_a_stop_hook_hands_over_a_message_rides_on_the_next_turn_end(tmp_path: Path) -> None:
    """2026-12-13: a <task-notification> written before the turn's end record dropped the
    MSG block held for the chat, which then never reached Telegram."""
    path = tmp_path / "s.jsonl"
    _held_across_a_delivery(path)
    ends = [e for e in ClaudeLogReader().parse_activity(path, set()) if e.event_type == "turn_complete"]
    assert [(e.text, e.turn_msgs) for e in ends] == [("both handled", _EARLY_MSG)]


def test_a_stop_hook_reads_a_held_block_back_across_a_handed_over_message(tmp_path: Path) -> None:
    from agent_team_backend.cli_vendors.claude import earlier_turn_msgs

    path = tmp_path / "s.jsonl"
    _held_across_a_delivery(path)
    assert earlier_turn_msgs(path, "both handled") == _EARLY_MSG


def test_a_wordless_turn_end_before_a_handed_over_message_keeps_its_blocks_to_itself(tmp_path: Path) -> None:
    """No turn-end records between them: the wordless end already carried its block, so
    the next turn neither carries it again nor reads it back."""
    from agent_team_backend.cli_vendors.claude import earlier_turn_msgs

    path = tmp_path / "s.jsonl"
    path.write_text(
        _prompt("are you back?")
        + _line("tool_use", {"type": "text", "text": _EARLY_MSG})
        + _line("end_turn", {"type": "thinking", "thinking": "..."})
        + _hook_delivery("[Navide MSG] the next message")
        + _line("end_turn", {"type": "text", "text": "next answer"}),
        encoding="utf-8",
    )
    ends = [e for e in ClaudeLogReader().parse_activity(path, set()) if e.event_type == "turn_complete"]
    assert [(e.text, e.turn_msgs) for e in ends] == [("", _EARLY_MSG), ("next answer", "")]
    assert earlier_turn_msgs(path, "next answer") == ""
