"""Thinking as a Formatted-view step: Claude's thinking blocks and Codex's
reasoning items, exactly as the log keeps them — a summary when that is all
there is, a marked step with no text when the log keeps it only encrypted,
and nothing made up."""

from __future__ import annotations

from agent_team_backend.cli_vendors.claude import _assistant_entries
from agent_team_backend.cli_vendors.codex import _tool_item_entry
from agent_team_backend.log_readers.base import ENTRY_TEXT_MAX_CHARS, thinking_entry


def test_thinking_entry_caps_its_text_and_marks_a_redacted_part() -> None:
    assert thinking_entry("plan it") == {"kind": "thinking", "text": "plan it"}
    long = thinking_entry("x" * (ENTRY_TEXT_MAX_CHARS + 1))
    assert len(long["text"]) == ENTRY_TEXT_MAX_CHARS and long["truncated"] is True
    assert thinking_entry("", redacted=True) == {"kind": "thinking", "text": "", "redacted": True}


def test_claude_thinking_blocks_are_steps_before_the_words_and_calls() -> None:
    msg = {"stop_reason": "tool_use", "content": [
        {"type": "thinking", "thinking": "The cart reuses formatPrice.", "signature": "sig"},
        {"type": "redacted_thinking", "data": "opaque"},
        {"type": "thinking", "thinking": "", "signature": "sig"},
        {"type": "text", "text": "Checking the cart."},
        {"type": "tool_use", "id": "t1", "name": "Read", "input": {"file_path": "/a"}},
    ]}
    kinds = [(e["kind"], e.get("text"), e.get("redacted")) for e in _assistant_entries(msg)]
    assert kinds[:3] == [
        ("thinking", "The cart reuses formatPrice.", None),
        ("thinking", "", True),
        ("text", "Checking the cart.", None),
    ]
    assert kinds[3][0] == "tool_call" and len(kinds) == 4


def test_claude_thinking_before_the_final_reply_is_kept_and_the_reply_is_not_a_step() -> None:
    msg = {"stop_reason": "end_turn", "content": [
        {"type": "thinking", "thinking": "All tests pass.", "signature": "sig"},
        {"type": "text", "text": "Done."},
    ]}
    assert _assistant_entries(msg) == [{"kind": "thinking", "text": "All tests pass."}]


def test_codex_reasoning_shows_its_summary_or_reasoning_text_or_that_it_is_encrypted() -> None:
    summary = {"type": "reasoning", "summary": [
        {"type": "summary_text", "text": "**Reading the cart**"},
        {"type": "summary_text", "text": "Then the tests."},
    ], "encrypted_content": "gAAA"}
    assert _tool_item_entry(summary) == {"kind": "thinking", "text": "**Reading the cart**\n\nThen the tests."}
    content = {"type": "reasoning", "summary": [], "content": [{"type": "reasoning_text", "text": "raw thought"}]}
    assert _tool_item_entry(content) == {"kind": "thinking", "text": "raw thought"}
    assert _tool_item_entry({"type": "reasoning", "summary": [], "encrypted_content": "gAAA"}) == {
        "kind": "thinking", "text": "", "redacted": True,
    }
    assert _tool_item_entry({"type": "reasoning", "summary": []}) is None
