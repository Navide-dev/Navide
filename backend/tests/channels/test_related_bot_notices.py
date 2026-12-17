"""A pipeline run's notice and a webhook paused for a flood reach only a chat
related to them (2026-12-17, "只送有關係的bot就好"): the chat of the pane that
started the run, else a direct chat bound to a pane of their workspace. None:
only the computer shows it, never the main bot's direct chats."""

from __future__ import annotations

import pytest

from agent_team_backend.channels.base import Location

from .test_manager import Env, env, fast_timers  # noqa: F401 — pytest fixtures
from .test_notice_buttons import ME, dm, pipelines, window  # noqa: F401 — pytest fixtures


def _workspaces(env: Env, panes: dict[str, str]) -> None:
    env.m._seams.pane_workspace = lambda pane_id: panes.get(pane_id, "")  # noqa: SLF001


async def _stalled(workspace: str) -> None:
    from agent_team_backend import pipeline_notices

    await pipeline_notices.stalled(workspace, "發版", "測試")


async def test_a_run_of_a_workspace_no_chat_is_bound_to_reaches_no_chat(dm: Env, window, pipelines) -> None:
    _workspaces(dm, {"pane-dm": "/other"})
    before = len(dm.tg.sent)
    await _stalled("/ws")
    assert dm.tg.sent[before:] == []


async def test_a_run_reaches_a_direct_chat_bound_to_its_workspace(dm: Env, window, pipelines) -> None:
    _workspaces(dm, {"pane-dm": "/ws"})
    await _stalled("/ws")
    assert dm.tg.sent[-1][0].chat_id == ME


async def test_a_run_started_by_a_pane_reaches_that_panes_chat(dm: Env, window, pipelines) -> None:
    from agent_team_backend import pipeline_notices

    _workspaces(dm, {"pane-dm": "/other"})
    pipeline_notices.note_starter("/ws", "pane-dm")
    await _stalled("/ws")
    assert dm.tg.sent[-1][0].chat_id == ME


@pytest.mark.parametrize(("bound_to", "reached"), [("/other", False), ("/ws", True)])
async def test_a_paused_webhook_reaches_only_a_chat_of_its_workspace(dm: Env, bound_to: str, reached: bool) -> None:
    _workspaces(dm, {"pane-dm": bound_to})
    before = len(dm.tg.sent)
    sent = await dm.m.notify_webhook_paused(trigger_id="t1", name="CI", kind="github", count=100, weak_key=False,
                                            workspace="/ws")
    assert bool(dm.tg.sent[before:]) is reached and bool(sent) is reached
