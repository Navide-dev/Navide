"""A pane parked on its agent's question goes along with a switch.

Its turn is open, so the backend took it for one at work: a switch the user
pressed for waited for it with every other pane, and was cancelled after 30
minutes. Its window says now that the question is asked again (``asks``).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from agent_team_backend import quota_failover as qf
from tests.test_quota_failover import Harness, _asked_by_the_user, _claude_restart_incident, _follow_of, _ready
from tests.test_quota_failover import h  # noqa: F401 — fixture
from tests.test_quota_idle_pane_read_as_busy import TOOL_RESULT, TURN, _no_other_panes, _read, _user  # noqa: F401

QUESTION = {
    "type": "assistant", "timestamp": "2026-12-24T01:11:00Z",
    "message": {"role": "assistant", "stop_reason": "tool_use", "content": [
        {"type": "tool_use", "id": "toolu_1", "name": "AskUserQuestion", "input": {"questions": []}}]}}


def _asks(tx: qf.Transaction, **more: Any) -> dict[str, Any]:
    return {**_ready(tx.id, "pane-1"), "asks": True, **more}


async def _on_a_question(tmp_path: Path) -> None:
    await _read(tmp_path, "pane-1", [*TURN, _user("next"), QUESTION], ago=20 * 60)


@pytest.mark.asyncio
async def test_a_switch_the_user_pressed_for_takes_a_pane_on_a_question(h: Harness, tmp_path: Path) -> None:  # noqa: F811
    tx = await _asked_by_the_user(h)
    await _on_a_question(tmp_path)
    await h.service.ack(_ready(tx.id, "pane-0", "sess-0"))
    await h.service.ack(_asks(tx))
    assert tx.swapped and set(tx.panes) == {"pane-0", "pane-1"} and tx.deferred_panes == {}


@pytest.mark.asyncio
async def test_an_automatic_switch_takes_it_with_the_others(h: Harness, tmp_path: Path) -> None:  # noqa: F811
    _incident, tx, _b, _s = await _claude_restart_incident(h, panes=2)
    await _on_a_question(tmp_path)
    await h.service.ack(_ready(tx.id, "pane-0", "sess-0"))
    await h.service.ack(_asks(tx))
    assert tx.state == "committed" and set(tx.panes) == {"pane-0", "pane-1"} and tx.deferred_panes == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("said", [{}, {"asks": False}, {"asks": "yes"}, {"asks": None}])
async def test_a_window_that_does_not_say_so_leaves_it_at_work(  # noqa: F811
    h: Harness, tmp_path: Path, said: dict[str, Any],
) -> None:
    """An older window, or one that found the answer begun."""
    tx = await _asked_by_the_user(h)
    await _on_a_question(tmp_path)
    await h.service.ack(_ready(tx.id, "pane-0", "sess-0"))
    await h.service.ack({**_ready(tx.id, "pane-1"), **said})
    assert tx.state == "waiting-safe" and not tx.swapped


@pytest.mark.asyncio
async def test_a_prompt_of_the_users_is_not_taken_along_whatever_else_is_said(h: Harness, tmp_path: Path) -> None:  # noqa: F811
    tx = await _asked_by_the_user(h)
    await _on_a_question(tmp_path)
    await h.service.ack(_ready(tx.id, "pane-0", "sess-0"))
    await h.service.ack(_asks(tx, ready=False, reason="permission-pending"))
    assert tx.swapped and set(tx.panes) == {"pane-0"} and set(tx.deferred_panes) == {"pane-1"}
    # Answered, its turn over: it follows.
    await _read(tmp_path, "pane-1", TURN)
    await h.service.ack(_ready(tx.id, "pane-1"))
    assert _follow_of(h, tx, "pane-1").panes["pane-1"]["sessionId"] == "sess-1"


@pytest.mark.asyncio
@pytest.mark.parametrize("still_asks", [True, False])
async def test_what_is_recorded_after_the_answer_has_the_window_asked_again(  # noqa: F811
    h: Harness, tmp_path: Path, still_asks: bool,
) -> None:
    tx = await _asked_by_the_user(h)
    await _on_a_question(tmp_path)
    await h.service.ack(_asks(tx))
    tx.panes["pane-1"]["ackedMonotonic"] -= 1  # a coarse clock may give both the same time
    await _read(tmp_path, "pane-1", [TOOL_RESULT])
    await h.service.ack(_ready(tx.id, "pane-0", "sess-0"))
    assert tx.state == "waiting-safe" and tx.panes["pane-1"]["ackReason"] == qf.BUSY_AT_COMMIT
    await h.service.tick(f"recommit:{tx.id}")
    assert tx.panes["pane-1"]["ack"] is None and not tx.swapped
    if still_asks:
        await h.service.ack(_asks(tx))
        assert tx.swapped and set(tx.panes) == {"pane-0", "pane-1"}
    else:
        # Answered meanwhile and at work: what it said before no longer counts.
        await h.service.ack({"transaction_id": tx.id, "pane_id": "pane-1", "ready": False, "reason": "busy"})
        await h.service.ack(_ready(tx.id, "pane-1"))
        assert tx.state == "waiting-safe" and not tx.swapped
