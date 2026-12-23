"""plugins.ai_cli.*: the Host opening and closing panes for a plugin
(aiCli.openAgents / aiCli.closeAgent) on cli_open_agent's own path."""

from __future__ import annotations

from typing import Any

import pytest

from agent_team_backend import plugin_ai_cli_panes, ws_handlers
from agent_team_backend.guard import taint
from agent_team_backend.mcp_server import server as mcp


class Session:
    def __init__(self, host: bool = True) -> None:
        self.host_authenticated = host
        self.sent: list[dict[str, Any]] = []

    async def send_json(self, payload: dict[str, Any]) -> None:
        self.sent.append(payload)


async def _call(message: str, *, host: bool = True, **payload: Any) -> dict[str, Any]:
    session = Session(host)
    await plugin_ai_cli_panes.HANDLERS[message](session, "id", message, payload)
    return session.sent[-1]


OPEN = {"workspace_path": "/work/p", "plugin_id": "acme.rehearsal", "agent_key": "claude",
        "name": "Critic", "task": "Argue against the plan."}


def test_every_message_is_registered() -> None:
    for name, fn in plugin_ai_cli_panes.HANDLERS.items():
        assert ws_handlers._REGISTRY[name] is fn


@pytest.mark.parametrize("message", list(plugin_ai_cli_panes.HANDLERS))
async def test_host_session_only(message: str) -> None:
    sent = await _call(message, host=False, **OPEN)
    assert sent["error"]["code"] == "UNAUTHORIZED"


@pytest.mark.parametrize("payload", [
    {k: v for k, v in OPEN.items() if k != "task"},
    {**OPEN, "extra": 1},
    {**OPEN, "name": ""},
    {**OPEN, "task": "x" * 4001},
    {**OPEN, "model": 3},
])
async def test_open_refuses_a_malformed_request(payload: dict[str, Any]) -> None:
    sent = await _call("plugins.ai_cli.open_agent", **payload)
    assert sent["error"]["code"] == "BAD_REQUEST"


@pytest.fixture
def opened(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    async def fake_open(agent: str, name: str, task: str, ctx: Any, **kw: Any) -> dict[str, Any]:
        calls.append({"agent": agent, "name": name, "task": task, "params": dict(ctx.request_context.request.query_params),
                      "taint": mcp.spawn_taint.get(), **kw})
        return {"ok": True, "name": f"{name}-2", "pane_id": "p-7", "kickoff": "sent"}

    monkeypatch.setattr(mcp, "cli_open_agent", fake_open)
    return calls


async def test_open_goes_through_cli_open_agent_as_the_host(opened: list[dict[str, Any]]) -> None:
    sent = await _call("plugins.ai_cli.open_agent", **OPEN)
    assert sent["payload"] == {"ok": True, "pane_id": "p-7", "name": "Critic-2"}
    call = opened[0]
    assert call["params"]["client"] == "host"
    # No model means the CLI's default; no effort is ever added.
    assert call["model"] == "" and call["effort"] == ""
    assert call["workspace_path"] == "/work/p"
    # The spawn itself marks the pane, with the plugin named, and only that call.
    assert call["taint"] == ("plugin", "opened by Navide plugin acme.rehearsal")
    assert mcp.spawn_taint.get() is None


async def test_open_passes_the_model_and_effort_given(opened: list[dict[str, Any]],
                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    await _call("plugins.ai_cli.open_agent", **OPEN, model="opus", effort="high")
    assert (opened[0]["model"], opened[0]["effort"]) == ("opus", "high")


async def test_open_reports_a_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    async def refuse(*a: Any, **k: Any) -> dict[str, Any]:
        return {"ok": False, "error": "no window", "error_code": "window_not_ready"}

    monkeypatch.setattr(mcp, "cli_open_agent", refuse)
    sent = await _call("plugins.ai_cli.open_agent", **OPEN)
    assert sent["payload"] == {"ok": False, "error": "no window", "error_code": "window_not_ready"}


async def test_close_goes_through_cli_close_agent(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, str, str]] = []

    async def fake_close(target: str, ctx: Any, pane_id: str = "") -> dict[str, Any]:
        calls.append((target, ctx.request_context.request.query_params["client"], pane_id))
        return {"ok": False, "error": "gone", "error_code": "unknown-pane-id"} if pane_id == "p-0" else {"ok": True, "closed": True}

    monkeypatch.setattr(mcp, "cli_close_agent", fake_close)
    assert (await _call("plugins.ai_cli.close_agent", workspace_path="/work/p", pane_id="p-7"))["payload"] == {"ok": True}
    gone = await _call("plugins.ai_cli.close_agent", workspace_path="/work/p", pane_id="p-0")
    assert gone["payload"]["error_code"] == "unknown-pane-id"
    assert calls == [("", "host", "p-7"), ("", "host", "p-0")]
    bad = await _call("plugins.ai_cli.close_agent", workspace_path="/work/p", pane_id="p-7", extra=1)
    assert bad["error"]["code"] == "BAD_REQUEST"


async def test_the_pane_is_tainted_before_its_task_is_typed(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """The window answers the spawn, then types the plugin's task: the pane
    must already be marked by then, not after cli_open_agent returns."""
    import asyncio

    from agent_team_backend import agent_messaging, channels
    from agent_team_backend.db_executor import run_in_db_thread

    marked: list[str] = []
    monkeypatch.setattr(taint, "safe_mark_tainted", lambda pane, source, detail="", msg_key="": marked.append(pane))
    typed_while_marked: list[bool] = []

    async def window_types_the_task(kickoff: asyncio.Future[dict[str, Any]]) -> None:
        # The db worker is one ordered thread: anything cli_open_agent queued
        # on it after the verdict has run once this no-op has.
        await run_in_db_thread(lambda: None)
        typed_while_marked.append("p-plugin" in marked)
        kickoff.set_result({"pane_id": "p-plugin", "kickoff": "sent"})

    async def spawn(request_id: str, payload: dict[str, Any]) -> tuple[dict[str, Any], Any]:
        agent_messaging.register("p-plugin", payload["name"], payload["target_workspace"], agent_key=payload["agent_key"])
        kickoff: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        mcp._pending_kickoffs[request_id] = kickoff
        asyncio.get_running_loop().create_task(window_types_the_task(kickoff))
        return {"ok": True, "pane_id": "p-plugin", "name": payload["name"]}, kickoff

    async def ready(_workspace: str) -> bool:
        return True

    monkeypatch.setattr(mcp, "request_spawn", spawn)
    monkeypatch.setattr(mcp, "_wait_window_ready", ready)
    monkeypatch.setattr(channels, "open_window", ready)
    try:
        sent = await _call("plugins.ai_cli.open_agent", **{**OPEN, "workspace_path": str(tmp_path)})
    finally:
        agent_messaging.unregister("p-plugin")
    assert sent["payload"]["ok"] is True, sent
    assert typed_while_marked == [True]
    assert marked == ["p-plugin"]
