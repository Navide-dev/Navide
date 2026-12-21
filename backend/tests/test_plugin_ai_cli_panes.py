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
        calls.append({"agent": agent, "name": name, "task": task, "params": dict(ctx.request_context.request.query_params), **kw})
        return {"ok": True, "name": f"{name}-2", "pane_id": "p-7", "kickoff": "sent"}

    monkeypatch.setattr(mcp, "cli_open_agent", fake_open)
    return calls


async def test_open_goes_through_cli_open_agent_as_the_host(opened: list[dict[str, Any]],
                                                             monkeypatch: pytest.MonkeyPatch) -> None:
    marked: list[tuple[str, str, str]] = []
    monkeypatch.setattr(taint, "safe_mark_tainted", lambda pane, source, detail="", msg_key="": marked.append((pane, source, detail)))
    sent = await _call("plugins.ai_cli.open_agent", **OPEN)
    assert sent["payload"] == {"ok": True, "pane_id": "p-7", "name": "Critic-2"}
    call = opened[0]
    assert call["params"]["client"] == "host"
    # No model means the CLI's default; no effort is ever added.
    assert call["model"] == "" and call["effort"] == ""
    assert call["workspace_path"] == "/work/p"
    assert marked == [("p-7", "plugin", "opened by Navide plugin acme.rehearsal")]


async def test_open_passes_the_model_and_effort_given(opened: list[dict[str, Any]],
                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(taint, "safe_mark_tainted", lambda *a, **k: None)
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
