"""A chat MSG block a Stop hook already posted is not posted again by the next turn (12-13).

End to end: a real transcript through the Claude log reader and the Stop hook's walk
back (earlier_turn_msgs), both fed to the channel manager. The turn writes block X, ends
with words, its Stop hook answers the chat with X, then hands over another pane's message
(a <task-notification>), and the next turn ends. X must reach the chat once.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from agent_team_backend.cli_vendors.claude import ClaudeLogReader, earlier_turn_msgs

from .test_manager import Env, _delivered, _said, _until, env, fast_timers  # noqa: F401 — shared fixtures

BLOCK = "---MSG-START--- to: telegram:alice\nBLOCK-X\n---MSG-END---"


def _assistant(stop_reason: str, block: dict) -> str:
    return json.dumps({
        "type": "assistant", "timestamp": "2026-12-13T04:00:00Z", "cwd": "/ws", "sessionId": "s",
        "message": {"role": "assistant", "stop_reason": stop_reason, "content": [block]},
    }) + "\n"


def _user(content: str) -> str:
    return json.dumps({
        "type": "user", "timestamp": "2026-12-13T04:00:00Z", "cwd": "/ws", "sessionId": "s",
        "message": {"role": "user", "content": content},
    }) + "\n"


def _turn_end_records() -> str:
    return "".join(json.dumps({"type": "system", "subtype": st}) + "\n" for st in ("stop_hook_summary", "turn_duration"))


def _turn_one() -> str:
    return (_user("which one is next?")
            + _assistant("tool_use", {"type": "text", "text": BLOCK})
            + _assistant("end_turn", {"type": "text", "text": "answer one"}))


def _after_turn_one(*, end_records: bool) -> str:
    return ((_turn_end_records() if end_records else "")
            + _user("<task-notification>\n<summary>Stop hook feedback</summary>\n</task-notification>\n"
                    "[Navide MSG] from: Agent-Team/planner\nreview done")
            + _assistant("end_turn", {"type": "text", "text": "answer two"}))


def _entry(event) -> dict:
    return {"event_type": "turn_complete", "text": event.text, "turn_msgs": event.turn_msgs,
            "source": "log", "ts_monotonic": time.monotonic() + 1e-6}


@pytest.mark.parametrize("end_records", [True, False], ids=["with-turn-end-records", "delivery-right-after-end"])
async def test_a_block_the_stop_hook_posted_is_not_carried_by_the_next_turn(
        env: Env, tmp_path: Path, end_records: bool) -> None:
    path = tmp_path / "s.jsonl"
    path.write_text(_turn_one(), encoding="utf-8")  # what the transcript holds when turn one's hook fires
    await env.inbound("which one is next?")
    await _delivered(env)

    # Turn one's Stop hook answers the chat, with the block it reads back.
    env.fake.hook_msgs["pane-1"] = earlier_turn_msgs(path, "answer one")
    env.m.on_hook_reply("pane-1", "answer one", False)
    await _until(lambda: _said(env, "BLOCK-X"))

    with path.open("a", encoding="utf-8") as fh:
        fh.write(_after_turn_one(end_records=end_records))
    # Turn two's Stop hook reads nothing back across the handed-over message.
    assert earlier_turn_msgs(path, "answer two") == ""

    # Then the log reader catches up with both turn ends.
    ends = [e for e in ClaudeLogReader().parse_activity(path, set()) if e.event_type == "turn_complete"]
    assert [e.text for e in ends] == ["answer one", "answer two"]
    assert ends[1].turn_msgs == ""
    for event in ends:
        env.m.on_pane_activity("pane-1", _entry(event))
    await _until(lambda: _said(env, "answer two"))

    assert sum("BLOCK-X" in t for t in env.tg.texts()) == 1


async def test_a_turn_with_blocks_for_the_chat_and_for_a_pane_posts_the_chat_its_own_once(
        env: Env, tmp_path: Path) -> None:
    """The window sends the pane's block and leaves the chat's to this side
    (App.midTurnReplyBlocks.test.ts, the same turn)."""
    path = tmp_path / "s.jsonl"
    peer = "---MSG-START--- to: peer\nBLOCK-PEER\n---MSG-END---"
    path.write_text(
        _user("which one is next?") + _assistant("tool_use", {"type": "text", "text": BLOCK})
        + _assistant("tool_use", {"type": "text", "text": peer})
        + _assistant("end_turn", {"type": "text", "text": "answer one"}), encoding="utf-8")
    await env.inbound("which one is next?")
    await _delivered(env)
    end = next(e for e in ClaudeLogReader().parse_activity(path, set()) if e.event_type == "turn_complete")
    assert [m["text"] for m in end.turn_msg_items] == [BLOCK, peer]
    env.m.on_pane_activity("pane-1", _entry(end))
    await _until(lambda: _said(env, "BLOCK-X"))
    assert sum("BLOCK-X" in t for t in env.tg.texts()) == 1
