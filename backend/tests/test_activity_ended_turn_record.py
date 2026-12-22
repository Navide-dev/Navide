"""A late log record of a turn the Stop hook already ended (0.2.57, Windows
be-account, 12-12).

The hook reports the turn end on arrival; the log reader can deliver the
turn's last assistant record (written a second before the hook) after it.
The backend keeps one latest entry per pane, so that late agent_active
replaced the hook's turn_complete: cli_get_status read the pane as active, and
after a reload the window restored its clocks from it (pane_activity_clock →
turnClocksFromActivity) and held the pane mid-turn. A record written before
the turn end already recorded is that turn's history, the same rule as the
window's isRecordOfEndedTurn.
"""
from __future__ import annotations

import time
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import app
from agent_team_backend.log_readers.base import ActivityEvent

PANE = "pane-ended-turn"


@pytest.fixture
def sink(monkeypatch: pytest.MonkeyPatch) -> None:
    for table in ("_pane_activity", "_pane_tracked_since", "_last_hook_turn_end"):
        monkeypatch.setattr(app, table, {})
    monkeypatch.setattr(
        app.attribution, "attribute",
        lambda usage: SimpleNamespace(workspace_path="/proj", pane_id=PANE, stage_id="", subagent=False),
    )
    monkeypatch.setattr(app.tokens_store, "record_turn", lambda *a, **k: None)

    async def broadcast(event: Any) -> None:
        return None

    monkeypatch.setattr(app, "broadcast", broadcast)


def _iso(epoch: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(epoch)) + f".{int(epoch % 1 * 1000):03d}Z"


def _log_active(vendor: str, written_at: float) -> ActivityEvent:
    return ActivityEvent(
        vendor=vendor, event_type="agent_active", cwd="/proj", session_id="s-1",
        file_path="/home/.claude/projects/proj/s-1.jsonl", dedup_key=f"l:{written_at}",
        timestamp=_iso(written_at), detail="assistant",
    )


def _hook_turn_end() -> None:
    # What the Stop hook endpoint records (app.py, cli hook handler).
    app._record_pane_activity(PANE, "turn_complete", "", source="hook")


@pytest.mark.asyncio
async def test_the_ended_turns_late_record_does_not_replace_the_hook_turn_end(sink: None) -> None:
    _hook_turn_end()
    await app._on_log_activity(_log_active("claude", time.time() - 1.0))
    clock = app.pane_activity_clock(PANE)
    assert clock is not None
    # Restored after a reload, a turn_complete clock gives turnCompleteAt only,
    # so the window does not read the pane mid-turn; cli_get_status sees it too.
    assert clock["event_type"] == "turn_complete"
    assert app.pane_activity(PANE)["source"] == "hook"


@pytest.mark.asyncio
async def test_a_record_written_after_the_turn_end_is_new_work(sink: None) -> None:
    _hook_turn_end()
    await app._on_log_activity(_log_active("claude", time.time() + 1.0))
    assert app.pane_activity_clock(PANE)["event_type"] == "agent_active"


@pytest.mark.asyncio
async def test_cursor_records_still_count_their_stamp_is_the_pass_time(sink: None) -> None:
    _hook_turn_end()
    await app._on_log_activity(_log_active("cursor", time.time() - 1.0))
    assert app.pane_activity_clock(PANE)["event_type"] == "agent_active"


@pytest.mark.asyncio
async def test_a_record_without_a_stamp_still_counts(sink: None) -> None:
    _hook_turn_end()
    event = _log_active("claude", time.time() - 1.0)
    event.timestamp = ""
    await app._on_log_activity(event)
    assert app.pane_activity_clock(PANE)["event_type"] == "agent_active"
