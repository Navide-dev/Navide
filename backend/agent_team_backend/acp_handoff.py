"""The handoff of an ACP pane that switches CLI, from its structured record.

A terminal pane's handoff (cli_handoff) reads its turns back from the CLI's
own log or, failing that, from the screen. An ACP pane has neither to read:
what its agent did arrived as structured messages (the prompt Navide sent,
agent_message_chunk text, tool_call titles, inputs and file locations). This
module keeps those per turn on the session while it runs, in the shape
cli_handoff renders, and hands them to cli_handoff.gather for an ACP pane.

Every function here answers "not mine" (None) for any pane that is not a
running ACP pane, and never raises: a failure means cli_handoff goes on
exactly as it does for a terminal pane.
"""

from __future__ import annotations

import json
import logging
from typing import Any

log = logging.getLogger("agent_team_backend.acp_handoff")

#: Turns kept per session (cli_handoff reads the last TURNS of them).
TURNS_KEPT = 20
#: Tool calls kept per turn.
STEPS_MAX = 60
#: A turn's reply is kept up to this many characters (cli_handoff clips further).
REPLY_KEEP = 8000


def begin_turn(session: Any, text: str) -> None:
    """A prompt went to the agent: open its turn."""
    session.turns.append({"prompt": text, "prompt_full": text, "reply": "", "steps": []})
    del session.turns[:-TURNS_KEPT]


def end_turn(session: Any) -> None:
    """The agent answered the turn: keep its reply text."""
    if session.turns:
        session.turns[-1]["reply"] = "".join(session.turn_text)[:REPLY_KEEP]


def _paths(update: dict[str, Any]) -> list[str]:
    out = []
    for loc in update.get("locations") or []:
        path = loc.get("path") if isinstance(loc, dict) else None
        if isinstance(path, str) and path.strip():
            out.append(path)
    return out


def note_update(session: Any, update: dict[str, Any]) -> None:
    """A session/update: record a tool call, and the files and input a later
    tool_call_update adds to it. Tool output is never kept."""
    kind = update.get("sessionUpdate")
    if kind not in ("tool_call", "tool_call_update") or not session.turns:
        return
    steps: list[dict[str, Any]] = session.turns[-1]["steps"]
    call_id = str(update.get("toolCallId") or "")
    step = next((s for s in steps if call_id and s.get("tool_call_id") == call_id), None)
    if step is None:
        if kind == "tool_call_update" and not call_id:
            return
        if len(steps) >= STEPS_MAX:
            return
        step = {"kind": "tool_call", "tool_call_id": call_id, "title": "", "input": "", "paths": []}
        steps.append(step)
    if update.get("title"):
        step["title"] = str(update["title"])
    raw = update.get("rawInput")
    if isinstance(raw, dict):
        try:
            step["input"] = json.dumps(raw, ensure_ascii=False)
        except (TypeError, ValueError):
            pass
    for path in _paths(update):
        if path not in step["paths"]:
            step["paths"].append(path)


def _handoff_turns(turns: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The turns as cli_handoff.files_touched reads them: each file location
    becomes a tool_call step whose input names it."""
    out = []
    for turn in turns:
        steps = []
        for step in turn.get("steps") or []:
            if step.get("input"):
                steps.append({"kind": "tool_call", "input": step["input"]})
            steps += [{"kind": "tool_call", "input": json.dumps({"path": p}, ensure_ascii=False)}
                      for p in step.get("paths") or []]
        out.append({"prompt": turn.get("prompt", ""), "prompt_full": turn.get("prompt_full", ""),
                    "reply": turn.get("reply", ""), "steps": steps})
    return out


def sources(pane_id: str) -> tuple[list[dict[str, Any]], str] | None:
    """(turns, transcript path) of a running ACP pane, or None for any other
    pane, when ACP never started, or on any error. Never raises; never waits."""
    try:
        from . import acp_ws

        session = acp_ws.session_for_pane(pane_id)
        if session is None:
            return None
        turns = _handoff_turns(list(session.turns))
        path = str(session.transcript_path) if session.transcript_path else ""
        return turns, path
    except Exception:  # noqa: BLE001 - the terminal path takes over
        log.warning("ACP handoff: record of %s not read; using the terminal handoff", pane_id, exc_info=True)
        return None


__all__ = ["begin_turn", "end_turn", "note_update", "sources"]
