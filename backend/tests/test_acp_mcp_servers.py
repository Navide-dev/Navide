"""An ACP pane's agent gets Navide's MCP server in its session's mcpServers,
with the same endpoint and per-pane credential a terminal pane is wired with."""

from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import acp_mcp, acp_ws, pty_registry
from agent_team_backend.acp_sessions import AcpSessionService
from agent_team_backend.acp_vendors import AcpLaunch
from agent_team_backend.mcp_server import wiring

FAKE_AGENT = Path(__file__).with_name("fake_acp_agent.py")


@pytest.fixture(autouse=True)
def _setup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pty_registry, "register", lambda pid, argv: None)
    monkeypatch.setattr(pty_registry, "unregister", lambda pid: None)
    monkeypatch.setattr(wiring, "backend_port", lambda: 43210)
    monkeypatch.setattr(wiring, "_PANE_TOKENS", {})


def _argv() -> list[str]:
    return [sys.executable, str(FAKE_AGENT), "reply"]


def _session_params(tmp_path: Path) -> list[dict[str, Any]]:
    path = tmp_path / "calls.jsonl"
    return [json.loads(line)["params"] for line in path.read_text().splitlines()] if path.exists() else []


def test_the_entry_is_the_panes_endpoint_with_its_token_as_a_bearer_header() -> None:
    [entry] = acp_mcp.session_servers("pane-1")

    token = wiring.bound_pane_token("pane-1")
    assert token  # minted for the pane, as terminal wiring mints it
    assert entry == {
        "type": "http",
        "name": "navide",
        "url": "http://127.0.0.1:43210/plan-mcp?pane=pane-1",
        "headers": [{"name": "Authorization", "value": f"Bearer {token}"}],
    }
    assert token not in entry["url"]


def test_no_entry_without_a_backend_port_or_a_pane(monkeypatch) -> None:
    monkeypatch.setattr(wiring, "backend_port", lambda: None)
    assert acp_mcp.session_servers("pane-1") == []
    assert acp_mcp.session_servers("") == []


class Events:
    async def __call__(self, event: dict[str, Any]) -> None:
        pass


@pytest.fixture
async def service() -> Any:
    svc = AcpSessionService(emit=Events())
    yield svc
    await svc.kill_all()


async def test_an_agent_that_takes_http_mcp_gets_navides_server(service, tmp_path) -> None:
    servers = acp_mcp.session_servers("p1")
    session = await service.create(
        pane_id="p1", agent_key="fake", argv=_argv(), cwd=str(tmp_path), mcp_servers=servers,
        env={**os.environ, "ACP_FAKE_CALLS": str(tmp_path / "calls.jsonl"), "ACP_FAKE_MCP_HTTP": "1"},
    )

    assert _session_params(tmp_path)[0]["mcpServers"] == servers
    assert session.navide_mcp is True
    snap = json.dumps(session.snapshot())
    assert session.snapshot()["navide_mcp"] is True
    assert wiring.bound_pane_token("p1") not in snap


async def test_an_agent_without_http_mcp_gets_none_and_still_starts(service, tmp_path) -> None:
    session = await service.create(
        pane_id="p1", agent_key="fake", argv=_argv(), cwd=str(tmp_path), mcp_servers=acp_mcp.session_servers("p1"),
        env={**os.environ, "ACP_FAKE_CALLS": str(tmp_path / "calls.jsonl")},
    )

    assert _session_params(tmp_path)[0]["mcpServers"] == []
    assert session.navide_mcp is False
    assert session.state == "idle"


async def test_a_reopened_session_gets_the_server_too(service, tmp_path) -> None:
    servers = acp_mcp.session_servers("p1")
    await service.create(
        pane_id="p1", agent_key="fake", argv=_argv(), cwd=str(tmp_path), mcp_servers=servers, load_session_id="s-1",
        env={**os.environ, "ACP_FAKE_CALLS": str(tmp_path / "calls.jsonl"), "ACP_FAKE_MCP_HTTP": "1"},
    )

    assert _session_params(tmp_path)[0]["mcpServers"] == servers


class Window:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.window_id = "win"
        self.dead = False

    async def send_json(self, message: dict[str, Any]) -> None:
        self.sent.append(message)


async def test_acp_create_passes_the_server_and_never_shows_the_token(monkeypatch, tmp_path, caplog) -> None:
    monkeypatch.setattr(acp_ws, "_SERVICE", None)
    monkeypatch.setattr(acp_ws, "_OWNERS", {})
    monkeypatch.setattr(acp_ws, "_CREATORS", {})
    monkeypatch.setattr(acp_ws, "_OWNERLESS_SINCE", {})
    monkeypatch.setattr(acp_ws, "acp_launch", lambda key: AcpLaunch(argv=tuple(_argv())))
    monkeypatch.setattr(acp_ws, "cli_vendor", lambda key: SimpleNamespace(spawn_env_defaults=()))
    monkeypatch.setenv("ACP_FAKE_CALLS", str(tmp_path / "calls.jsonl"))
    monkeypatch.setenv("ACP_FAKE_MCP_HTTP", "1")
    caplog.set_level(logging.DEBUG)
    window = Window()
    try:
        await acp_ws.acp_create(window, "c", "acp.create", {"agent_key": "x", "pane_id": "p7", "cwd": str(tmp_path)})
    finally:
        await acp_ws.shutdown()

    token = wiring.bound_pane_token("p7")
    [params] = _session_params(tmp_path)
    assert params["mcpServers"][0]["headers"] == [{"name": "Authorization", "value": f"Bearer {token}"}]
    assert token not in json.dumps(window.sent)
    assert token not in caplog.text
