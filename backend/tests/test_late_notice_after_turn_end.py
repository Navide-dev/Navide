"""What still arrives once a pane's turn has ended leaves the pane finished: a finish
notice of a subagent the pane was not waiting for, and a log record from before the end."""

from __future__ import annotations

import time
from types import SimpleNamespace

import httpx
import pytest

from agent_team_backend import agent_messaging, hook_auth, hook_drain, subagent_tracker
from agent_team_backend import app as app_module


@pytest.fixture
async def hook(monkeypatch):
    sent: list[dict] = []

    async def broadcast(event, **_kwargs) -> None:
        sent.append(event)

    def reset() -> None:
        agent_messaging._reset_for_test()
        hook_drain._reset_for_test()
        subagent_tracker.reset("pane-1")
        app_module.forget_pane_activity("pane-1")

    reset()
    monkeypatch.setattr(app_module, "broadcast", broadcast)
    monkeypatch.setattr(app_module, "pane_activity_listeners", [])
    monkeypatch.setattr(app_module, "hook_reply_listeners", [])
    monkeypatch.setattr(app_module, "dev_time_store", SimpleNamespace(agent_event=lambda *_a: False))
    monkeypatch.setattr(app_module.attribution, "pane_for_session", lambda _sid: ("pane-1", "/ws/alpha", ""))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app_module.app),
                                 base_url="http://127.0.0.1",
                                 headers={hook_auth.HEADER: hook_auth.token()}) as http:
        async def post(kind: str, **said) -> str:
            resp = await http.post("/hooks/claude", headers={"X-Agent-Team-Event": kind},
                                   json={"session_id": "s-1", "cwd": "/ws/alpha", **said})
            assert resp.status_code == 200
            entry = app_module.pane_activity("pane-1")
            assert entry is not None
            return entry["event_type"]

        post.sent = sent
        yield post
    reset()


async def test_after_the_turn(hook) -> None:
    assert await hook("stop", last_assistant_message="done") == "turn_complete"
    assert await hook("subagent_stop") == "turn_complete"
    # Still told, and marked so the window does not take it for work either.
    told = [e["payload"] for e in hook.sent if e["type"] == "agent.activity"]
    assert [(e["detail"], e.get("late")) for e in told] == [("hook:stop", None), ("hook:subagent_stop", True)]


async def test_during_the_turn(hook) -> None:
    assert await hook("pre_tool_use", tool_name="Task") == "agent_active"
    assert await hook("subagent_stop") == "agent_active"


async def test_a_subagent_the_pane_was_waiting_for(hook) -> None:
    await hook("pre_tool_use", tool_name="Task")
    assert await hook("stop", last_assistant_message="waiting") == "turn_complete"
    assert await hook("subagent_stop") == "agent_active"
    assert not any("late" in e["payload"] for e in hook.sent)


async def test_a_log_record_from_before_the_stop_read_after_the_log_s_turn_end(hook) -> None:
    """The log's turn end is stamped before the hook's: a record from between the two
    is that turn's history as well."""
    assert await hook("stop", last_assistant_message="done") == "turn_complete"
    stopped = time.time()
    app_module._record_pane_activity("pane-1", "turn_complete", "done", source="log",
                                     event_wall=stopped - 5, own_record_time=True)
    app_module._record_pane_activity("pane-1", "agent_active", "", source="log",
                                     event_wall=stopped - 3, own_record_time=True)
    entry = app_module.pane_activity("pane-1")
    assert entry is not None and (entry["event_type"], entry["text"]) == ("turn_complete", "done")
    app_module._record_pane_activity("pane-1", "agent_active", "", source="log",
                                     event_wall=stopped + 3, own_record_time=True)
    entry = app_module.pane_activity("pane-1")
    assert entry is not None and entry["event_type"] == "agent_active"
