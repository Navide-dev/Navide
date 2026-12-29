"""agent.activity says whether an interrupt record ended the turn.

Claude's reader reports "user:interrupted" for every user record that holds
the words "[Request interrupted by user", a tool result or a prompt quoting
them included, and marks only the CLI's own record of a stopped turn. A window
ends the wait a refused box left on that record, so the mark goes with it.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

import agent_team_backend.app as app_module
from agent_team_backend import agent_messaging
from agent_team_backend.log_readers.base import ActivityEvent


@pytest.fixture()
def events(monkeypatch) -> list[dict]:
    captured: list[dict] = []

    async def fake_broadcast(event, **_kwargs):
        captured.append(event)

    attributed = SimpleNamespace(pane_id="pane-1", workspace_path="/ws/alpha", stage_id=None)
    agent_messaging._reset_for_test()
    app_module._pane_activity.clear()
    monkeypatch.setattr(app_module, "broadcast", fake_broadcast)
    monkeypatch.setattr(app_module.attribution, "attribute", lambda _usage: attributed)
    monkeypatch.setattr(app_module.attribution, "pane_for_session", lambda _sid: ("pane-1", "/ws/alpha", ""))
    return captured


def _interrupt(events: list[dict], turn_mark: str) -> dict:
    event = ActivityEvent(
        vendor="claude", event_type="agent_active", cwd="/ws/alpha", session_id="s-1",
        file_path="/logs/s-1.jsonl", dedup_key=f"int:{turn_mark or 'quoted'}",
        timestamp="2026-12-28T06:00:00Z", detail="user:interrupted", turn_mark=turn_mark,
    )
    asyncio.run(app_module._on_log_activity(event))
    for sent in reversed(events):
        if sent.get("type") == "agent.activity":
            return sent["payload"]
    raise AssertionError(f"no agent.activity broadcast among {[e.get('type') for e in events]}")


def test_the_record_of_a_stopped_turn_is_marked(events: list[dict]) -> None:
    payload = _interrupt(events, "interrupt")
    assert payload["detail"] == "user:interrupted"
    assert payload["ends_turn"] is True


def test_the_words_quoted_while_the_turn_goes_on_are_not(events: list[dict]) -> None:
    payload = _interrupt(events, "")
    assert payload["detail"] == "user:interrupted"
    assert "ends_turn" not in payload
