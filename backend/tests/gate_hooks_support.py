"""Shared change-gate hooks for the tests of the older request registries
(channels, skills, plugins, settings) that gate_bridge routes through the gate.

``gate_hooks`` resets the gate, the receipts and the bridge's links, gives the
gate its own audit database and records what the gate announces to windows,
posts to chats and summarizes. ``move_pane`` re-registers a pane under another
workspace, so a receipt issued before it is still valid but the gate files a
request for it (the receipt's workspace is not the caller's any more).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from agent_team_backend import agent_messaging, change_gate, gate_bridge, hook_drain, user_commands
from agent_team_backend.db import Database

#: Where a Telegram receipt came from (the chat its card goes back to).
TG = {"channel": "telegram", "chat_id": "42", "lang": "en-US"}


@pytest.fixture
def gate_hooks(tmp_path: Path):
    change_gate._reset_for_test()
    user_commands._reset_for_test()
    gate_bridge._reset_for_test()
    change_gate._set_audit_for_test(change_gate.ChangeAudit(Database(tmp_path / "gate.db")))
    seen: dict[str, list[Any]] = {"announced": [], "chat": [], "summary": [], "order": []}

    async def announce(req: dict) -> None:
        seen["announced"].append(req)

    async def to_chat(ref: dict, req: dict) -> None:
        seen["chat"].append((ref, req))

    async def summary(ref: dict, text: str, items: list) -> None:
        seen["summary"].append((ref, text, items))
        seen["order"].append("summary")

    async def window(payload: dict) -> None:
        return None

    change_gate.announce_request = announce
    change_gate.post_request_to_chat = to_chat
    change_gate.post_summary_to_chat = summary
    change_gate.notify_window = window
    yield seen
    change_gate._reset_for_test()
    change_gate._set_audit_for_test(None)
    user_commands._reset_for_test()
    gate_bridge._reset_for_test()


def receipt(pane_id: str, source: str = "telegram", text: str = "do it") -> str:
    """A receipt for an instruction the user gave ``pane_id`` (from Telegram by default)."""
    return user_commands.issue(pane_id, source, text, TG if source == "telegram" else None)


def move_pane(pane_id: str, name: str, workspace: Path, agent_key: str = "claude") -> None:
    workspace.mkdir(parents=True, exist_ok=True)
    agent_messaging.register(pane_id, name, str(workspace), agent_key=agent_key)


async def other_words_at_the_turn_end(pane_id: str) -> None:
    """Another pane's message is handed to ``pane_id``'s agent as its turn ends."""
    class Window:
        async def send_json(self, data: dict[str, Any]) -> None:
            hook_drain.resolve_drain(data["payload"]["request_id"], {"envelope": "[Navide MSG] from: peer\nhello"})

    entry = agent_messaging.get(pane_id)
    agent_messaging.register(pane_id, entry.name, entry.workspace_path, agent_key="claude", owner=Window())
    hook_drain._reset_for_test()
    try:
        assert await hook_drain.drain_for_stop_hook(pane_id, stop_hook_active=False)
    finally:
        hook_drain._reset_for_test()


def where(seen: dict[str, list[Any]], index: int = -1) -> dict[str, Any]:
    """The chat a chat card went to (where its buttons are pressed)."""
    return seen["chat"][index][0]


def button(seen: dict[str, list[Any]], decision: str = "approve", index: int = -1) -> str:
    """The token of a chat card's ``decision`` button."""
    buttons = seen["chat"][index][1]["buttons"]
    return next(t for t, d in buttons.items() if d == decision)
